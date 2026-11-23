#!/usr/bin/env python3
"""Previs-guided manga multi-character ComfyUI generation, OpenCV post-processing, and compositing pipeline."""

import argparse
import json
import math
import random
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKFLOW = ROOT / "workflows" / "previs_char_gen_sam3.api.json"
DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
SUPPORTED_EXTS = (".png", ".jpg", ".jpeg", ".webp")

# HSV hue ranges (OpenCV H in 0..179) for 3D previs mannequin material colors.
COLOR_HSV_RANGES: Dict[str, List[Tuple[int, int]]] = {
    "赤": [(0, 12), (168, 179)],
    "red": [(0, 12), (168, 179)],
    "オレンジ": [(13, 23)],
    "橙": [(13, 23)],
    "orange": [(13, 23)],
    "黄": [(24, 36)],
    "yellow": [(24, 36)],
    "緑": [(37, 82)],
    "green": [(37, 82)],
    "水色": [(83, 95)],
    "シアン": [(83, 95)],
    "cyan": [(83, 95)],
    "青": [(96, 121)],
    "blue": [(96, 121)],
    "紫": [(122, 152)],
    "purple": [(122, 152)],
    "violet": [(122, 152)],
    "ピンク": [(153, 167)],
    "桃": [(153, 167)],
    "pink": [(153, 167)],
    "magenta": [(153, 167)],
}


@dataclass
class CharacterSpec:
    """Resolved inputs and previs geometry for one character in a panel."""

    char_name: str
    color: str
    guide_path: str
    sheet_path: str
    face_path: str
    dst_box: Optional[List[int]] = None  # [x, y, w, h] on overall previs
    src_box: Optional[List[int]] = None  # [x, y, w, h] on 832x1152 pad_edge guide
    z_score: float = 0.0


def imread_unicode(path: Path, flags: int = cv2.IMREAD_UNCHANGED) -> np.ndarray:
    """Read an image safely on Windows even when the path contains Japanese characters."""
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, flags)
    if img is None:
        raise FileNotFoundError(f"画像を読み込めません: {path}")
    return img


