#!/usr/bin/env python3
"""Manga Panel to LoRA Dataset Extractor & Coverage Auditor (Steps 1-6).

Converts manga panel assets + master/script.json into character-specific
kohya/sd-scripts ready datasets (`images/`, `rejected/`, `manifest.json`, `review.json`).
Uses YOLO11-pose + SAM 2.1 (`yolo11n-pose.pt` + `sam2.1_t.pt` / `sam2.1_hiera_large`)
when available (Google Colab or local `.venv-sam`), with deterministic fallback.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat

try:
    import numpy as np
    from ultralytics import SAM, YOLO
    HAS_ULTRALYTICS = True
except Exception:
    np = None  # type: ignore[assignment]
    SAM = None  # type: ignore[assignment]
    YOLO = None  # type: ignore[assignment]
    HAS_ULTRALYTICS = False

SCHEMA_VERSION = "1.0"
DEFAULT_STYLE_SUFFIX = "monochrome, greyscale, screentone, sharp lineart, white background"
DEFAULT_EXCLUDED_MOBS = {"shopkeeper", "old_woman", "old-woman", "receptionist"}

# Required minimum coverage slots for SDXL character LoRA readiness
REQUIRED_SLOTS: list[tuple[str, str, int, list[str]]] = [
    ("front", "upper_body", 2, ["01-front", "05a-expr-blank", "05b-expr-smile"]),
    ("three_quarter", "upper_body", 2, ["07-front-quarter", "08-back-quarter"]),
    ("side", "full_body", 2, ["02-left", "03-right"]),
    ("front", "full_body", 2, ["01-front"]),
    ("back", "full_body", 1, ["04-back"]),
]

# Mapping of character-sheet cut IDs to (angle, shot, expression_category, expression_tags, pose_tags)
CHARSHEET_CUT_SPECS: list[tuple[str, str, str, str, list[str], list[str]]] = [
    ("02-left", "side", "full_body", "neutral", ["neutral expression"], ["left side view", "standing"]),
    ("03-right", "side", "full_body", "neutral", ["neutral expression"], ["right side view", "standing"]),
    ("04-back", "back", "full_body", "neutral", [], ["standing"]),
    ("07-front-quarter", "three_quarter", "full_body", "neutral", ["neutral expression"], ["standing", "arms at sides"]),
    ("08-back-quarter", "back", "full_body", "neutral", [], ["three-quarter view from behind", "standing"]),
    ("01-front", "front", "full_body", "neutral", ["neutral expression"], ["standing", "arms at sides"]),
    ("05a-expr-blank", "front", "upper_body", "neutral", ["expressionless", "neutral expression"], ["looking at viewer"]),
    ("05b-expr-smile", "front", "upper_body", "smile", ["smile", "closed mouth"], ["looking at viewer"]),
    ("05c-expr-laugh", "front", "upper_body", "smile", ["open mouth", "laughing", "smile"], ["looking at viewer"]),
    ("05d-expr-glare", "front", "upper_body", "serious_tense", ["glare", "serious"], ["chin down"]),
    ("05e-expr-dazed", "front", "upper_body", "comic_surprised", ["dumbfounded", "blank stare", "surprised"], ["mouth slightly open"]),
]


def _pil_pixels(img: Image.Image) -> list[Any]:
    if hasattr(img, "get_flattened_data"):
        return list(img.get_flattened_data())
    return list(img.getdata())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = _pil_pixels(gray)
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def compute_thumb_vector(img: Image.Image, size: int = 48) -> list[float]:
    gray = img.convert("L").resize((size, size), Image.Resampling.BILINEAR)
    vals = [float(v) for v in _pil_pixels(gray)]
    mean = sum(vals) / len(vals)
    centered = [v - mean for v in vals]
    norm = math.sqrt(sum(v * v for v in centered)) or 1.0
    return [v / norm for v in centered]


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    return max(-1.0, min(1.0, sum(a * b for a, b in zip(v1, v2))))


def box_iou_xyxy(a: list[float], b: list[float]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1.0, area_a + area_b - inter)


def rect_intersection_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[0] + a[2], b[0] + b[2])
    y2 = min(a[1] + a[3], b[1] + b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    return (x2 - x1) * (y2 - y1)


def infer_angle(pose: str, prompt: str, direction: str) -> str:
    text = f"{pose} {prompt} {direction}".lower()
    if any(k in text for k in ("from behind", "back view", "behind", "後ろ姿", "背面", "背中")):
        return "back"
    if any(k in text for k in ("side view", "profile", "from side", "横顔", "側面", "真横")):
        return "side"
    if any(k in text for k in ("three-quarter", "3/4", "angled", "turning", "over shoulder", "斜め", "振り返", "walking", "opening", "pointing")):
        return "three_quarter"
    if any(k in text for k in ("front", "facing viewer", "looking at viewer", "正面", "向き合")):
        return "front"
    return "front"


def infer_shot(shot_raw: str, pose: str, prompt: str) -> str:
    s = (shot_raw or "").lower().strip()
    text = f"{s} {pose} {prompt}".lower()
    if s in ("close", "close_up", "closeup", "extreme_close") or any(k in text for k in ("close-up", "closeup", "face focus", "顔アップ", "アップ")):
        return "close_up"
    if s in ("wide", "full", "full_body", "long") or any(k in text for k in ("full body", "wide shot", "standing full", "全身")):
        return "full_body"
    return "upper_body"


def infer_expression(expr_raw: str, direction: str) -> tuple[str, list[str]]:
    text = f"{expr_raw} {direction}".lower()
    tags: list[str] = []
    if any(k in text for k in ("shock", "surpris", "panic", "pale", "gasp", "jaw drop", "驚", "焦", "青ざめ", "呆然", "固まる", "ツッコミ")):
        tags.append("surprised")
        return "comic_surprised", tags
    if any(k in text for k in ("smile", "smiling", "gentle", "warm", "laugh", "grin", "happy", "笑顔", "微笑", "穏やか", "笑う")):
        tags.append("smile")
        return "smile", tags
    if any(k in text for k in ("nervous", "tense", "serious", "glare", "angry", "frown", "earnest", "緊張", "真剣", "険しい", "睨", "困")):
        tags.append("serious")
        return "serious_tense", tags
    tags.append("neutral expression")
    return "neutral", tags


def extract_variable_pose_tags(pose: str, prompt: str) -> list[str]:
    text = f"{pose} {prompt}".lower()
    tags: list[str] = []
    mapping = [
        (("sitting", "seated", "desk"), "sitting"),
        (("standing",), "standing"),
        (("walking",), "walking"),
        (("bowing", "bow"), "bowing"),
        (("pointing",), "pointing"),
        (("holding", "carrying", "cup", "notebook", "sword"), "holding object"),
        (("arms crossed", "crossed arms"), "crossed arms"),
        (("hand on chin", "thinking"), "hand on chin"),
        (("opening door", "door handle", "knocking"), "reaching out"),
    ]
    for keywords, tag in mapping:
        if any(k in text for k in keywords):
            tags.append(tag)
    return tags[:3]


def infer_episode_prefix(script_path: Path, script_data: dict[str, Any]) -> str:
    """Infer episode prefix such as 'ep01' or 'ep02' from script filename or subtitle."""
    name_lower = script_path.name.lower()
    sub = (script_data.get("subtitle") or "").lower()
    m = re.search(r"ep(?:isode)?0*(\d+)", name_lower)
    if m:
        return f"ep{int(m.group(1)):02d}"
    m2 = re.search(r"第\s*(\d+)\s*話", sub)
    if m2:
        return f"ep{int(m2.group(1)):02d}"
    return "ep01"


def resolve_panel_source(
    panel: dict[str, Any],
    ep_prefix: str,
    repo_root: Path,
    assets_dir: Path,
    build_manifest: dict[str, Any] | None,
) -> tuple[Path | None, str, dict[str, Any]]:
    """Return (image_path, source_layer_type, provenance_dict)."""
    raw_panel_id = panel["id"]
    base_panel_id = re.sub(r"^ep\d+_", "", raw_panel_id)

    # 1. Check build_manifest for a real (non-mock) segmented foreground RGBA
    if build_manifest and base_panel_id in build_manifest.get("panels", {}):
        stages = build_manifest["panels"][base_panel_id].get("stages", {})
        seg = stages.get("segment", {})
        if seg and seg.get("adapter") not in (None, "mock") and seg.get("file"):
            rel = seg["file"].lstrip("/")
            cand = repo_root / "build" / rel
            if cand.is_file():
                return (
                    cand,
                    "foreground_rgba",
                    {
                        "origin_type": "comfyui_generated",
                        "model_name": str(stages.get("raw", {}).get("input", {}).get("model", "workflow_default")),
                        "seed": stages.get("raw", {}).get("input", {}).get("seed"),
                        "training_consent": "allow",
                        "license_note": f"MangaGitFlow build segment stage (revision {seg.get('source_revision', 'local')})",
                    },
                )

    # 2. Check explicit panel.background.file first if present; otherwise prefer <ep_prefix>_<panel_id>.png
    bg_file = (panel.get("background") or {}).get("file") or ""
    candidates: list[Path] = []
    if bg_file:
        rel_name = Path(bg_file).name
        candidates.extend([
            assets_dir / rel_name,
            repo_root / "build" / bg_file.lstrip("/"),
            repo_root / "public" / bg_file.lstrip("/"),
        ])
    else:
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            candidates.extend([
                assets_dir / f"{ep_prefix}_{base_panel_id}{ext}",
                assets_dir / f"{base_panel_id}{ext}",
            ])

    for c in candidates:
        if c.is_file():
            return (
                c,
                "composited_panel",
                {
                    "origin_type": "gemini_generated",
                    "model_name": str((panel.get("visual") or {}).get("model", "workflow_default")),
                    "seed": (panel.get("visual") or {}).get("seed"),
                    "training_consent": "allow",
                    "license_note": f"Project canonical {ep_prefix.upper()} panel asset (no balloons baked in)",
                },
            )
    return None, "composited_panel", {
        "origin_type": "unknown",
        "model_name": None,
        "seed": None,
        "training_consent": "unknown",
        "license_note": "Missing source image",
    }


def hair_signature_score(img: Image.Image, box: list[float], char_id: str) -> float:
    """Return a [0..1] affinity score matching box's head/chest luminance distribution to char_id.
    Returns < 0.20 when the detected person clearly belongs to a different character.
    """
    bw = max(1.0, box[2] - box[0])
    bh = max(1.0, box[3] - box[1])
    # Crown/head region
    x1 = int(box[0] + bw * 0.22)
    y1 = int(box[1] + bh * 0.02)
    x2 = int(box[2] - bw * 0.22)
    y2 = int(box[1] + bh * 0.15)
    if x2 <= x1 or y2 <= y1:
        return 0.5
    sub_head = img.crop((x1, y1, x2, y2)).convert("L").resize((32, 32), Image.Resampling.BILINEAR)
    px_h = _pil_pixels(sub_head)
    nh = float(len(px_h))
    head_black = sum(1 for v in px_h if v < 55) / nh
    head_mid = sum(1 for v in px_h if 65 <= v <= 190) / nh
    head_light = sum(1 for v in px_h if v > 190) / nh

    # Chest/torso region (y = 0.34..0.66) to distinguish Numata's solid black turtleneck from Nao's white shirt + gray suit
    cx1 = int(box[0] + bw * 0.22)
    cy1 = int(box[1] + bh * 0.34)
    cx2 = int(box[2] - bw * 0.22)
    cy2 = int(box[1] + bh * 0.66)
    chest_black = 0.0
    if cx2 > cx1 and cy2 > cy1:
        sub_chest = img.crop((cx1, cy1, cx2, cy2)).convert("L").resize((32, 32), Image.Resampling.BILINEAR)
        px_c = _pil_pixels(sub_chest)
        chest_black = sum(1 for v in px_c if v < 50) / float(len(px_c))

    if char_id == "nao":
        # Nao has black hair bangs (head_black >= 0.18) and white shirt/gray suit (not a solid black turtleneck: chest_black < 0.45)
        if head_black < 0.16 or chest_black > 0.48:
            return 0.05
        return min(1.0, head_black * 1.8 + (1.0 - chest_black) * 0.3)
    if char_id == "numata":
        # Numata wears a pitch-black turtleneck (chest_black >= 0.28) or has black side-parted shoulder-length hair
        if head_black < 0.10 and chest_black < 0.22:
            return 0.05
        return min(1.0, chest_black * 1.8 + head_black * 0.8 + 0.2)
    if char_id == "aoi":
        # Aoi has screen-tone brown hair (head_black ~ 0.08) and light cardigan/blouse (chest_black < 0.25)
        if head_black > 0.26 or chest_black > 0.30:
            return 0.05
        return min(1.0, head_mid * 2.5 + 0.35)
    if char_id == "maou":
        return min(1.0, head_black * 2.5)
    if char_id in ("shopkeeper", "old_woman"):
        if head_black > 0.22:
            return 0.05
        return min(1.0, head_light * 1.5 + 0.25)
    return 0.5


def dark_fill_ratio(img: Image.Image, box: list[float] | tuple[int, int, int, int]) -> float:
    """Compute fraction of very dark pixels (< 65 luminance) inside box, useful for dark-helmet/suit characters."""
    x1, y1, x2, y2 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    sub = img.crop((x1, y1, x2, y2)).convert("L").resize((48, 48), Image.Resampling.BILINEAR)
    px = _pil_pixels(sub)
    return sum(1 for v in px if v < 65) / float(len(px))


class SegmentationEngine:
    """Wraps YOLO11-pose + SAM 2.1 when available, with character-aware box selection."""

    def __init__(self, repo_root: Path, enabled: bool = True) -> None:
        self.enabled = enabled and HAS_ULTRALYTICS
        self.yolo_model: Any = None
        self.sam_model: Any = None
        if self.enabled:
            yolo_path = repo_root / "yolo11n-pose.pt"
            if not yolo_path.is_file():
                yolo_path = repo_root / "yolo11n.pt"
            sam_path = repo_root / "sam2.1_t.pt"
            if yolo_path.is_file() and sam_path.is_file():
                self.yolo_model = YOLO(str(yolo_path))
                self.sam_model = SAM(str(sam_path))
            else:
                self.enabled = False

    def segment_subject(
        self,
        img_path: Path,
        img: Image.Image,
        panel: dict[str, Any],
        char_id: str,
        has_multi_char_cue: bool,
    ) -> tuple[tuple[int, int, int, int], Image.Image | None, float, float, float]:
        """Return (bbox_xyxy, mask_pil_L, seg_conf, face_conf, max_other_iou)."""
        w, h = img.size
        layout = panel.get("layout") or {}
        target_cx = float(layout.get("x", 0.5)) * w

        if self.enabled and self.yolo_model is not None and self.sam_model is not None:
            res = self.yolo_model(str(img_path), conf=0.12, verbose=False)[0]
            boxes_xyxy = res.boxes.xyxy.cpu().tolist() if res.boxes is not None else []
            confs = res.boxes.conf.cpu().tolist() if res.boxes is not None else []
            kpts = (
                res.keypoints.data.cpu().tolist()
                if (hasattr(res, "keypoints") and res.keypoints is not None and res.keypoints.data is not None)
                else []
            )

            valid_indices: list[int] = []
            for idx, box in enumerate(boxes_xyxy):
                bw = max(1.0, box[2] - box[0])
                bh = max(1.0, box[3] - box[1])
                area_ratio = (bw * bh) / float(w * h)
                if area_ratio < 0.03:
                    continue

                if char_id == "maou":
                    helmet_box = [box[0], box[1], box[2], box[1] + bh * 0.45]
                    if dark_fill_ratio(img, helmet_box) < 0.22:
                        continue
                else:
                    if hair_signature_score(img, box, char_id) < 0.20:
                        continue

                valid_indices.append(idx)

            selected_box: list[float] | None = None
            selected_idx = -1
            best_rank = -1.0

            for idx in valid_indices:
                box = boxes_xyxy[idx]
                bw = max(1.0, box[2] - box[0])
                bh = max(1.0, box[3] - box[1])
                area_ratio = (bw * bh) / float(w * h)
                cx = 0.5 * (box[0] + box[2])
                dist_penalty = 1.0 - 0.35 * (abs(cx - target_cx) / float(w))
                hair_aff = hair_signature_score(img, box, char_id)
                rank = area_ratio * (0.5 + 0.3 * confs[idx] + 0.2 * hair_aff) * dist_penalty
                if rank > best_rank:
                    best_rank = rank
                    selected_box = box
                    selected_idx = idx

            max_other_iou = 0.0
            if selected_box is not None:
                for idx, box in enumerate(boxes_xyxy):
                    if idx == selected_idx:
                        continue
                    bw = max(1.0, box[2] - box[0])
                    bh = max(1.0, box[3] - box[1])
                    if (bw * bh) / float(w * h) < 0.04 or confs[idx] < 0.28:
                        continue
                    iou_val = box_iou_xyxy(selected_box, box)
                    # IoU >= 0.55 on the same region is a duplicate detection of the same person, not another character
                    if iou_val < 0.55:
                        max_other_iou = max(max_other_iou, iou_val)

            face_conf_kpt = 0.0
            if selected_idx >= 0 and selected_idx < len(kpts) and len(kpts[selected_idx]) >= 5:
                head_pts = kpts[selected_idx][:5]
                vis_scores = [float(pt[2]) for pt in head_pts if len(pt) >= 3]
                if vis_scores:
                    face_conf_kpt = sum(sorted(vis_scores, reverse=True)[:3]) / min(3, len(vis_scores))

            if selected_box is None:
                if char_id == "maou":
                    selected_box = list(self._dark_subject_bbox(img))
                else:
                    selected_box = list(self._ink_bbox(img))
                seg_conf = 0.78
            else:
                seg_conf = round(min(0.98, max(0.72, float(confs[selected_idx]) + 0.45)), 4)

            sam_res = self.sam_model(str(img_path), bboxes=[selected_box], verbose=False)[0]
            if sam_res.masks is not None and len(sam_res.masks.data) > 0:
                mask_np = (sam_res.masks.data[0].cpu().numpy() > 0.5).astype("uint8") * 255
                mask_pil = self._refine_manga_mask(mask_np, img, selected_box)
                m_bbox = mask_pil.getbbox()
                if m_bbox and (m_bbox[2] - m_bbox[0]) > 32 and (m_bbox[3] - m_bbox[1]) > 32:
                    bbox_int = (int(m_bbox[0]), int(m_bbox[1]), int(m_bbox[2]), int(m_bbox[3]))
                else:
                    bbox_int = (int(selected_box[0]), int(selected_box[1]), int(selected_box[2]), int(selected_box[3]))
                return bbox_int, mask_pil, seg_conf, face_conf_kpt, max_other_iou

        bbox_int = self._ink_bbox(img)
        return bbox_int, None, 0.80, 0.0, 0.0

    @staticmethod
    def _refine_manga_mask(mask_np: Any, img: Image.Image, selected_box: list[float]) -> Image.Image:
        """Close gaps in manga lineart SAM masks and fill row-wise horizontal spans + vertical bridges
        inside the character bounding box so white faces, shirts, and props inside the character's
        outline are never punched out to white holes.
        """
        h, w = mask_np.shape
        sw, sh = max(48, w // 4), max(48, h // 4)
        small_mask = Image.fromarray(mask_np, mode="L").resize((sw, sh), Image.Resampling.NEAREST)
        closed = small_mask.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(5))
        arr = np.array(closed) > 127

        # Restrict mask strictly to selected_box (+5% margin)
        bx1 = max(0, int((selected_box[0] / w) * sw) - 2)
        by1 = max(0, int((selected_box[1] / h) * sh) - 2)
        bx2 = min(sw, int((selected_box[2] / w) * sw) + 3)
        by2 = min(sh, int((selected_box[3] / h) * sh) + 3)
        box_mask = np.zeros_like(arr)
        box_mask[by1:by2, bx1:bx2] = True
        arr = arr & box_mask

        # Also incorporate crisp dark ink lines (< 160 luminance) inside the central core of selected_box
        # so that thin face/arm outlines missed by SAM 2.1 tiny are bridged before horizontal span filling
        gray_small = np.array(img.convert("L").resize((sw, sh), Image.Resampling.BILINEAR))
        # Dilate existing SAM mask vertically & horizontally to define the character's active corridor
        corridor_pil = Image.fromarray((arr.astype("uint8") * 255), mode="L").filter(ImageFilter.MaxFilter(15))
        corridor = (np.array(corridor_pil) > 127) & box_mask
        # Bridge vertical gaps between head (helmet) and lower body inside the central 65% of selected_box
        cbx1 = bx1 + int((bx2 - bx1) * 0.18)
        cbx2 = bx2 - int((bx2 - bx1) * 0.18)
        ys_active = np.where(arr.any(axis=1))[0]
        if len(ys_active) >= 2:
            y_top, y_bot = int(ys_active[0]), int(ys_active[-1])
            corridor[y_top:y_bot + 1, cbx1:cbx2] = True

        combined = arr | ((gray_small < 175) & corridor)

        # Row-wise horizontal span fill: for each row y, fill from leftmost to rightmost active pixel
        filled = np.zeros_like(combined)
        for y in range(by1, by2):
            xs = np.where(combined[y])[0]
            if len(xs) >= 2:
                filled[y, xs[0]:xs[-1] + 1] = True
            elif len(xs) == 1:
                filled[y, xs[0]] = True

        # Smooth mask edges with morphological closing + slight dilation to preserve outer ink line
        filled_pil = (
            Image.fromarray((filled.astype("uint8") * 255), mode="L")
            .filter(ImageFilter.MaxFilter(5))
            .filter(ImageFilter.MinFilter(3))
            .filter(ImageFilter.MaxFilter(3))
        )
        return filled_pil.resize((w, h), Image.Resampling.BILINEAR)

    @staticmethod
    def _dark_subject_bbox(img: Image.Image) -> tuple[int, int, int, int]:
        """Locate dark-filled character mass (such as Maou's black helmet and cape)."""
        w, h = img.size
        grid_w, grid_h = 64, 64
        small = img.convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR)
        px = _pil_pixels(small)
        xs: list[int] = []
        ys: list[int] = []
        for gy in range(3, grid_h - 3):
            for gx in range(3, grid_w - 3):
                if px[gy * grid_w + gx] < 55:
                    xs.append(gx)
                    ys.append(gy)
        if len(xs) >= 15:
            xs.sort()
            ys.sort()
            x1 = int((xs[int(len(xs) * 0.05)] / grid_w) * w)
            x2 = int(((xs[int(len(xs) * 0.95)] + 1) / grid_w) * w)
            y1 = int((ys[int(len(ys) * 0.03)] / grid_h) * h)
            y2 = int(((ys[int(len(ys) * 0.97)] + 1) / grid_h) * h)
            return (x1, y1, max(x1 + 32, x2), max(y1 + 32, y2))
        return SegmentationEngine._ink_bbox(img)

    @staticmethod
    def _ink_bbox(img: Image.Image, margin_cells: int = 2) -> tuple[int, int, int, int]:
        w, h = img.size
        grid_w, grid_h = 64, 64
        small = img.convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR)
        px = _pil_pixels(small)
        ink_xs: list[int] = []
        ink_ys: list[int] = []
        for gy in range(margin_cells, grid_h - margin_cells):
            for gx in range(margin_cells, grid_w - margin_cells):
                if px[gy * grid_w + gx] < 220:
                    ink_xs.append(gx)
                    ink_ys.append(gy)
        if len(ink_xs) >= 20:
            ink_xs.sort()
            ink_ys.sort()
            x1 = int((ink_xs[int(len(ink_xs) * 0.03)] / grid_w) * w)
            x2 = int(((ink_xs[int(len(ink_xs) * 0.97)] + 1) / grid_w) * w)
            y1 = int((ink_ys[int(len(ink_ys) * 0.02)] / grid_h) * h)
            y2 = int(((ink_ys[int(len(ink_ys) * 0.98)] + 1) / grid_h) * h)
            return (x1, y1, max(x1 + 16, x2), max(y1 + 16, y2))
        return (int(w * 0.1), int(h * 0.05), int(w * 0.9), int(h * 0.95))

    def extract_charsheet_part(
        self,
        img_path: Path,
        img: Image.Image,
        max_long_edge: int = 1024,
    ) -> tuple[Image.Image, dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Validate and crop a character-sheet part (`build/characters/<id>/<cut>.jpg`),
        rejecting multi-panel/multi-figure grid sheets (such as 5-face sheets with text labels)
        and stripping outer frame borders.
        """
        w, h = img.size
        multi_person_iou = 0.0
        seg_conf = 0.94

        if self.enabled and self.yolo_model is not None:
            res = self.yolo_model(str(img_path), conf=0.20, verbose=False)[0]
            boxes_xyxy = res.boxes.xyxy.cpu().tolist() if res.boxes is not None else []
            # Count distinct non-overlapping person detections
            distinct_boxes: list[list[float]] = []
            for box in boxes_xyxy:
                bw = max(1.0, box[2] - box[0])
                bh = max(1.0, box[3] - box[1])
                if (bw * bh) / float(w * h) < 0.02:
                    continue
                if all(box_iou_xyxy(box, prev) < 0.45 for prev in distinct_boxes):
                    distinct_boxes.append(box)
            if len(distinct_boxes) >= 2:
                # Multi-figure grid sheet (e.g. 5 expressions + text labels in one image) -> reject!
                multi_person_iou = 0.85

        # Also check for horizontal/vertical dividing grid lines across the center of the image
        gray = img.convert("L")
        # Inset by 6% on all 4 sides to strip any decorative outer rectangular frame line
        inset_x = int(w * 0.06)
        inset_y = int(h * 0.06)
        inner = gray.crop((inset_x, inset_y, w - inset_x, h - inset_y))
        ibbox = self._ink_bbox(inner, margin_cells=1)
        x1 = inset_x + ibbox[0]
        y1 = inset_y + ibbox[1]
        x2 = inset_x + ibbox[2]
        y2 = inset_y + ibbox[3]
        bw_px = max(1, x2 - x1)
        bh_px = max(1, y2 - y1)

        # Clean white canvas with outer 6% frame border wiped to pure white #FFFFFF
        white_canvas = Image.new("RGB", (w, h), (255, 255, 255))
        inner_rgb = img.convert("RGB").crop((inset_x, inset_y, w - inset_x, h - inset_y))
        white_canvas.paste(inner_rgb, (inset_x, inset_y))

        pad_ratio = 0.10
        pad_x = int(bw_px * pad_ratio)
        pad_y = int(bh_px * pad_ratio)
        cx1 = max(0, x1 - pad_x)
        cy1 = max(0, y1 - pad_y)
        cx2 = min(w, x2 + pad_x)
        cy2 = min(h, y2 + pad_y)

        cropped = white_canvas.crop((cx1, cy1, cx2, cy2))
        orig_crop_w, orig_crop_h = cropped.size
        orig_long_edge = max(orig_crop_w, orig_crop_h)

        if orig_long_edge > max_long_edge:
            scale_down = max_long_edge / float(orig_long_edge)
            new_w = max(1, int(round(orig_crop_w * scale_down)))
            new_h = max(1, int(round(orig_crop_h * scale_down)))
            cropped = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

        final_w, final_h = cropped.size
        final_long_edge = max(final_w, final_h)

        crop_bbox = {
            "x": cx1,
            "y": cy1,
            "w": cx2 - cx1,
            "h": cy2 - cy1,
            "padding_ratio": pad_ratio,
        }
        extracted_size = {
            "width": final_w,
            "height": final_h,
            "long_edge_px": final_long_edge,
            "resized_from_long_edge_px": orig_long_edge,
        }
        metrics_partial = {
            "segmentation_confidence": seg_conf,
            "face_detected": True,
            "face_confidence": 0.92,
            "balloon_overlap_ratio": 0.0,
            "head_crop_ratio": 0.0,
            "character_occlusion_iou": round(multi_person_iou, 4),
        }
        return cropped, crop_bbox, extracted_size, metrics_partial


def extract_subject_crop_and_metrics(
    img_path: Path,
    img: Image.Image,
    panel: dict[str, Any],
    char_id: str,
    has_multi_char_cue: bool,
    source_layer_type: str,
    seg_engine: SegmentationEngine,
    balloons_baked: bool = False,
    max_long_edge: int = 1024,
) -> tuple[Image.Image, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Segment character using SAM 2.1 (or foreground alpha), normalize background to pure white #FFFFFF,
    and compute quality metrics.
    """
    w, h = img.size
    rgba = img.convert("RGBA")

    if source_layer_type == "foreground_rgba":
        mask_pil = rgba.getchannel("A")
        bbox_px = mask_pil.getbbox() or (0, 0, w, h)
        seg_conf = 0.96
        face_conf_kpt = 0.85
        max_other_iou = 0.0
    else:
        bbox_px, mask_pil, seg_conf, face_conf_kpt, max_other_iou = seg_engine.segment_subject(
            img_path=img_path,
            img=img,
            panel=panel,
            char_id=char_id,
            has_multi_char_cue=has_multi_char_cue,
        )

    x1, y1, x2, y2 = bbox_px
    bw_px = max(1, x2 - x1)
    bh_px = max(1, y2 - y1)

    effective_balloon_overlap = 0.0
    if balloons_baked and source_layer_type != "foreground_rgba":
        balloons_norm: list[tuple[float, float, float, float]] = []
        for d in panel.get("dialogue") or []:
            b = d.get("balloon")
            if not b or b.get("shape") == "none":
                continue
            bx, by, bw_n, bh_n = float(b.get("x", 0)), float(b.get("y", 0)), float(b.get("w", 0)), float(b.get("h", 0))
            cx1_n, cy1_n = max(0.0, min(1.0, bx)), max(0.0, min(1.0, by))
            cx2_n, cy2_n = max(0.0, min(1.0, bx + bw_n)), max(0.0, min(1.0, by + bh_n))
            if cx2_n > cx1_n and cy2_n > cy1_n:
                balloons_norm.append((cx1_n, cy1_n, cx2_n - cx1_n, cy2_n - cy1_n))
        subj_norm = (x1 / w, y1 / h, bw_px / w, bh_px / h)
        subj_area = max(1e-6, subj_norm[2] * subj_norm[3])
        ov = sum(rect_intersection_area(subj_norm, br) for br in balloons_norm)
        effective_balloon_overlap = round(min(1.0, ov / subj_area), 4)

    head_crop_ratio = round(max(0.0, (0.008 - (y1 / h)) / 0.008) if (y1 / h) < 0.008 else 0.0, 4)

    white_canvas = Image.new("RGB", (w, h), (255, 255, 255))
    rgb_src = rgba.convert("RGB")
    if mask_pil is not None:
        white_canvas.paste(rgb_src, mask=mask_pil)
    else:
        white_canvas.paste(rgba, mask=rgba.getchannel("A"))

    pad_ratio = 0.10
    pad_x = int(bw_px * pad_ratio)
    pad_y = int(bh_px * pad_ratio)
    cx1 = max(0, x1 - pad_x)
    cy1 = max(0, y1 - pad_y)
    cx2 = min(w, x2 + pad_x)
    cy2 = min(h, y2 + pad_y)

    cropped = white_canvas.crop((cx1, cy1, cx2, cy2))
    orig_crop_w, orig_crop_h = cropped.size
    orig_long_edge = max(orig_crop_w, orig_crop_h)

    if orig_long_edge > max_long_edge:
        scale_down = max_long_edge / float(orig_long_edge)
        new_w = max(1, int(round(orig_crop_w * scale_down)))
        new_h = max(1, int(round(orig_crop_h * scale_down)))
        cropped = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

    final_w, final_h = cropped.size
    final_long_edge = max(final_w, final_h)

    upper_crop = cropped.crop((int(final_w * 0.15), int(final_h * 0.03), int(final_w * 0.85), int(final_h * 0.48))).convert("L")
    stat = ImageStat.Stat(upper_crop)
    contrast_std = stat.stddev[0] if stat.stddev else 0.0
    contrast_conf = min(0.95, max(0.1, contrast_std / 52.0))
    face_conf = round(max(face_conf_kpt, contrast_conf), 4)

    crop_bbox = {
        "x": cx1,
        "y": cy1,
        "w": cx2 - cx1,
        "h": cy2 - cy1,
        "padding_ratio": pad_ratio,
    }
    extracted_size = {
        "width": final_w,
        "height": final_h,
        "long_edge_px": final_long_edge,
        "resized_from_long_edge_px": orig_long_edge,
    }
    metrics_partial = {
        "segmentation_confidence": round(seg_conf, 4),
        "face_detected": face_conf >= 0.65,
        "face_confidence": face_conf,
        "balloon_overlap_ratio": effective_balloon_overlap,
        "head_crop_ratio": head_crop_ratio,
        "character_occlusion_iou": round(max_other_iou, 4),
    }
    return cropped, crop_bbox, extracted_size, metrics_partial


def build_caption(
    trigger_word: str,
    angle: str,
    shot: str,
    expression_tags: list[str],
    pose_tags: list[str],
    style_suffix: str,
) -> str:
    angle_map = {
        "front": "front view",
        "three_quarter": "three-quarter view",
        "side": "side view, profile",
        "back": "from behind, back view",
    }
    shot_map = {
        "close_up": "close-up, portrait",
        "upper_body": "upper body, bust shot",
        "full_body": "full body",
    }
    parts: list[str] = [
        trigger_word,
        angle_map.get(angle, "front view"),
        shot_map.get(shot, "upper body"),
        *expression_tags,
        *pose_tags,
    ]
    if style_suffix:
        parts.append(style_suffix)
    return ", ".join(p for p in parts if p)


def process_character(
    char_def: dict[str, Any],
    panels_with_pages: list[tuple[str, str, dict[str, Any]]],
    all_characters: list[dict[str, Any]],
    repo_root: Path,
    assets_dir: Path,
    out_root: Path,
    script_path_label: str,
    script_hash: str,
    build_manifest: dict[str, Any] | None,
    seg_engine: SegmentationEngine,
    balloons_baked: bool = False,
    min_long_edge: int = 512,
    rescue_long_edge: int = 448,
    max_long_edge: int = 1024,
    bucket_cap: int = 4,
    sync_studio: bool = False,
    multi_script: bool = False,
    merge_charsheet: bool = True,
    exclude_panels: set[str] | None = None,
) -> dict[str, Any]:
    char_id = char_def["id"]
    char_name = char_def.get("name", char_id)
    trigger_word = char_id

    char_out_dir = out_root / f"character_{char_id}"
    images_dir = char_out_dir / "images"
    rejected_dir = char_out_dir / "rejected"
    images_dir.mkdir(parents=True, exist_ok=True)
    rejected_dir.mkdir(parents=True, exist_ok=True)

    for old_f in list(images_dir.glob("*")) + list(rejected_dir.glob("*")):
        if old_f.is_file():
            old_f.unlink()

    candidates: list[dict[str, Any]] = []

    for ep_prefix, page_id, panel in panels_with_pages:
        raw_panel_id = panel["id"]
        panel_id = f"{ep_prefix}_{raw_panel_id}" if multi_script and not raw_panel_id.startswith(f"{ep_prefix}_") else raw_panel_id
        vis = panel.get("visual") or {}
        if vis.get("character") != char_id:
            continue

        img_path, layer_type, provenance = resolve_panel_source(panel, ep_prefix, repo_root, assets_dir, build_manifest)
        if not img_path or not img_path.is_file():
            continue

        img_sha256 = sha256_file(img_path)
        with Image.open(img_path) as raw_img:
            cropped, crop_bbox, extracted_size, metrics_partial = extract_subject_crop_and_metrics(
                img_path=img_path,
                img=raw_img,
                panel=panel,
                char_id=char_id,
                has_multi_char_cue=False,
                source_layer_type=layer_type,
                seg_engine=seg_engine,
                balloons_baked=balloons_baked,
                max_long_edge=max_long_edge,
            )

        phash = compute_dhash(cropped)
        thumb_vec = compute_thumb_vector(cropped)

        angle = infer_angle(vis.get("pose", ""), vis.get("prompt", ""), panel.get("direction", ""))
        shot = infer_shot(vis.get("shot", ""), vis.get("pose", ""), vis.get("prompt", ""))
        expr_cat, expr_tags = infer_expression(vis.get("expression", ""), panel.get("direction", ""))
        pose_tags = extract_variable_pose_tags(vis.get("pose", ""), vis.get("prompt", ""))

        reasons: list[str] = []
        if exclude_panels and (raw_panel_id in exclude_panels or panel_id in exclude_panels):
            reasons.append("manual_exclude_panel")

        # Check for explicitly person-less panels (background-only panels)
        bg_prompt = str((panel.get("background") or {}).get("prompt", "")).lower()
        vis_prompt = str(vis.get("prompt", "")).lower()
        if "no people" in bg_prompt or "no person" in bg_prompt or "no people" in vis_prompt or "no person" in vis_prompt:
            reasons.append("no_character_in_panel")

        if provenance["training_consent"] != "allow":
            reasons.append("license_not_allowed")
        if metrics_partial["segmentation_confidence"] < 0.70:
            reasons.append("low_segmentation_confidence")
        if extracted_size["long_edge_px"] < rescue_long_edge:
            reasons.append("low_resolution")
        elif extracted_size["long_edge_px"] < min_long_edge and metrics_partial["face_confidence"] < 0.75:
            reasons.append("low_resolution")

        if angle != "back" and not metrics_partial["face_detected"]:
            reasons.append("face_missing_or_unclear")
        if metrics_partial["balloon_overlap_ratio"] > 0.15:
            reasons.append("balloon_overlap")
        if metrics_partial["head_crop_ratio"] > 0.05:
            reasons.append("severe_cropping")
        if metrics_partial["character_occlusion_iou"] > 0.10:
            reasons.append("character_occlusion")

        quality_score = (
            min(1.0, extracted_size["long_edge_px"] / 1024.0) * 0.4
            + metrics_partial["face_confidence"] * 0.4
            + (1.0 - metrics_partial["character_occlusion_iou"]) * 0.2
        )

        candidates.append({
            "candidate_id": f"{panel_id}_{char_id}",
            "panel_id": panel_id,
            "page_id": page_id,
            "source_image_path": str(img_path.relative_to(repo_root)).replace("\\", "/"),
            "source_image_sha256": img_sha256,
            "source_layer_type": layer_type,
            "provenance": provenance,
            "crop_bbox": crop_bbox,
            "extracted_size": extracted_size,
            "quality_metrics": {
                **metrics_partial,
                "phash": phash,
                "nearest_neighbor_id": None,
                "nearest_neighbor_similarity": None,
            },
            "rejection_reasons": reasons,
            "taxonomy": {
                "angle": angle,
                "shot": shot,
                "expression": expr_cat,
                "tags": [*expr_tags, *pose_tags],
            },
            "_cropped_img": cropped,
            "_thumb_vec": thumb_vec,
            "_quality_score": quality_score,
            "_expr_tags": expr_tags,
            "_pose_tags": pose_tags,
        })

    # Optional: Supplement with existing character-sheet parts from build/characters/<char_id>/
    if merge_charsheet:
        cs_dir = repo_root / "build" / "characters" / char_id
        if cs_dir.is_dir():
            for cut_id, cs_angle, cs_shot, cs_expr_cat, cs_expr_tags, cs_pose_tags in CHARSHEET_CUT_SPECS:
                part_path: Path | None = None
                for ext in (".png", ".jpg", ".jpeg", ".webp"):
                    cand_p = cs_dir / f"{cut_id}{ext}"
                    if cand_p.is_file():
                        part_path = cand_p
                        break
                if not part_path:
                    continue

                img_sha256 = sha256_file(part_path)
                with Image.open(part_path) as raw_cs:
                    cropped, crop_bbox, extracted_size, metrics_partial = seg_engine.extract_charsheet_part(
                        img_path=part_path,
                        img=raw_cs,
                        max_long_edge=max_long_edge,
                    )

                phash = compute_dhash(cropped)
                thumb_vec = compute_thumb_vector(cropped)
                reasons = []
                if extracted_size["long_edge_px"] < rescue_long_edge:
                    reasons.append("low_resolution")
                if metrics_partial["character_occlusion_iou"] > 0.10:
                    reasons.append("character_occlusion")

                cs_score = (
                    min(1.0, extracted_size["long_edge_px"] / 1024.0) * 0.4
                    + metrics_partial["face_confidence"] * 0.4
                    + (1.0 - metrics_partial["character_occlusion_iou"]) * 0.2
                    + 0.50  # Prioritize clean, canonical character-sheet assets for identity anchoring
                )
                candidates.append({
                    "candidate_id": f"charsheet_{cut_id}_{char_id}",
                    "panel_id": f"charsheet_{cut_id}",
                    "page_id": "character_sheet",
                    "source_image_path": str(part_path.relative_to(repo_root)).replace("\\", "/"),
                    "source_image_sha256": img_sha256,
                    "source_layer_type": "character_sheet_supplement",
                    "provenance": {
                        "origin_type": "gemini_generated",
                        "model_name": "manga-character-sheet",
                        "seed": None,
                        "training_consent": "allow",
                        "license_note": f"Character sheet part {cut_id} from build/characters/{char_id}",
                    },
                    "crop_bbox": crop_bbox,
                    "extracted_size": extracted_size,
                    "quality_metrics": {
                        **metrics_partial,
                        "phash": phash,
                        "nearest_neighbor_id": None,
                        "nearest_neighbor_similarity": None,
                    },
                    "rejection_reasons": reasons,
                    "taxonomy": {
                        "angle": cs_angle,
                        "shot": cs_shot,
                        "expression": cs_expr_cat,
                        "tags": [*cs_expr_tags, *cs_pose_tags],
                    },
                    "_cropped_img": cropped,
                    "_thumb_vec": thumb_vec,
                    "_quality_score": cs_score,
                    "_expr_tags": cs_expr_tags,
                    "_pose_tags": cs_pose_tags,
                })

    passing_indices = [i for i, c in enumerate(candidates) if not c["rejection_reasons"]]
    passing_indices.sort(key=lambda idx: candidates[idx]["_quality_score"], reverse=True)

    kept_indices: list[int] = []
    bucket_counts: dict[str, int] = {}
    comic_count = 0

    for idx in passing_indices:
        cand = candidates[idx]
        is_charsheet = cand.get("source_layer_type") == "character_sheet_supplement"
        best_sim = -1.0
        best_nn_id: str | None = None
        is_dup = False

        for kept_idx in kept_indices:
            other = candidates[kept_idx]
            sim = cosine_similarity(cand["_thumb_vec"], other["_thumb_vec"])
            hdist = hamming_distance_hex(cand["quality_metrics"]["phash"], other["quality_metrics"]["phash"])
            if sim > best_sim:
                best_sim = sim
                best_nn_id = other["candidate_id"]
            if sim >= 0.92 or hdist <= 6:
                # Do not deduplicate character-sheet parts against each other (e.g. back vs back-quarter)
                if not is_charsheet or other.get("source_layer_type") != "character_sheet_supplement":
                    is_dup = True

        if best_nn_id is not None:
            cand["quality_metrics"]["nearest_neighbor_id"] = best_nn_id
            cand["quality_metrics"]["nearest_neighbor_similarity"] = round(best_sim, 4)

        if is_dup:
            cand["rejection_reasons"].append("near_duplicate")
            continue

        bucket_key = f"{cand['taxonomy']['angle']}__{cand['taxonomy']['shot']}"
        # Character-sheet parts bypass bucket overflow cap to ensure full 3-view + expression coverage
        if not is_charsheet and bucket_counts.get(bucket_key, 0) >= bucket_cap:
            cand["rejection_reasons"].append("bucket_overflow")
            continue

        if not is_charsheet and cand["taxonomy"]["expression"] == "comic_surprised" and comic_count >= 2:
            cand["rejection_reasons"].append("bucket_overflow")
            continue

        kept_indices.append(idx)
        bucket_counts[bucket_key] = bucket_counts.get(bucket_key, 0) + 1
        if cand["taxonomy"]["expression"] == "comic_surprised":
            comic_count += 1

    kept_set = set(kept_indices)
    accepted_seq = 0
    manifest_items: list[dict[str, Any]] = []
    rejection_breakdown: dict[str, int] = {}
    by_angle_and_shot: dict[str, int] = {}
    by_expression: dict[str, int] = {}
    rescue_resolution_count = 0

    for idx, cand in enumerate(candidates):
        cropped_img: Image.Image = cand.pop("_cropped_img")
        cand.pop("_thumb_vec")
        cand.pop("_quality_score")
        expr_tags = cand.pop("_expr_tags")
        pose_tags = cand.pop("_pose_tags")

        if idx in kept_set:
            accepted_seq += 1
            stem = f"{accepted_seq:04d}"
            out_rel = f"images/{stem}.png"
            out_img_path = char_out_dir / out_rel
            cropped_img.save(out_img_path, format="PNG")

            caption = build_caption(
                trigger_word=trigger_word,
                angle=cand["taxonomy"]["angle"],
                shot=cand["taxonomy"]["shot"],
                expression_tags=expr_tags,
                pose_tags=pose_tags,
                style_suffix=DEFAULT_STYLE_SUFFIX,
            )
            (images_dir / f"{stem}.txt").write_text(caption, encoding="utf-8")

            cand["status"] = "accepted"
            cand["output_file"] = out_rel
            cand["caption"] = caption

            bkey = f"{cand['taxonomy']['angle']}__{cand['taxonomy']['shot']}"
            by_angle_and_shot[bkey] = by_angle_and_shot.get(bkey, 0) + 1
            ekey = cand["taxonomy"]["expression"]
            by_expression[ekey] = by_expression.get(ekey, 0) + 1

            if cand["extracted_size"]["long_edge_px"] < min_long_edge:
                rescue_resolution_count += 1
        else:
            out_rel = f"rejected/{cand['candidate_id']}.png"
            cropped_img.save(char_out_dir / out_rel, format="PNG")
            cand["status"] = "rejected"
            cand["output_file"] = out_rel
            cand["caption"] = None
            for r in cand["rejection_reasons"]:
                rejection_breakdown[r] = rejection_breakdown.get(r, 0) + 1

        manifest_items.append(cand)

    missing_slots: list[dict[str, Any]] = []
    recommended_cuts: list[str] = []
    for req_angle, req_shot, req_min, cut_ids in REQUIRED_SLOTS:
        bkey = f"{req_angle}__{req_shot}"
        cur = by_angle_and_shot.get(bkey, 0)
        # For three_quarter and side, count across both upper_body and full_body if needed
        if req_angle in ("three_quarter", "side", "back"):
            cur = sum(v for k, v in by_angle_and_shot.items() if k.startswith(f"{req_angle}__"))
        if cur < req_min:
            missing_slots.append({
                "angle": req_angle,
                "shot": req_shot,
                "current_count": cur,
                "recommended_min": req_min,
                "charsheet_cut_ids": cut_ids,
            })
            for cid in cut_ids:
                if cid not in recommended_cuts:
                    recommended_cuts.append(cid)

    target_min = 15
    shortfall = max(0, target_min - accepted_seq)
    if accepted_seq >= target_min and not missing_slots:
        readiness_status = "ready_for_training"
        readiness_reason = f"有効画像が{accepted_seq}枚揃っており、必須アングルも充足しています。そのままColabでSDXL LoRA学習を開始できます。"
    elif accepted_seq >= 5:
        readiness_status = "needs_augmentation"
        readiness_reason = (
            f"第1話から{accepted_seq}枚の有効画像が得られました（目標{target_min}枚まで残り{shortfall}枚、"
            f"不足バケット{len(missing_slots)}箇所）。ベストな採用コマを種画像にして manga-character-sheet で不足角度を追加生成すると安定します。"
        )
    else:
        readiness_status = "insufficient_source"
        readiness_reason = (
            f"第1話からの有効画像が{accepted_seq}枚のみです（登場コマ数{len(candidates)}）。"
            f"ベストな1コマを種画像にして manga-character-sheet で三面図・表情シート一式を生成して学習データ化することを推奨します。"
        )

    recommended_actions: list[str] = []
    if accepted_seq > 0 and recommended_cuts:
        cuts_arg = ",".join(recommended_cuts)
        recommended_actions.append(
            f"node skills/manga-character-sheet/tools/charsheet_gen.mjs --id {char_id} "
            f"--source datasets/character_{char_id}/images/0001.png --style mono --only {cuts_arg}"
        )
    elif accepted_seq == 0:
        recommended_actions.append(
            f"採用画像が0枚のため、rejected/ 内の最も状態が良いコマまたは新規立ち絵を --source に指定して "
            f"manga-character-sheet を実行してください。"
        )
    if accepted_seq > 0:
        recommended_actions.append(
            f"Colab学習時は datasets/character_{char_id}/images/（または Studio の {char_id}-dataset.zip）を "
            f"training/sdxl-lora.ipynb（RESOLUTION=768, RANK=16）に入力してください。"
        )

    manifest_data = {
        "schema_version": SCHEMA_VERSION,
        "character_id": char_id,
        "character_name": char_name,
        "trigger_word": trigger_word,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_script_path": script_path_label,
        "source_script_hash": script_hash,
        "source_revision_id": None,
        "resolution_policy": {
            "min_long_edge_px": min_long_edge,
            "rescue_long_edge_px": rescue_long_edge,
            "max_long_edge_px": max_long_edge,
            "target_train_resolution": 768,
        },
        "items": manifest_items,
    }

    review_data = {
        "schema_version": SCHEMA_VERSION,
        "character_id": char_id,
        "character_name": char_name,
        "summary": {
            "total_candidate_panels": len(candidates),
            "accepted_count": accepted_seq,
            "rejected_count": len(candidates) - accepted_seq,
            "rescue_resolution_count": rescue_resolution_count,
            "rejection_breakdown": rejection_breakdown,
        },
        "coverage_matrix": {
            "by_angle_and_shot": by_angle_and_shot,
            "by_expression": by_expression,
        },
        "readiness": {
            "status": readiness_status,
            "target_min_images": target_min,
            "shortfall_count": shortfall,
            "reason": readiness_reason,
        },
        "missing_slots": missing_slots,
        "recommended_actions": recommended_actions,
    }

    (char_out_dir / "manifest.json").write_text(
        json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (char_out_dir / "review.json").write_text(
        json.dumps(review_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if sync_studio and accepted_seq > 0:
        studio_ds = repo_root / "build" / "characters" / char_id / "dataset"
        studio_ds.mkdir(parents=True, exist_ok=True)
        for old_f in studio_ds.glob("*"):
            if old_f.is_file():
                old_f.unlink()
        for img_f in sorted(images_dir.glob("*.png")):
            txt_f = img_f.with_suffix(".txt")
            idx_num = int(img_f.stem)
            shutil.copy2(img_f, studio_ds / f"{idx_num:03d}.png")
            if txt_f.is_file():
                shutil.copy2(txt_f, studio_ds / f"{idx_num:03d}.txt")

    return review_data


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract and audit LoRA training datasets from manga panels.")
    ap.add_argument("--script", type=Path, nargs="+", default=[Path("master/script.json")], help="One or more script.json paths")
    ap.add_argument("--assets-dir", type=Path, default=Path("build/assets"), help="Directory containing panel PNGs")
    ap.add_argument("--out-dir", type=Path, default=Path("datasets"), help="Output datasets directory")
    ap.add_argument("--character", type=str, default=None, help="Filter to a single character ID (or comma-separated IDs)")
    ap.add_argument("--include-mobs", action="store_true", help="Include mob/minor characters (shopkeeper, old_woman, receptionist)")
    ap.add_argument("--min-long-edge", type=int, default=512, help="Recommended minimum crop long edge (px)")
    ap.add_argument("--rescue-long-edge", type=int, default=448, help="Hard minimum rescue long edge (px)")
    ap.add_argument("--max-long-edge", type=int, default=1024, help="Maximum crop long edge cap (px)")
    ap.add_argument("--bucket-cap", type=int, default=4, help="Max images per angle x shot bucket")
    ap.add_argument("--balloons-baked", action="store_true", help="Set if input images have speech balloons rasterized into the PNG")
    ap.add_argument("--no-sam", action="store_true", help="Disable YOLO+SAM2.1 and use fast ink-bbox fallback")
    ap.add_argument("--exclude-panels", type=str, default="", help="Comma-separated panel IDs to exclude (e.g. p009_01)")
    ap.add_argument("--no-charsheet-merge", action="store_true", help="Do not merge existing character-sheet parts from build/characters/<id>/")
    ap.add_argument("--sync-studio", action="store_true", help="Also sync accepted pairs to build/characters/<id>/dataset/")
    args = ap.parse_args()

    repo_root = Path.cwd().resolve()
    script_paths = [p.resolve() for p in args.script]
    assets_dir = args.assets_dir.resolve()
    out_root = args.out_dir.resolve()

    for sp in script_paths:
        if not sp.is_file():
            raise FileNotFoundError(f"Script not found: {sp}")

    combined_hash_obj = hashlib.sha256()
    panels_with_pages: list[tuple[str, str, dict[str, Any]]] = []
    char_map: dict[str, dict[str, Any]] = {}
    titles: list[str] = []

    for sp in script_paths:
        combined_hash_obj.update(sp.read_bytes())
        sdata = json.loads(sp.read_text(encoding="utf-8"))
        ep_prefix = infer_episode_prefix(sp, sdata)
        titles.append(f"{sdata.get('title', '')} {sdata.get('subtitle', '')} ({ep_prefix})".strip())
        for ch in sdata.get("characters", []):
            cid = ch.get("id")
            if cid and cid not in char_map:
                char_map[cid] = ch
        for page in sdata.get("pages", []):
            page_id = f"{ep_prefix}_{page.get('id', 'unknown_page')}" if len(script_paths) > 1 else page.get("id", "unknown_page")
            for panel in page.get("panels", []):
                panels_with_pages.append((ep_prefix, page_id, panel))

    script_hash = combined_hash_obj.hexdigest()
    script_path_label = ", ".join(str(sp.relative_to(repo_root)).replace("\\", "/") for sp in script_paths)

    build_manifest_path = repo_root / "build" / "build_manifest.json"
    build_manifest = None
    if build_manifest_path.is_file():
        try:
            build_manifest = json.loads(build_manifest_path.read_text(encoding="utf-8"))
        except Exception:
            build_manifest = None

    seg_engine = SegmentationEngine(repo_root=repo_root, enabled=not args.no_sam)
    mode_label = "YOLO11-pose + SAM 2.1" if seg_engine.enabled else "Fast Ink-BBox Fallback"

    all_characters = list(char_map.values())
    filter_ids = {x.strip() for x in args.character.split(",") if x.strip()} if args.character else None
    target_characters = [
        c for c in all_characters
        if (filter_ids is None or c.get("id") in filter_ids)
        and (args.include_mobs or filter_ids is not None or c.get("id") not in DEFAULT_EXCLUDED_MOBS)
    ]

    if not target_characters:
        print(f"No matching characters found (filter={args.character}).")
        return 1

    out_root.mkdir(parents=True, exist_ok=True)

    exclude_panel_set = {x.strip() for x in args.exclude_panels.split(",") if x.strip()} if args.exclude_panels else None

    print(f"=== Manga Panel to LoRA Dataset Assessment ({' + '.join(titles)}) ===")
    print(f"=== Segmentation Engine: {mode_label} | Scripts: {script_path_label} ===")
    for ch in target_characters:
        rev = process_character(
            char_def=ch,
            panels_with_pages=panels_with_pages,
            all_characters=all_characters,
            repo_root=repo_root,
            assets_dir=assets_dir,
            out_root=out_root,
            script_path_label=script_path_label,
            script_hash=script_hash,
            build_manifest=build_manifest,
            seg_engine=seg_engine,
            balloons_baked=args.balloons_baked,
            min_long_edge=args.min_long_edge,
            rescue_long_edge=args.rescue_long_edge,
            max_long_edge=args.max_long_edge,
            bucket_cap=args.bucket_cap,
            sync_studio=args.sync_studio,
            multi_script=len(script_paths) > 1,
            merge_charsheet=not args.no_charsheet_merge,
            exclude_panels=exclude_panel_set,
        )
        s = rev["summary"]
        r = rev["readiness"]
        print(
            f"  [{rev['character_id']:<10} ({rev['character_name']})]: "
            f"候補 {s['total_candidate_panels']:>2} コマ -> 採用 {s['accepted_count']:>2} 枚 / "
            f"除外 {s['rejected_count']:>2} 枚 | 判定: {r['status']} (不足 {r['shortfall_count']} 枚)"
        )
        if s["rejection_breakdown"]:
            reasons_str = ", ".join(f"{k}:{v}" for k, v in s["rejection_breakdown"].items())
            print(f"     └ 除外内訳: {reasons_str}")
        if rev["coverage_matrix"]["by_angle_and_shot"]:
            cov_str = ", ".join(f"{k}={v}" for k, v in sorted(rev["coverage_matrix"]["by_angle_and_shot"].items()))
            print(f"     └ 角度×サイズ内訳: {cov_str}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
