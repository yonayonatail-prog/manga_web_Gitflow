#!/usr/bin/env python3
"""Portable previs directive cards + local Drive-folder scanner. Python 3.10+."""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PANEL = re.compile(r"^p\d{3}_\d{2}$")
STATES = {"waiting_prbz": "プレビズ待ち", "prbz_partial": "一部到着",
          "ready_for_generation": "生成待ち"}
COLORS = {"赤", "青", "紫", "緑", "黄", "橙", "白", "黒"}


def validate(item):
    pid = item.get("panel_id", "")
    if not PANEL.fullmatch(pid):
        raise ValueError(f"invalid panel_id: {pid!r} (expected p001_03)")
    chars = item.get("characters", [])
    if not chars:
        raise ValueError(f"{pid}: characters is empty")
    seen = set()
    for ch in chars:
        if not ch.get("name") or not ch.get("color"):
            raise ValueError(f"{pid}: character requires name and color")
        if any(sep in ch["name"] for sep in "/\\"):
            raise ValueError(f"{pid}: invalid character name")
        key = (ch["name"], ch["color"])
        if key in seen:
            raise ValueError(f"{pid}: duplicate character {key}")
        seen.add(key)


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
    fontpath = next((p for p in candidates if Path(p).is_file()), None)
    if fontpath is None:
        raise RuntimeError("日本語フォントが見つかりません。FONT_PATH環境変数対応は後続実装にしてください")
    font = ImageFont.truetype(fontpath, 28)
    # Wrap by measured width, including multibyte Japanese text.
    width, padding, gap = 1200, 48, 16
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
    line_h = 43
    img = Image.new("RGB", (width, max(500, padding * 2 + line_h * len(lines))), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((padding, padding + i * line_h), line, font=font, fill="black")
    img.save(target)


def load_manifest(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["panels"] if isinstance(data, dict) else data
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
    for item in items:
        pid = item["panel_id"]
        folder = root / pid
        folder.mkdir(parents=True, exist_ok=True)
        text = card_text(item)
        txt = folder / f"{pid}_directive.txt"
        png = folder / f"{pid}_directive.png"
        meta = folder / f"{pid}_meta.json"
        if not args.force and any(p.exists() for p in (txt, png, meta)):
            print(f"SKIP existing {pid}; add --force to replace directive")
            continue
        txt.write_text(text, encoding="utf-8")
        image_card(text, png)
        meta.write_text(json.dumps({
            **item, "required_files": required(item)
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"CREATED {folder}")
    return 0


def scan(args):
    root = Path(args.root)
    rows = []
    for meta in sorted(root.glob("*/p???_??_meta.json")):
        folder = meta.parent
        item = json.loads(meta.read_text(encoding="utf-8"))
        validate(item)
        needed = required(item)
        available = [name for name in needed if (folder / name).is_file()
                     and (folder / name).stat().st_size > 0]
        absent = [name for name in needed if name not in available]
        state = ("ready_for_generation" if not absent else
                 "prbz_partial" if available else "waiting_prbz")
        rows.append(dict(panel_id=item["panel_id"], work=item.get("work", ""),
                         status=state, available=available, missing=absent,
                         start=item.get("start"), due=item.get("due"),
                         title=item.get("title", ""), path=str(folder)))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    state_path = out.with_suffix(".json")
    state_path.write_text(json.dumps({
        "scanned_at": datetime.now(timezone.utc).isoformat(), "panels": rows
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = ["# プリビズ制作進行表", "",
          "Google Drive同期フォルダの実ファイル検出結果。未検収の画像品質は保証しません。",
          "", "| コマ | 状態 | 到着 | 不足ファイル |",
          "|---|---|---:|---|"]
    for row in rows:
        missing = ", ".join(row["missing"]).replace("|", "\\|") or "なし"
        md.append(f'| {row["panel_id"]} | {STATES[row["status"]]} | '
                  f'{len(row["available"])}/{len(row["available"])+len(row["missing"])} | {missing} |')
    planned = [r for r in rows if r["start"] and r["due"]]
    if planned:
        md += ["", "## 予定ガント（manifestの開始日・期限から生成）", "",
               "```mermaid", "gantt", "    dateFormat YYYY-MM-DD",
               "    axisFormat %m/%d", "    title プリビズ制作予定"]
        from datetime import date
        for row in planned:
            begin = date.fromisoformat(row["start"])
            end = date.fromisoformat(row["due"])
            if end < begin:
                raise ValueError(f'{row["panel_id"]}: due before start')
            days = (end - begin).days + 1
            tag = "done, " if row["status"] == "ready_for_generation" else ""
            md.append(f'    {row["panel_id"]} :{tag}{row["start"]}, {days}d')
        md.append("```")
    else:
        md += ["", "※ 日付未設定のためガントは非表示。manifestに start / due を指定すると表示します。"]
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    for row in rows:
        print(f'{row["panel_id"]}: {row["status"]} ({len(row["available"])}/'
              f'{len(row["available"])+len(row["missing"])})')
    print(f"WRITTEN {out} and {state_path}")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("prepare")
    a.add_argument("--manifest", required=True)
    a.add_argument("--root", required=True)
    a.add_argument("--force", action="store_true")
    b = sub.add_parser("scan")
    b.add_argument("--root", required=True)
    b.add_argument("--output", default="docs/prbz-gantt.md")
    args = p.parse_args()
    try:
        return prepare(args) if args.cmd == "prepare" else scan(args)
    except (OSError, ValueError, RuntimeError, KeyError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