def imwrite_unicode(path: Path, img: np.ndarray) -> None:
    """Write an image safely on Windows even when the path contains Japanese characters."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower() or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError(f"画像のエンコードに失敗しました: {path}")
    buf.tofile(str(path))


def flatten_white_bgr(img: np.ndarray) -> np.ndarray:
    """Convert BGRA/GRAY/BGR image to 3-channel BGR composited over pure white."""
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        bgr = img[:, :, :3].astype(np.float32)
        white = np.full_like(bgr, 255.0)
        return np.clip(bgr * alpha + white * (1.0 - alpha), 0, 255).astype(np.uint8)
    return img[:, :, :3]


def resize_pad_edge(img: np.ndarray, target_w: int = 832, target_h: int = 1152) -> np.ndarray:
    """Match ComfyUI ImageResizeKJv2 (keep_proportion='pad_edge', center crop_position)."""
    bgr = flatten_white_bgr(img)
    h, w = bgr.shape[:2]
    scale = min(target_w / float(w), target_h / float(h))
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    interp = cv2.INTER_LANCZOS4 if scale >= 1.0 else cv2.INTER_AREA
    resized = cv2.resize(bgr, (new_w, new_h), interpolation=interp)
    pad_left = (target_w - new_w) // 2
    pad_right = target_w - new_w - pad_left
    pad_top = (target_h - new_h) // 2
    pad_bottom = target_h - new_h - pad_top
    return cv2.copyMakeBorder(resized, pad_top, pad_bottom, pad_left, pad_right, cv2.BORDER_REPLICATE)


def detect_color_bbox(img_bgr: np.ndarray, color_name: str) -> Optional[Tuple[int, int, int, int]]:
    """Detect bounding box (x, y, w, h) of a colored previs mannequin region."""
    key = color_name.strip().lower()
    if key not in COLOR_HSV_RANGES and color_name.strip() in COLOR_HSV_RANGES:
        key = color_name.strip()
    ranges = COLOR_HSV_RANGES.get(key)
    if not ranges:
        raise ValueError(f"未対応のマテリアル色名です: '{color_name}' (対応: {', '.join(COLOR_HSV_RANGES.keys())})")

    bgr = flatten_white_bgr(img_bgr)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = np.zeros(bgr.shape[:2], dtype=np.uint8)
    for lo, hi in ranges:
        mask |= cv2.inRange(hsv, np.array([lo, 50, 40], dtype=np.uint8), np.array([hi, 255, 255], dtype=np.uint8))

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    num, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if num <= 1:
        return None
    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    if max_area < 100:
        return None

    # Merge major limbs/parts (>= 12% of largest component) while ignoring tiny UI gizmos.
    min_x, min_y = bgr.shape[1], bgr.shape[0]
    max_x, max_y = 0, 0
    for idx in range(1, num):
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area >= max(100, int(max_area * 0.12)):
            x = int(stats[idx, cv2.CC_STAT_LEFT])
            y = int(stats[idx, cv2.CC_STAT_TOP])
            w = int(stats[idx, cv2.CC_STAT_WIDTH])
            h = int(stats[idx, cv2.CC_STAT_HEIGHT])
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x + w)
            max_y = max(max_y, y + h)
    if max_x <= min_x or max_y <= min_y:
        return None
    return (min_x, min_y, max_x - min_x, max_y - min_y)


def resolve_work_dir(work_arg: str) -> Path:
    """Resolve work folder path under repo/examples (with exsamples fallback)."""
    candidate = Path(work_arg)
    if candidate.is_dir():
        return candidate.resolve()
    for folder in ("examples", "exsamples"):
        p = ROOT / folder / work_arg
        if p.is_dir():
            return p.resolve()
    raise FileNotFoundError(f"作品フォルダが見つかりません: {work_arg} (examples/{work_arg} を確認してください)")


def find_existing_image(directory: Path, stems: List[str]) -> Optional[Path]:
    """Find the first existing image matching any stem and supported extension."""
    for stem in stems:
        for ext in SUPPORTED_EXTS:
            p = directory / f"{stem}{ext}"
            if p.is_file():
                return p
    return None


def discover_panels(work_dir: Path, panel_filter: Optional[str] = None, target_w: int = 832, target_h: int = 1152) -> Dict[str, Any]:
    """Scan prbz依頼/ and character references inside work_dir."""
    req_dir = work_dir / "prbz依頼"
    if not req_dir.is_dir():
        raise FileNotFoundError(f"依頼フォルダが見つかりません: {req_dir}")

    overall_re = re.compile(r"^(page\d+_\d+)_prbz\.(png|jpe?g|webp)$", re.IGNORECASE)
    guide_re = re.compile(r"^(page\d+_\d+)_prbz_(.+)_([^_.]+)\.(png|jpe?g|webp)$", re.IGNORECASE)

    panels: Dict[str, Dict[str, Any]] = {}
    for entry in sorted(req_dir.iterdir()):
        if not entry.is_file():
            continue
        m_all = overall_re.match(entry.name)
        if m_all:
            pid = m_all.group(1)
            panels.setdefault(pid, {"panel_id": pid, "overall_previs": None, "characters": [], "warnings": []})
            panels[pid]["overall_previs"] = str(entry)
            continue
        m_guide = guide_re.match(entry.name)
        if m_guide:
            pid, char_name, color = m_guide.group(1), m_guide.group(2), m_guide.group(3)
            panels.setdefault(pid, {"panel_id": pid, "overall_previs": None, "characters": [], "warnings": []})

            sheet = find_existing_image(work_dir, [f"{char_name}_{color}", f"{char_name}_シート", char_name])
            face = find_existing_image(work_dir, [f"{char_name}_顔", f"{char_name}_face", f"{char_name}_{color}"])
            if sheet is None:
                panels[pid]["warnings"].append(f"キャラシートが見つかりません: {work_dir / f'{char_name}_{color}.png'}")
            if face is None:
                panels[pid]["warnings"].append(f"顔参照画像が見つかりません: {work_dir / f'{char_name}_顔.png'}")

            panels[pid]["characters"].append(
                CharacterSpec(
                    char_name=char_name,
                    color=color,
                    guide_path=str(entry),
                    sheet_path=str(sheet) if sheet else "",
                    face_path=str(face) if face else "",
                )
            )

    if panel_filter:
        if panel_filter not in panels:
            raise KeyError(f"指定されたコマ '{panel_filter}' が {req_dir} に見つかりません (検出: {list(panels.keys())})")
        panels = {panel_filter: panels[panel_filter]}

    # Compute previs bounding boxes & default Z-order
    for pid, pdata in panels.items():
        overall_path = pdata.get("overall_previs")
        overall_img = imread_unicode(Path(overall_path)) if overall_path else None
        specs: List[CharacterSpec] = pdata["characters"]
        for spec in specs:
            if overall_img is not None:
                dbox = detect_color_bbox(overall_img, spec.color)
                if dbox is None:
                    pdata["warnings"].append(f"全体プレビズ上で色 '{spec.color}' ({spec.char_name}) の領域が検出できませんでした")
                else:
                    spec.dst_box = list(dbox)
                    spec.z_score = float(dbox[1] + dbox[3])  # bottom Y: lower on canvas = closer to camera
            guide_img = imread_unicode(Path(spec.guide_path))
            padded = resize_pad_edge(guide_img, target_w, target_h)
            sbox = detect_color_bbox(padded, spec.color)
            if sbox is None:
                pdata["warnings"].append(f"個別ガイド上で色 '{spec.color}' ({spec.char_name}) の領域が検出できませんでした")
            else:
                spec.src_box = list(sbox)

        specs.sort(key=lambda c: c.z_score)
        pdata["z_order_suggested"] = [f"{c.char_name}_{c.color}" for c in specs]
        pdata["characters"] = [asdict(c) for c in specs]

    return {"work_dir": str(work_dir), "request_dir": str(req_dir), "panels": panels}


def process_cutout_opencv(
    raw_bgr: np.ndarray,
    alpha_mask: np.ndarray,
    black_level: float = 12.0,
    mid_gamma: float = 1.0,
    white_level: float = 242.0,
    defringe_px: int = 1,
) -> np.ndarray:
    """Convert to strict grayscale, apply manga levels (white blow-out / black crush), and clean alpha edges."""
    if raw_bgr.ndim == 2:
        gray = raw_bgr.copy()
    else:
        gray = cv2.cvtColor(raw_bgr[:, :, :3], cv2.COLOR_BGR2GRAY)

    denom = max(1.0, float(white_level) - float(black_level))
    norm = np.clip((gray.astype(np.float32) - float(black_level)) / denom, 0.0, 1.0)
    if abs(mid_gamma - 1.0) > 1e-4:
        norm = np.power(norm, float(mid_gamma))
    leveled = np.clip(norm * 255.0, 0.0, 255.0).astype(np.uint8)

    alpha = alpha_mask.copy()
    if alpha.ndim == 3:
        alpha = cv2.cvtColor(alpha, cv2.COLOR_BGR2GRAY)
    if alpha.shape[:2] != leveled.shape[:2]:
        alpha = cv2.resize(alpha, (leveled.shape[1], leveled.shape[0]), interpolation=cv2.INTER_LINEAR)

    # Remove tiny isolated specks left over by segmentation
    fg_bin = (alpha > 16).astype(np.uint8)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(fg_bin)
    if num > 1:
        max_area = int(stats[1:, cv2.CC_STAT_AREA].max())
        min_keep = min(150, max(16, int(max_area * 0.002)))
        for idx in range(1, num):
            if int(stats[idx, cv2.CC_STAT_AREA]) < min_keep:
                alpha[labels == idx] = 0

    # Subtle edge defringing to eliminate white halo artifacts around dark outlines
    if defringe_px > 0:
        ksize = defringe_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
        eroded = cv2.erode(alpha, kernel)
        border = (alpha > 0) & (eroded < alpha)
        bright_halo = border & (leveled >= 215)
        alpha = np.where(bright_halo, (eroded.astype(np.float32) * 0.5).astype(np.uint8), alpha)

    # Zero out RGB outside alpha to prevent color bleed during bilinear scaling
    rgb_clean = np.where(alpha > 0, leveled, 255)
    bgra = cv2.merge([rgb_clean, rgb_clean, rgb_clean, alpha])
    return bgra


def build_checkerboard(h: int, w: int, cell: int = 16) -> np.ndarray:
    """Create a subtle light checkerboard BGR background for transparent cutout inspection."""
    yy, xx = np.indices((h, w))
    pat = ((yy // cell) + (xx // cell)) % 2
    bg = np.where(pat[:, :, None] == 0, 238, 218).astype(np.uint8)
    return np.repeat(bg, 3, axis=2)


def make_contact_sheet(
    items: List[Tuple[int, int, np.ndarray]],
    title: str,
    cols: int = 2,
    tile_w: int = 416,
    tile_h: int = 576,
) -> np.ndarray:
    """Create a numbered comparison sheet on a checkerboard background."""
    if not items:
        raise ValueError("コンタクトシート用の候補画像がありません")
    rows = math.ceil(len(items) / cols)
    header_h = 48
    pad = 16
    sheet_w = cols * tile_w + (cols + 1) * pad
    sheet_h = header_h + rows * (tile_h + 28) + pad
    sheet = np.full((sheet_h, sheet_w, 3), 245, dtype=np.uint8)
    cv2.putText(sheet, title, (pad, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (30, 30, 30), 2, cv2.LINE_AA)

    checker = build_checkerboard(tile_h, tile_w, cell=16)
    for idx, (cand_num, seed, bgra) in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tile_w + pad)
        y0 = header_h + r * (tile_h + 28)

        resized = cv2.resize(bgra, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        alpha = resized[:, :, 3:4].astype(np.float32) / 255.0
        comp = np.clip(resized[:, :, :3].astype(np.float32) * alpha + checker.astype(np.float32) * (1.0 - alpha), 0, 255).astype(np.uint8)

        # Draw border & number badge
        cv2.rectangle(comp, (0, 0), (tile_w - 1, tile_h - 1), (120, 120, 120), 1)
        cv2.rectangle(comp, (8, 8), (74, 52), (20, 20, 20), -1)
        cv2.putText(comp, f"[{cand_num}]", (16, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.95, (255, 255, 255), 2, cv2.LINE_AA)
        sheet[y0 : y0 + tile_h, x0 : x0 + tile_w] = comp
        cv2.putText(sheet, f"#{cand_num}  seed:{seed}", (x0 + 4, y0 + tile_h + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (50, 50, 50), 1, cv2.LINE_AA)

    return sheet


class ComfyClient:
    """Minimal standard-library client for local ComfyUI API."""

    def __init__(self, base_url: str = DEFAULT_COMFY_URL, timeout: int = 900):
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def check_alive(self) -> Dict[str, Any]:
        with urllib.request.urlopen(self.base + "/system_stats", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def upload_image(self, path: Path) -> str:
        boundary = uuid.uuid4().hex
        data = path.read_bytes()
        name = path.name
        ext = path.suffix.lower().lstrip(".") or "png"
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8") + data + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/upload/image",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        return "/".join(filter(None, [res.get("subfolder"), res["name"]]))

    def run_workflow(self, workflow: Dict[str, Any], output_nodes: Dict[str, str]) -> Dict[str, bytes]:
        payload = json.dumps({"prompt": workflow, "client_id": uuid.uuid4().hex}).encode("utf-8")
        req = urllib.request.Request(self.base + "/prompt", data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            submitted = json.loads(resp.read().decode("utf-8"))
        if not submitted.get("prompt_id") or submitted.get("node_errors"):
            raise RuntimeError(f"ComfyUI投入エラー: {json.dumps(submitted, ensure_ascii=False)}")
        prompt_id = submitted["prompt_id"]
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            with urllib.request.urlopen(self.base + f"/history/{prompt_id}", timeout=30) as resp:
                history = json.loads(resp.read().decode("utf-8"))
            entry = history.get(prompt_id)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    msgs = status.get("messages", [])
                    raise RuntimeError(f"ComfyUI実行エラー (prompt_id={prompt_id}): {msgs}")
                if not status.get("completed", True):
                    time.sleep(1.0)
                    continue
                out_bytes: Dict[str, bytes] = {}
                for role, nid in output_nodes.items():
                    imgs = entry.get("outputs", {}).get(str(nid), {}).get("images", [])
                    if not imgs:
                        raise RuntimeError(f"ノード {nid} ({role}) から出力画像が得られませんでした")
                    query = urllib.parse.urlencode(imgs[0])
                    with urllib.request.urlopen(self.base + "/view?" + query, timeout=60) as img_resp:
                        out_bytes[role] = img_resp.read()
                return out_bytes
            time.sleep(1.0)
        raise TimeoutError(f"ComfyUIタイムアウト ({self.timeout}s): prompt_id={prompt_id}")


def parse_kv_arg(items: Optional[List[str]]) -> Dict[str, str]:
    """Parse ['key=val', ...] or ['key:val', ...] CLI arguments into a dictionary."""
    result: Dict[str, str] = {}
    if not items:
        return result
    for raw in items:
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            sep = "=" if "=" in part else ":"
            if sep not in part:
                raise ValueError(f"形式が不正です ('キー=値' で指定してください): {part}")
            k, v = part.split(sep, 1)
            result[k.strip()] = v.strip()
    return result


def build_panel_dir(work_dir: Path, panel_id: str) -> Path:
    return ROOT / "build" / "previs" / work_dir.name / panel_id


def cmd_discover(args: argparse.Namespace) -> None:
    work_dir = resolve_work_dir(args.work)
    info = discover_panels(work_dir, args.panel, target_w=args.width, target_h=args.height)
    print(json.dumps(info, ensure_ascii=False, indent=2))


def cmd_generate(args: argparse.Namespace) -> None:
    work_dir = resolve_work_dir(args.work)
    info = discover_panels(work_dir, args.panel, target_w=args.width, target_h=args.height)
    if args.panel not in info["panels"]:
        raise KeyError(f"コマ {args.panel} が見つかりません")
    pdata = info["panels"][args.panel]
    if pdata["warnings"] and not args.allow_missing:
        raise RuntimeError("素材不足・検出警告があります:\n- " + "\n- ".join(pdata["warnings"]))

    client = ComfyClient(args.comfy_url, timeout=args.timeout)
    client.check_alive()
    base_wf = json.loads(Path(args.workflow).read_text(encoding="utf-8"))

    char_suffixes = parse_kv_arg(args.char_suffix)
    target_chars = set(args.chars.split(",")) if args.chars else None

    out_root = build_panel_dir(work_dir, args.panel)
    cand_dir = out_root / "candidates"
    cand_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = cand_dir / "manifest.json"
    manifest: Dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {
        "panel_id": args.panel,
        "work_dir": str(work_dir),
        "overall_previs": pdata["overall_previs"],
        "z_order_suggested": pdata["z_order_suggested"],
        "characters": {},
    }

    for char in pdata["characters"]:
        key = f"{char['char_name']}_{char['color']}"
        if target_chars and char["char_name"] not in target_chars and key not in target_chars and char["color"] not in target_chars:
            continue

        guide_name = client.upload_image(Path(char["guide_path"]))
        face_name = client.upload_image(Path(char["face_path"]))
        sheet_name = client.upload_image(Path(char["sheet_path"]))

        cdir = cand_dir / key
        cdir.mkdir(parents=True, exist_ok=True)
        suffix_text = char_suffixes.get(char["char_name"]) or char_suffixes.get(key) or args.suffix

        sheet_items: List[Tuple[int, int, np.ndarray]] = []
        cand_records: List[Dict[str, Any]] = []
        base_seed = args.seed if args.seed is not None else random.randint(100000, 99999999)

        for idx in range(1, args.variants + 1):
            seed = base_seed + idx - 1
            wf = json.loads(json.dumps(base_wf))
            wf["2"]["inputs"]["image"] = guide_name
            wf["58"]["inputs"]["image"] = face_name
            wf["80"]["inputs"]["image"] = sheet_name
            wf["46"]["inputs"]["width"] = args.width
            wf["46"]["inputs"]["height"] = args.height
            wf["60"]["inputs"]["width"] = args.width
            wf["60"]["inputs"]["height"] = args.height
            wf["41"]["inputs"]["seed"] = seed
            wf["94"]["inputs"]["threshold"] = args.sam_threshold
            if args.prefix:
                wf["67"]["inputs"]["text"] = args.prefix
            if suffix_text is not None:
                wf["68"]["inputs"]["text"] = suffix_text
            if args.negative:
                wf["5"]["inputs"]["text"] = args.negative

            print(f"[generate] {key} variant {idx}/{args.variants} (seed={seed}) ...", flush=True)
            outputs = client.run_workflow(wf, {"raw": "12", "cut": "97", "mask": "99"})

            raw_path = cdir / f"cand_{idx:02d}_raw.png"
            mask_path = cdir / f"cand_{idx:02d}_mask.png"
            rgba_path = cdir / f"cand_{idx:02d}_rgba.png"
            raw_path.write_bytes(outputs["raw"])
            mask_path.write_bytes(outputs["mask"])

            raw_img = imread_unicode(raw_path, cv2.IMREAD_COLOR)
            mask_img = imread_unicode(mask_path, cv2.IMREAD_GRAYSCALE)
            clean_bgra = process_cutout_opencv(
                raw_img,
                mask_img,
                black_level=args.black_level,
                mid_gamma=args.gamma,
                white_level=args.white_level,
                defringe_px=args.defringe,
            )
            imwrite_unicode(rgba_path, clean_bgra)
            sheet_items.append((idx, seed, clean_bgra))
            cand_records.append({
                "index": idx,
                "seed": seed,
                "raw": str(raw_path),
                "mask": str(mask_path),
                "rgba": str(rgba_path),
            })

        sheet_img = make_contact_sheet(sheet_items, title=f"{args.panel} / {key}")
        sheet_path = cdir / "sheet.png"
        imwrite_unicode(sheet_path, sheet_img)
        manifest["characters"][key] = {
            **char,
            "sheet_preview": str(sheet_path),
            "candidates": cand_records,
        }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"manifest": str(manifest_path), "characters": {k: {"sheet": v["sheet_preview"], "count": len(v["candidates"])} for k, v in manifest["characters"].items()}}, ensure_ascii=False, indent=2))


def alpha_composite_layer(canvas_bgra: np.ndarray, layer_bgra: np.ndarray, paste_x: int, paste_y: int) -> np.ndarray:
    """Porter-Duff 'source over' composite onto canvas_bgra in place with clipping."""
    ch, cw = canvas_bgra.shape[:2]
    lh, lw = layer_bgra.shape[:2]

    x0 = max(0, paste_x)
    y0 = max(0, paste_y)
    x1 = min(cw, paste_x + lw)
    y1 = min(ch, paste_y + lh)
    if x1 <= x0 or y1 <= y0:
        return canvas_bgra

    sx0, sy0 = x0 - paste_x, y0 - paste_y
    sx1, sy1 = sx0 + (x1 - x0), sy0 + (y1 - y0)

    src = layer_bgra[sy0:sy1, sx0:sx1].astype(np.float32) / 255.0
    dst = canvas_bgra[y0:y1, x0:x1].astype(np.float32) / 255.0

    sa = src[:, :, 3:4]
    da = dst[:, :, 3:4]
    out_a = sa + da * (1.0 - sa)
    safe_a = np.where(out_a > 1e-6, out_a, 1.0)
    out_rgb = (src[:, :, :3] * sa + dst[:, :, :3] * da * (1.0 - sa)) / safe_a
    out = np.concatenate([out_rgb, out_a], axis=2)
    canvas_bgra[y0:y1, x0:x1] = np.clip(out * 255.0, 0, 255).astype(np.uint8)
    return canvas_bgra


def parse_offsets(items: Optional[List[str]]) -> Dict[str, Tuple[float, float, float]]:
    """Parse '--offset 好き子:10,-5,1.05' into {key: (dx, dy, scale_mul)}."""
    out: Dict[str, Tuple[float, float, float]] = {}
    for k, v in parse_kv_arg(items).items():
        parts = [float(p) for p in v.split(":")]
        dx = parts[0] if len(parts) > 0 else 0.0
        dy = parts[1] if len(parts) > 1 else 0.0
        sm = parts[2] if len(parts) > 2 else 1.0
        out[k] = (dx, dy, sm)
    return out


def resolve_char_key(query: str, available: Dict[str, Any]) -> str:
    """Match '好き子', '赤', or '好き子_赤' against manifest character keys."""
    if query in available:
        return query
    matches = [k for k, v in available.items() if v.get("char_name") == query or v.get("color") == query]
    if len(matches) == 1:
        return matches[0]
    raise KeyError(f"キャラキー '{query}' を特定できません (候補: {list(available.keys())})")


def cmd_compose(args: argparse.Namespace) -> None:
    work_dir = resolve_work_dir(args.work)
    panel_dir = build_panel_dir(work_dir, args.panel)
    manifest_path = panel_dir / "candidates" / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"先に generate を実行してください: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    chars_map: Dict[str, Any] = manifest["characters"]

    picks_raw = parse_kv_arg(args.picks)
    picks: Dict[str, int] = {}
    for qk, qv in picks_raw.items():
        picks[resolve_char_key(qk, chars_map)] = int(qv)

    # Default to candidate #1 for any omitted character
    for k in chars_map:
        picks.setdefault(k, 1)

    offsets_raw = parse_offsets(args.offset)
    offsets: Dict[str, Tuple[float, float, float]] = {}
    for qk, ov in offsets_raw.items():
        offsets[resolve_char_key(qk, chars_map)] = ov

    overall_img = imread_unicode(Path(manifest["overall_previs"]))
    orig_h, orig_w = overall_img.shape[:2]
    out_scale = float(args.output_scale)
    if args.min_width and orig_w * out_scale < args.min_width:
        out_scale = float(args.min_width) / float(orig_w)
    canvas_w = max(1, int(round(orig_w * out_scale)))
    canvas_h = max(1, int(round(orig_h * out_scale)))

    if args.z_order:
        z_keys = [resolve_char_key(q.strip(), chars_map) for q in args.z_order.split(",") if q.strip()]
        for k in chars_map:
            if k not in z_keys:
                z_keys.append(k)
    else:
        z_keys = [k for k in manifest.get("z_order_suggested", list(chars_map.keys())) if k in chars_map]

    final_dir = Path(args.out_dir).resolve() if args.out_dir else (panel_dir / "final")
    layers_dir = final_dir / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)

    canvas_rgba = np.zeros((canvas_h, canvas_w, 4), dtype=np.uint8)
    placed_meta: List[Dict[str, Any]] = []

    for z_idx, key in enumerate(z_keys, start=1):
        cinfo = chars_map[key]
        pick_idx = picks[key]
        cand = next((c for c in cinfo["candidates"] if c["index"] == pick_idx), None)
        if cand is None:
            raise ValueError(f"{key} の候補番号 {pick_idx} が存在しません")

        src_box = cinfo.get("src_box")
        dst_box = cinfo.get("dst_box")
        if not src_box or not dst_box:
            raise RuntimeError(f"{key} のプレビズバウンディングボックスがありません (src={src_box}, dst={dst_box})")

        # Re-apply OpenCV levels/defringe if requested or directly load processed rgba
        if args.reprocess_raw and Path(cand["raw"]).is_file() and Path(cand["mask"]).is_file():
            raw_img = imread_unicode(Path(cand["raw"]), cv2.IMREAD_COLOR)
            mask_img = imread_unicode(Path(cand["mask"]), cv2.IMREAD_GRAYSCALE)
            char_bgra = process_cutout_opencv(
                raw_img, mask_img,
                black_level=args.black_level, mid_gamma=args.gamma,
                white_level=args.white_level, defringe_px=args.defringe,
            )
        else:
            char_bgra = imread_unicode(Path(cand["rgba"]), cv2.IMREAD_UNCHANGED)
            if char_bgra.shape[2] == 3:
                char_bgra = cv2.cvtColor(char_bgra, cv2.COLOR_BGR2BGRA)

        sx, sy, sw, sh = src_box
        dx, dy, dw, dh = [v * out_scale for v in dst_box]
        off_dx, off_dy, scale_mul = offsets.get(key, (0.0, 0.0, 1.0))

        if args.fit_mode == "height":
            base_scale = dh / max(1.0, float(sh))
        elif args.fit_mode == "width":
            base_scale = dw / max(1.0, float(sw))
        else:
            base_scale = 0.5 * ((dw / max(1.0, float(sw))) + (dh / max(1.0, float(sh))))

        scale = base_scale * scale_mul
        ch, cw = char_bgra.shape[:2]
        new_w = max(1, int(round(cw * scale)))
        new_h = max(1, int(round(ch * scale)))
        interp = cv2.INTER_LANCZOS4 if scale >= 1.0 else cv2.INTER_AREA
        scaled_bgra = cv2.resize(char_bgra, (new_w, new_h), interpolation=interp)

        src_cx = (sx + sw / 2.0) * scale
        src_cy = (sy + sh / 2.0) * scale
        dst_cx = (dx + dw / 2.0) + off_dx * out_scale
        dst_cy = (dy + dh / 2.0) + off_dy * out_scale
        paste_x = int(round(dst_cx - src_cx))
        paste_y = int(round(dst_cy - src_cy))

        layer_canvas = np.zeros((canvas_h, canvas_w, 4), dtype=np.uint8)
        alpha_composite_layer(layer_canvas, scaled_bgra, paste_x, paste_y)
        layer_path = layers_dir / f"{z_idx:02d}_{key}.png"
        imwrite_unicode(layer_path, layer_canvas)

        alpha_composite_layer(canvas_rgba, scaled_bgra, paste_x, paste_y)
        placed_meta.append({
            "z_index": z_idx,
            "key": key,
            "picked_candidate": pick_idx,
            "seed": cand["seed"],
            "scale": round(scale, 5),
            "paste_xy": [paste_x, paste_y],
            "layer_file": str(layer_path),
        })

    composed_rgba_path = final_dir / f"{args.panel}_composed_rgba.png"
    composed_white_path = final_dir / f"{args.panel}_composed.png"
    imwrite_unicode(composed_rgba_path, canvas_rgba)
    imwrite_unicode(composed_white_path, flatten_white_bgr(canvas_rgba))

    # Also save to examples/<work>/prbz/<panel>_rgba.png for manga panel pipeline
    work_prbz_dir = work_dir / "prbz"
    work_prbz_dir.mkdir(parents=True, exist_ok=True)
    work_prbz_rgba_path = work_prbz_dir / f"{args.panel}_rgba.png"
    imwrite_unicode(work_prbz_rgba_path, canvas_rgba)

    meta = {
        "panel_id": args.panel,
        "canvas_size": [canvas_w, canvas_h],
        "output_scale": out_scale,
        "z_order": z_keys,
        "picks": picks,
        "placed": placed_meta,
        "composed_white": str(composed_white_path),
        "composed_rgba": str(composed_rgba_path),
        "prbz_rgba": str(work_prbz_rgba_path),
    }
    (final_dir / "compose_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Previs 3D + Hand-drawn Manga Panel Pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p_disc = sub.add_parser("discover", help="Scan work/prbz依頼 folder and inspect previs colors & boxes")
    p_disc.add_argument("--work", required=True, help="Work folder name under examples/ or full path")
    p_disc.add_argument("--panel", help="Target panel id (e.g. page001_01)")
    p_disc.add_argument("--width", type=int, default=832)
    p_disc.add_argument("--height", type=int, default=1152)

    p_gen = sub.add_parser("generate", help="Generate character cutout candidates via local ComfyUI + OpenCV")
    p_gen.add_argument("--work", required=True)
    p_gen.add_argument("--panel", required=True)
    p_gen.add_argument("--variants", type=int, default=4, help="Number of candidates per character")
    p_gen.add_argument("--chars", help="Comma-separated character names/keys to generate (subset)")
    p_gen.add_argument("--seed", type=int, help="Base seed")
    p_gen.add_argument("--width", type=int, default=832)
    p_gen.add_argument("--height", type=int, default=1152)
    p_gen.add_argument("--prefix", help="Override positive prefix prompt")
    p_gen.add_argument("--suffix", help="Override positive suffix prompt (camera angle etc.)")
    p_gen.add_argument("--char-suffix", action="append", help="Per-character suffix: '好き子=smiling, hand on hip'")
    p_gen.add_argument("--negative", help="Override negative prompt")
    p_gen.add_argument("--sam-threshold", type=float, default=0.35)
    p_gen.add_argument("--black-level", type=float, default=12.0)
    p_gen.add_argument("--gamma", type=float, default=1.0)
    p_gen.add_argument("--white-level", type=float, default=242.0)
    p_gen.add_argument("--defringe", type=int, default=1)
    p_gen.add_argument("--workflow", default=str(DEFAULT_WORKFLOW))
    p_gen.add_argument("--comfy-url", default=DEFAULT_COMFY_URL)
    p_gen.add_argument("--timeout", type=int, default=900)
    p_gen.add_argument("--allow-missing", action="store_true")

    p_comp = sub.add_parser("compose", help="Composite selected character cutouts according to overall previs")
    p_comp.add_argument("--work", required=True)
    p_comp.add_argument("--panel", required=True)
    p_comp.add_argument("--picks", action="append", help="Selected candidate numbers, e.g. '好き子=2,男=1,先輩=3'")
    p_comp.add_argument("--z-order", help="Back-to-front order, e.g. '赤,紫,青' or '好き子,先輩,男'")
    p_comp.add_argument("--offset", action="append", help="Fine adjust: 'キャラ名=dx:dy:scale_mul'")
    p_comp.add_argument("--fit-mode", choices=["avg", "height", "width"], default="avg")
    p_comp.add_argument("--output-scale", type=float, default=1.0)
    p_comp.add_argument("--min-width", type=int, default=1600, help="Ensure minimum output canvas width (0 to disable)")
    p_comp.add_argument("--reprocess-raw", action="store_true", help="Re-run OpenCV levels/defringe from raw+mask without ComfyUI")
    p_comp.add_argument("--black-level", type=float, default=12.0)
    p_comp.add_argument("--gamma", type=float, default=1.0)
    p_comp.add_argument("--white-level", type=float, default=242.0)
    p_comp.add_argument("--defringe", type=int, default=1)
    p_comp.add_argument("--out-dir", help="Optional custom output directory for composed files")

    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "discover":
        cmd_discover(args)
    elif args.command == "generate":
        cmd_generate(args)
    elif args.command == "compose":
        cmd_compose(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
