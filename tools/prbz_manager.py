#!/usr/bin/env python3
"""Portable previs directive cards + local Drive-folder scanner. Python 3.10+."""
import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import warnings
from datetime import date, datetime, timezone
from pathlib import Path

PANEL = re.compile(r"^p\d{3}_\d{2}$")
ASSET = re.compile(r"^(p\d{3}_\d{2})_prbz(?:_(.+)_([^_]+))?\.png$")
STATES = {"directive_ready": "指示作成済み", "waiting_prbz": "プレビズ待ち",
          "prbz_partial": "一部到着", "prbz_complete": "全素材到着",
          "ready_for_generation": "生成待ち", "invalid_assets": "素材不正",
          "sync_pending": "同期安定待ち"}


def validate(item):
    if not isinstance(item, dict):
        raise ValueError("panel must be an object")
    pid = item.get("panel_id", "")
    if not isinstance(pid, str) or not PANEL.fullmatch(pid):
        raise ValueError(f"invalid panel_id: {pid!r} (expected p001_03)")
    chars = item.get("characters", [])
    if not isinstance(chars, list) or not chars:
        raise ValueError(f"{pid}: characters is empty")
    seen = set()
    for ch in chars:
        if not isinstance(ch, dict) or not all(isinstance(ch.get(k), str) and ch[k].strip()
                                               for k in ("name", "color")):
            raise ValueError(f"{pid}: character requires name and color")
        if any(c in '/\\<>:"|?*' or ord(c) < 32 for c in ch["name"] + ch["color"]):
            raise ValueError(f"{pid}: invalid character name/color")
        if "_" in ch["color"] or ch["color"].endswith((".", " ")):
            raise ValueError(f"{pid}: invalid color ID")
        key = (ch["name"], ch["color"])
        if key in seen:
            raise ValueError(f"{pid}: duplicate character {key}")
        seen.add(key)
    if len({ch["name"] for ch in chars}) != len(chars):
        raise ValueError(f"{pid}: duplicate character name")
    for key in ("work", "title", "intent", "composition", "acting", "lighting", "notes"):
        if key in item and not isinstance(item[key], str):
            raise ValueError(f"{pid}: {key} must be text")
    for key in ("start", "due"):
        if item.get(key) is not None:
            value = item[key]
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError(f"{pid}: invalid {key}")
            date.fromisoformat(value)
    if item.get("start") and item.get("due") and item["due"] < item["start"]:
        raise ValueError(f"{pid}: due before start")
    if "canvas" in item:
        canvas = item["canvas"]
        if not isinstance(canvas, dict) or not all(type(canvas.get(k)) is int and canvas[k] > 0
                                                   for k in ("width", "height")):
            raise ValueError(f"{pid}: canvas needs positive integer width/height")
    if "status" in item and (not isinstance(item["status"], str) or item["status"] not in
                             {*STATES, "generating", "awaiting_selection", "finalized"}):
        raise ValueError(f"{pid}: invalid status")


def required(item):
    pid = item["panel_id"]
    return [f"{pid}_prbz.png"] + [
        f'{pid}_prbz_{ch["name"]}_{ch["color"]}.png'
        for ch in item["characters"]
    ]


def card_text(item):
    pid = item["panel_id"]
    chars = "、".join(f'{c["name"]}（{c["color"]}）' for c in item["characters"])
    sections = [
        f'作品: {item.get("work", "未設定")}',
        f"コマ: {pid}",
        f'演出タイトル: {item.get("title", "未設定")}',
        f"登場人物: {chars}",
        "",
        f'演出意図: {item.get("intent", "未指定")}',
        f'構図・カメラ: {item.get("composition", "未指定")}',
        f'視線・演技: {item.get("acting", "未指定")}',
        f'ライティング: {item.get("lighting", "未指定")}',
        f'補足: {item.get("notes", "")}',
        "",
        "必要ファイル:",
        *[f"- {f}" for f in required(item)],
    ]
    return "\n".join(sections) + "\n"


def image_card(text, target):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("pip install pillow  が必要です") from exc
    candidates = [
        "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    ]
    fontpath = next((p for p in [os.environ.get("FONT_PATH"), *candidates]
                     if p and Path(p).is_file()), None)
    if fontpath is None:
        raise RuntimeError("日本語フォントが見つかりません。FONT_PATHにフォントを指定してください")
    font = ImageFont.truetype(fontpath, 30)
    # Wrap by measured width, including multibyte Japanese text.
    width, padding = 720, 32
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    lines = []
    for line in text.splitlines():
        if not line:
            lines.append("")
            continue
        current = ""
        for char in line:
            if probe.textbbox((0, 0), current + char, font=font)[2] > width - padding * 2:
                lines.append(current)
                current = char
            else:
                current += char
        lines.append(current)
    line_h = 48
    img = Image.new("RGB", (width, max(500, padding * 2 + line_h * len(lines))), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((padding, padding + i * line_h), line, font=font, fill="black")
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_itxt("directive", text)
    img.save(target, format="PNG", pnginfo=info)


def load_manifest(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get("panels") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("expected panels array")
    seen = set()
    for item in items:
        validate(item)
        if item["panel_id"] in seen:
            raise ValueError("duplicate panel_id")
        seen.add(item["panel_id"])
    return items


def prepare(args):
    items = load_manifest(args.manifest)
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    with root_lock(root):
        (root / "inbox").mkdir(exist_ok=True)
        for item in items:
            pid = item["panel_id"]
            folder = root / pid
            safe_path(root, folder)
            folder.mkdir(parents=True, exist_ok=True)
            text = card_text(item)
            txt = folder / f"{pid}_directive.txt"
            png = folder / f"{pid}_directive.png"
            meta = folder / f"{pid}_meta.json"
            if not args.force and any(p.exists() for p in (txt, png, meta)):
                print(f"SKIP existing {pid}; add --force to replace directive")
                continue
            # Render before publishing; a missing font cannot leave a half-created card.
            image = io.BytesIO()
            image_card(text, image)
            atomic_write(txt, text.encode("utf-8"))
            atomic_write(png, image.getvalue())
            write_json(meta, {**item, "required_files": required(item),
                              "status": "directive_ready", "assets": {}})
            print(f"CREATED {folder}")
    return 0


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def safe_path(root, path):
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"path escapes root: {path}")
    return path


def atomic_write(path, content):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"symlink output is not allowed: {path}")
    if path.exists() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".prbz-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path, value):
    atomic_write(path, json_bytes(value))


@contextmanager
def root_lock(root):
    """OS lock releases on process death; the lock file itself is intentionally retained."""
    directory = safe_path(root, root / ".prbz")
    directory.mkdir(exist_ok=True)
    lock_path = safe_path(root, directory / "writer.lock")
    with lock_path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("another prbz writer is running") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def load_state(root):
    path = safe_path(root, root / ".prbz" / "state.json")
    if not path.exists():
        return {"version": 2, "files": {}, "panels": [], "identities": {}, "events": []}
    state = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("version") != 2
            or not all(isinstance(state.get(k), dict) for k in ("files", "identities"))
            or not all(isinstance(state.get(k), list) for k in ("panels", "events"))):
        raise ValueError(f"invalid inspection state; preserve and repair {path}")
    return state


def input_paths(root):
    """Only inbox and correctly named panel directories are input surfaces."""
    paths = []
    for folder in sorted(root.iterdir()):
        if folder.is_file() and ASSET.fullmatch(folder.name):
            paths.append(folder)  # Earlier mobile exports also used the request root directly.
            continue
        if folder.name != "inbox" and not PANEL.fullmatch(folder.name):
            continue
        if folder.is_symlink():
            raise ValueError(f"symlink folder is not allowed: {folder}")
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() == ".png" or path.name.endswith("_meta.json"):
                paths.append(path)
    return paths


def observation(root, path):
    record = {"path": path.relative_to(root).as_posix(), "filename": path.name}
    try:
        safe_path(root, path)
        if path.is_symlink():
            raise ValueError("symlink asset is not allowed")
        before = path.stat()
        record.update(size=before.st_size, mtime_ns=before.st_mtime_ns,
                      modified_at=utc(before.st_mtime))
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("file changed during read")
        record["sha256"] = digest.hexdigest()
    except (OSError, ValueError) as exc:
        record["read_error"] = str(exc)
    return record


def signature(record):
    return tuple(record.get(k) for k in ("size", "mtime_ns", "sha256", "read_error"))


def inspect_file(root, path, old, now, settle):
    record = observation(root, path)
    same = old is not None and signature(record) == signature(old)
    record["stable_since"] = old["stable_since"] if same else now
    record["detected_at"] = old["detected_at"] if same else utc(now)
    if record.get("read_error") or now - record["stable_since"] < settle or not same:
        record.update(validation="sync_pending", error=record.get("read_error", "awaiting stable observation"))
        return record
    if old.get("validation") in ("valid", "invalid_assets"):
        return old  # Full decoding is only repeated when bytes or file attributes change.
    try:
        from PIL import Image
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as img:
                if img.format != "PNG":
                    raise ValueError("expected PNG content")
                if getattr(img, "n_frames", 1) != 1:
                    raise ValueError("animated PNG is not supported")
                size = list(img.size)
                img.verify()  # Includes PNG chunk/CRC validation.
            with Image.open(path) as img:
                img.load()  # verify alone does not decode all pixels.
        record.update(validation="valid", dimensions=size, error=None)
    except ImportError as exc:
        raise RuntimeError("pip install pillow が必要です") from exc
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        record.update(validation="invalid_assets", error=f"PNG decode failed: {exc}")
    # Re-read after decoding to avoid accepting bytes changed between hash and decode.
    if signature(observation(root, path)) != signature(record):
        record.update(validation="sync_pending", error="file changed during validation", stable_since=now)
    return record


def event(state, kind, now, **details):
    state["events"].append({"sequence": len(state["events"]) + 1,
                            "at": utc(now), "kind": kind, **details})


def transition(state, old, target, now, pid, reason):
    if old == target:
        return
    steps = []
    if old == "directive_ready":
        steps.append("waiting_prbz")
    if target == "ready_for_generation":
        steps.append("prbz_complete")
    steps.append(target)
    for step in steps:
        if old != step:
            event(state, "state_changed", now, panel_id=pid, before=old, after=step, reason=reason)
            old = step


def inspect_panel(root, item, grouped, state, old, now):
    pid = item["panel_id"]
    needed = required(item)
    assets, available, missing, errors, pending = {}, [], [], [], False
    for name in needed:
        candidates = grouped.get(name, [])
        if not candidates:
            missing.append(name)
            continue
        available.append(name)
        pending |= any(c["validation"] == "sync_pending" for c in candidates)
        errors.extend(f'{c["path"]}: {c["error"]}' for c in candidates
                      if c["validation"] == "invalid_assets")
        valid = [c for c in candidates if c["validation"] == "valid"]
        key = f"{pid}/{name}"
        identity = state["identities"].get(key, {})
        hashes = {c["sha256"] for c in valid}
        accepted = identity.get("sha256")
        rejected = set(identity.get("rejected_hashes", []))
        if hashes - rejected - ({accepted} if accepted else set()) and (accepted or len(hashes) > 1):
            errors.append(f"{name}: conflict (same name, different content); use resolve after human review")
        elif not accepted and len(hashes) == 1:
            accepted = next(iter(hashes))
            state["identities"][key] = {"sha256": accepted, "rejected_hashes": []}
        chosen = [c for c in valid if c["sha256"] == accepted]
        assets[name] = {"references": [c["path"] for c in candidates],
                        "accepted_references": [c["path"] for c in chosen],
                        "sha256": accepted, "dimensions": chosen[0]["dimensions"] if chosen else None}
        if not chosen and valid and not pending:
            errors.append(f"{name}: accepted version is absent")
    sizes = {tuple(a["dimensions"]) for a in assets.values() if a["dimensions"]}
    expected = item.get("canvas")
    if len(sizes) > 1 or (expected and any(s != (expected["width"], expected["height"]) for s in sizes)):
        errors.append("canvas size mismatch: all required PNGs must have identical width/height and match canvas")
    fatal = any(not error.startswith("canvas size mismatch:") for error in errors)
    status = ("invalid_assets" if fatal or (errors and not pending) else "sync_pending" if pending else
              "waiting_prbz" if not available else "prbz_partial" if missing else "ready_for_generation")
    records = [c for name in needed for c in grouped.get(name, [])]
    detected = max((c["detected_at"] for c in records), default=None)
    orchestrated = {"generating", "awaiting_selection", "finalized"}
    previous = (item["status"] if item.get("status") in orchestrated else
                old.get("status", item.get("status", "directive_ready")))
    # Future orchestration owns these statuses; inspection is reported separately.
    managed = previous in orchestrated
    row = dict(panel_id=pid, work=item.get("work", ""), title=item.get("title", ""),
               status=previous if managed else status, inspection_status=status,
               available=available, missing=missing, required_files=needed,
               arrived_count=len(available), required_count=len(needed), assets=assets,
               start=item.get("start"), due=item.get("due"), path=pid,
               last_detected_at=detected or old.get("last_detected_at"), errors=errors)
    if "generation_summary" in old:
        row["generation_summary"] = old["generation_summary"]
    if "normalization" in old:
        from prbz_normalize import proof_matches, source_fingerprint
        proof = old["normalization"]
        valid_copy = proof_matches(row, proof)
        row["normalization"] = {**proof, "status": "stale"} if proof.get("status") == "ready" and not valid_copy else proof
        same_source = proof.get("source_fingerprint") == source_fingerprint(row)
        effective = ("ready_for_generation" if valid_copy else "invalid_assets"
                     if same_source and status == "ready_for_generation" else status)
        row["generation_input_status"] = effective
        if not managed:
            row["status"] = effective
    transition(state, previous, row["status"], now, pid, errors or missing or status)
    return row


def render_report(state):
    def cell(value):
        import html
        return html.escape(str(value if value is not None else "—")).replace("|", "&#124;").replace("\r", " ").replace("\n", " ")
    md = ["# プリビズ制作進行表", "",
          "自動検収はPNG形式・解像度・キャンバスサイズまで。カメラ・構図一致は後工程で確認します。", "",
          "| 作品 | コマ | 演出タイトル | 到着/必要 | 不足ファイル | 状態 | 原本検収 | 参照コピー | 開始予定日 | 完了予定日 | 最終検知日時 | 検収エラー |",
          "|---|---|---|---:|---|---|---|---|---|---|---|---|"]
    for row in state["panels"]:
        normalized = row.get("normalization", {})
        normalized_text = normalized.get("status", "なし")
        if normalized.get("canvas"):
            normalized_text += " " + "×".join(map(str, normalized["canvas"]))
        values = [row["work"], row["panel_id"], row["title"],
                  f'{row["arrived_count"]}/{row["required_count"]}',
                  ", ".join(row["missing"]) or "なし", row["status"], row["inspection_status"],
                  normalized_text, row["start"], row["due"],
                  row["last_detected_at"], "; ".join([*row["errors"],
                      *[j["error"] for j in row.get("generation_summary", []) if j.get("error")]]) or "なし"]
        md.append("| " + " | ".join(cell(v) for v in values) + " |")
    planned = [r for r in state["panels"] if r["start"] and r["due"] and not r.get("metadata_error")]
    if planned:
        md += ["", "## 予定ガント", "", "```mermaid", "gantt", "    dateFormat YYYY-MM-DD",
               "    axisFormat %m/%d", "    title プリビズ制作予定"]
        for row in planned:
            days = (date.fromisoformat(row["due"]) - date.fromisoformat(row["start"])).days + 1
            tag = "done, " if row.get("generation_input_status", row["inspection_status"]) == "ready_for_generation" else ""
            md.append(f'    {row["panel_id"]} :{tag}{row["panel_id"]}, {row["start"]}, {days}d')
        md.append("```")
    md += ["", "※ 開始日・期限が未設定のコマは表のみ表示します。"]
    if state.get("warnings"):
        md += ["", "## 警告", "", *[f"- {cell(w)}" for w in state["warnings"]]]
    return "\n".join(md) + "\n"


def scan_root(root, output, settle=2.0, now=None, aliases=None):
    root, output = Path(root), Path(output)
    now = time.time() if now is None else now
    if not root.is_dir():
        raise ValueError(f"root does not exist: {root}")
    if not math.isfinite(settle) or settle <= 0:
        raise ValueError("settle-seconds must be positive and finite")
    aliases = aliases or {}
    for relative, logical in aliases.items():
        candidate = Path(relative)
        normalized = re.sub(r" \([0-9]+\)(?=\.png$)", "", candidate.name)
        if (candidate.is_absolute() or ".." in candidate.parts or not isinstance(logical, str)
                or not ASSET.fullmatch(logical) or normalized != logical):
            raise ValueError("asset aliases may only remove an explicit Drive copy suffix")
    if output.suffix.lower() != ".md":
        raise ValueError("output must be a .md file")
    if output.resolve().is_relative_to(root.resolve()):
        parts = output.resolve().relative_to(root.resolve()).parts
        if parts[0] in (".prbz", "inbox") or PANEL.fullmatch(parts[0]):
            raise ValueError("output must be outside input/state directories")
    with root_lock(root):
        state = load_state(root)
        before = json_bytes(state)
        old_rows = {r["panel_id"]: r for r in state["panels"]}
        previous_files = state["files"]
        paths = input_paths(root)
        metadata, meta_paths, bad_meta, notices = {}, {}, {}, []
        for path in paths:
            if not path.name.endswith("_meta.json"):
                continue
            pid = path.parent.name
            try:
                safe_path(root, path)
                if not PANEL.fullmatch(pid) or path.name != f"{pid}_meta.json":
                    raise ValueError("metadata path must match panel_id")
                item = json.loads(path.read_text(encoding="utf-8"))
                validate(item)
                if item["panel_id"] != pid:
                    raise ValueError("metadata panel_id differs from folder")
                metadata[pid], meta_paths[pid] = item, path
            except (OSError, ValueError) as exc:
                if PANEL.fullmatch(pid):
                    bad_meta[pid] = f"{path.name}: {exc}"
                else:
                    notices.append(f"{path.name}: {exc}")
        files, grouped = {}, {}
        for path in paths:
            if path.suffix.lower() != ".png" or path.name.endswith("_directive.png"):
                continue
            relative = path.relative_to(root).as_posix()
            logical = aliases.get(relative, path.name)
            match = ASSET.fullmatch(logical)
            if not match:
                notices.append(f"{path.relative_to(root).as_posix()}: invalid filename (expected p001_03_prbz[_name_color].png)")
                continue
            pid = match[1]
            if path.parent != root and path.parent.name not in ("inbox", pid):
                notices.append(f"{path.relative_to(root).as_posix()}: panel/folder mismatch")
                continue
            key = path.relative_to(root).as_posix()
            record = inspect_file(root, path, previous_files.get(key), now, settle)
            record["panel_id"] = pid
            if logical != path.name:
                record["logical_name"] = logical
            files[key] = record
            if record != previous_files.get(key):
                event(state, "file_inspected", now, **record)
            if pid not in metadata:
                notices.append(f"{key}: unregistered panel")
            elif logical not in required(metadata[pid]):
                notices.append(f"{key}: unregistered character/color; ignored")
            else:
                grouped.setdefault(pid, {}).setdefault(logical, []).append(record)
        for key in sorted(previous_files.keys() - files.keys()):
            event(state, "file_removed", now, **previous_files[key])
        rows = []
        for pid, item in sorted(metadata.items()):
            if pid in bad_meta:
                continue
            row = inspect_panel(root, item, grouped.get(pid, {}), state, old_rows.get(pid, {}), now)
            rows.append(row)
        for pid, error in sorted(bad_meta.items()):
            row = {**old_rows.get(pid, {}), "panel_id": pid, "work": "", "title": "", "path": pid,
                   "status": "invalid_assets", "inspection_status": "invalid_assets", "metadata_error": True,
                   "errors": [error], "assets": {}, "available": [], "missing": [], "required_files": [],
                   "arrived_count": 0, "required_count": 0, "start": None, "due": None, "last_detected_at": None}
            transition(state, old_rows.get(pid, {}).get("status", "directive_ready"), "invalid_assets", now, pid, error)
            rows.append(row)
        state.update(files=files, panels=sorted(rows, key=lambda r: r["panel_id"]), warnings=sorted(notices))
        # Local state is authoritative. Reports/meta and the external adapter can be retried after a crash.
        if json_bytes(state) != before:
            state["scanned_at"] = utc(now)
        from prbz_projects import queue_update
        queue_update(state)
        write_json(root / ".prbz" / "state.json", state)
        for row in rows:
            pid = row["panel_id"]
            if pid in meta_paths and not row.get("metadata_error"):
                write_json(meta_paths[pid], {**metadata[pid], "status": row["status"], "assets": row["assets"],
                                           "inspection": row})
        save_reports(state, output)
        return state


def save_reports(state, output):
    output = Path(output)
    report = {"version": 2, "scanned_at": state.get("scanned_at"), "panels": state["panels"],
              "warnings": state["warnings"]}
    write_json(output.with_suffix(".json"), report)
    atomic_write(output, render_report(state).encode("utf-8"))


def scan(args):
    aliases = json.loads(Path(args.aliases).read_text(encoding="utf-8")) if getattr(args, "aliases", None) else None
    state = scan_root(args.root, args.output, args.settle_seconds, aliases=aliases)
    for row in state["panels"]:
        print(f'{row["panel_id"]}: {row["status"]} ({row["arrived_count"]}/{row["required_count"]})')
        for reason in [*row["errors"], *[f"missing: {name}" for name in row["missing"]]]:
            print(f"  {reason}")
    for notice in state["warnings"]:
        print(f"WARNING: {notice}")
    return 0


def fingerprint(root):
    result = []
    for path in input_paths(root):
        mark = signature(observation(root, path))
        if path.name.endswith("_meta.json"):
            try:
                # Scanner publications are not user input changes. Preserve externally owned states.
                item = json.loads(path.read_text(encoding="utf-8"))
                for key in ("assets", "inspection"):
                    item.pop(key, None)
                if item.get("status") in STATES:
                    item.pop("status")
                mark = hashlib.sha256(json_bytes(item)).hexdigest()
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        result.append((path.relative_to(root).as_posix(), mark))
    return tuple(result)


def watch(args):
    if not math.isfinite(args.interval) or args.interval <= 0:
        raise ValueError("interval must be positive and finite")
    root = Path(args.root)
    if not root.is_dir():
        raise ValueError(f"root does not exist: {root}")
    last, pending = None, False
    try:
        while True:
            current = fingerprint(root)
            if current != last or pending:
                scan(args)
                with root_lock(root):
                    state = load_state(root)
                pending = any(f["validation"] == "sync_pending" for f in state["files"].values())
                # Keep the pre-scan snapshot so concurrent uploads are never swallowed.
                last = current
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("watch stopped; inspection state retained")
        return 0


def resolve(args):
    root = Path(args.root)
    with root_lock(root):
        state = load_state(root)
        rows = {r["panel_id"]: r for r in state["panels"]}
        row = rows.get(args.panel_id)
        if not row or args.filename not in row["required_files"]:
            raise ValueError("unknown panel/required filename")
        chosen = state["files"].get(args.use_path)
        if (not chosen or chosen["panel_id"] != args.panel_id or chosen.get("logical_name", chosen["filename"]) != args.filename
                or chosen["validation"] != "valid"):
            raise ValueError("use-path must be a stable, PNG-validated candidate from the last scan")
        if signature(observation(root, root / args.use_path)) != signature(chosen):
            raise ValueError("candidate changed; scan again before resolving")
        key = f"{args.panel_id}/{args.filename}"
        previous = state["identities"].get(key, {})
        hashes = {f["sha256"] for f in state["files"].values()
                  if f["panel_id"] == args.panel_id and f.get("logical_name", f["filename"]) == args.filename and f.get("sha256")}
        if previous.get("sha256"):
            hashes.add(previous["sha256"])
        rejected = (hashes | set(previous.get("rejected_hashes", []))) - {chosen["sha256"]}
        state["identities"][key] = {"sha256": chosen["sha256"], "rejected_hashes": sorted(rejected)}
        event(state, "conflict_resolved", time.time(), panel_id=args.panel_id, filename=args.filename,
              selected_path=args.use_path, sha256=chosen["sha256"], rejected_hashes=sorted(rejected))
        write_json(root / ".prbz" / "state.json", state)
    return scan(args)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("prepare")
    a.add_argument("--manifest", required=True)
    a.add_argument("--root", required=True)
    a.add_argument("--force", action="store_true")
    for command in ("scan", "watch", "resolve"):
        b = sub.add_parser(command)
        b.add_argument("--root", required=True)
        b.add_argument("--output", default="docs/prbz-gantt.md")
        b.add_argument("--settle-seconds", type=float, default=2.0)
        b.add_argument("--aliases", help="JSON map of explicit Drive copy paths to required filenames")
        if command == "watch":
            b.add_argument("--interval", type=float, default=60.0)
        if command == "resolve":
            b.add_argument("--panel-id", required=True)
            b.add_argument("--filename", required=True)
            b.add_argument("--use-path", required=True)
    b = sub.add_parser("sync-projects", help="send saved results to an explicit external adapter")
    b.add_argument("--root", required=True)
    b.add_argument("--adapter-command", nargs=argparse.REMAINDER, required=True)
    args = p.parse_args()
    try:
        if args.cmd == "sync-projects":
            from prbz_projects import sync_command
            return sync_command(args)
        return {"prepare": prepare, "scan": scan, "watch": watch, "resolve": resolve}[args.cmd](args)
    except (OSError, ValueError, RuntimeError, KeyError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

