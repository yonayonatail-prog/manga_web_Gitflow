"""Layer Segmenter: Production layerization engine for MangaGitFlow.

Combines YOLO/SAM (subject identification, bbox, and character separation)
with ROI-guided High-Resolution SkyTNT Anime Segmentation
to produce non-destructive RGBA character assets, crisp binary masks,
and uncompleted background clean plates.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple, Union

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAM_PATH = ROOT / "benchmarks" / "models" / "sam2.1_b.pt"
DEFAULT_ANIME_SEG_PATH = ROOT / "benchmarks" / "models" / "isnetis.onnx"
DEFAULT_YOLO_PATH = ROOT / "yolo11n.pt"
DEFAULT_CACHE_DIR = ROOT / "build" / "cache"


def compute_file_sha256(path: Union[str, Path]) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def get_vram_usage_mb() -> int:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,nounits,noheader"],
            text=True,
            timeout=3
        )
        return int(out.strip().split("\n")[0])
    except Exception:
        return 0


@dataclass
class SegmentedLayer:
    layer_id: str
    layer_type: str  # "character" or "background"
    character_id: Optional[str]
    file: str  # URL path like "/assets/..."
    mask: Optional[str]
    status: str  # "completed", "uncompleted_background", "fallback"
    source_sha256: str
    metadata_file: str
    has_occlusion: bool
    overlap_pixels: int
    group_id: Optional[str]
    transform: Dict[str, Any]


class LayerSegmenter:
    """Production segmentation engine with ROI-guided Anime Seg & YOLO/SAM separation."""

    def __init__(
        self,
        sam_path: Optional[Union[str, Path]] = None,
        anime_seg_path: Optional[Union[str, Path]] = None,
        yolo_path: Optional[Union[str, Path]] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        device: str = "cuda",
    ):
        self.sam_path = Path(sam_path or DEFAULT_SAM_PATH)
        self.anime_seg_path = Path(anime_seg_path or DEFAULT_ANIME_SEG_PATH)
        self.yolo_path = Path(yolo_path or DEFAULT_YOLO_PATH)
        self.cache_dir = Path(cache_dir or DEFAULT_CACHE_DIR)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.device = device

        self._sam_model = None
        self._yolo_model = None
        self._anime_session = None
        self._anime_inputs = None
        self._anime_outputs = None

    def _load_yolo(self):
        if self._yolo_model is not None:
            return self._yolo_model
        if not self.yolo_path.exists():
            raise FileNotFoundError(f"YOLO model not found: {self.yolo_path}")
        from ultralytics import YOLO
        self._yolo_model = YOLO(str(self.yolo_path))
        return self._yolo_model

    def _load_sam(self):
        if self._sam_model is not None:
            return self._sam_model
        if not self.sam_path.exists():
            raise FileNotFoundError(f"SAM 2.1 model not found: {self.sam_path}")
        from ultralytics import SAM
        self._sam_model = SAM(str(self.sam_path))
        return self._sam_model

    def _load_anime_seg(self):
        if self._anime_session is not None:
            return self._anime_session
        if not self.anime_seg_path.exists():
            raise FileNotFoundError(f"Anime Seg ONNX model not found: {self.anime_seg_path}")
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        self._anime_session = ort.InferenceSession(str(self.anime_seg_path), opts, providers=providers)
        self._anime_inputs = self._anime_session.get_inputs()[0].name
        self._anime_outputs = self._anime_session.get_outputs()[0].name
        return self._anime_session

    def _run_anime_seg_on_patch(self, rgb_patch: np.ndarray) -> np.ndarray:
        """Run SkyTNT Anime Segmentation on a cropped patch using letterbox padding."""
        ph, pw = rgb_patch.shape[:2]
        session = self._load_anime_seg()

        # Letterbox to 1024x1024
        scale = 1024.0 / max(ph, pw)
        nh, nw = int(round(ph * scale)), int(round(pw * scale))
        scaled = cv2.resize(rgb_patch, (nw, nh), interpolation=cv2.INTER_LANCZOS4)

        canvas = np.zeros((1024, 1024, 3), dtype=np.uint8)
        pad_top = (1024 - nh) // 2
        pad_left = (1024 - nw) // 2
        canvas[pad_top:pad_top + nh, pad_left:pad_left + nw] = scaled

        # Inference
        inp = canvas.astype(np.float32) / 255.0
        inp = inp.transpose((2, 0, 1))[np.newaxis, ...]
        out = session.run([self._anime_outputs], {self._anime_inputs: inp})[0]

        pred = (out[0, 0] * 255.0).clip(0, 255).astype(np.uint8)
        pred_crop = pred[pad_top:pad_top + nh, pad_left:pad_left + nw]
        return cv2.resize(pred_crop, (pw, ph), interpolation=cv2.INTER_LANCZOS4)

    def segment_panel_image(
        self,
        image_path: Union[str, Path],
        output_dir: Union[str, Path],
        panel_id: str,
        character_ids: Optional[List[str]] = None,
        person_bboxes: Optional[List[List[float]]] = None,
        force: bool = False,
        threshold: int = 60,
    ) -> List[SegmentedLayer]:
        """Segment a panel into separate character layers and an uncompleted background.

        Args:
            image_path: Path to the original full panel image.
            output_dir: Directory where assets should be written (e.g. build/assets).
            panel_id: MangaGitFlow panel ID (e.g. "p001_01").
            character_ids: List of character identifiers present in the panel.
            person_bboxes: Optional explicit bounding boxes [[x1, y1, x2, y2], ...] for characters.
            force: Recompute even if cache exists.
            threshold: Binarization threshold for Anime Seg output (default 60 / 255).

        Returns:
            List of SegmentedLayer objects describing background and character layers.
        """
        img_path = Path(image_path)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        if not img_path.exists():
            raise FileNotFoundError(f"Panel source image not found: {img_path}")

        source_sha256 = compute_file_sha256(img_path)
        char_ids = character_ids or ["character_01"]

        # Cache key based on source hash + model settings
        cache_key_data = {
            "source_sha256": source_sha256,
            "panel_id": panel_id,
            "characters": char_ids,
            "threshold": threshold,
            "pipeline": "roi_guided_anime_seg_v2",
            "anime_model": self.anime_seg_path.name,
            "yolo_model": self.yolo_path.name,
        }
        cache_key = hashlib.sha256(json.dumps(cache_key_data, sort_keys=True).encode()).hexdigest()
        cache_file = self.cache_dir / f"{cache_key}.json"

        # Check cache
        if not force and cache_file.exists():
            try:
                cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
                layers = [SegmentedLayer(**item) for item in cached_data["layers"]]
                # Validate files still exist
                if all((out_dir / Path(l.file).name).exists() for l in layers):
                    return layers
            except Exception:
                pass

        # Load image
        orig_pil = Image.open(img_path).convert("RGBA")
        orig_np = np.array(orig_pil)
        img_h, img_w = orig_np.shape[:2]
        rgb_np = orig_np[:, :, :3]

        vram_start = get_vram_usage_mb()
        t_start = time.perf_counter()

        try:
            # 1. Detect person bounding boxes if not explicitly provided
            bboxes = person_bboxes
            if not bboxes:
                yolo = self._load_yolo()
                res = yolo.predict(rgb_np, verbose=False)[0]
                detected_boxes = []
                for box in res.boxes:
                    if int(box.cls[0]) == 0 and float(box.conf[0]) > 0.35:  # person class
                        detected_boxes.append(box.xyxy[0].cpu().numpy().tolist())

                # Sort detected boxes left-to-right (by x1)
                detected_boxes.sort(key=lambda b: b[0])

                if detected_boxes:
                    bboxes = detected_boxes
                else:
                    # Fallback center box
                    bboxes = [[float(img_w * 0.1), float(img_h * 0.05), float(img_w * 0.9), float(img_h * 0.95)]]

            # 2. Extract each character via ROI-guided high-resolution Anime Seg
            char_masks: List[np.ndarray] = []
            kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

            for idx, cid in enumerate(char_ids):
                # Pick corresponding bbox or wrap
                bbox = bboxes[idx] if idx < len(bboxes) else bboxes[-1]
                bx1, by1, bx2, by2 = bbox
                bw = bx2 - bx1
                bh = by2 - by1

                # Generous margin around character ROI
                pad_w = bw * 0.20
                pad_h = bh * 0.10
                cx1 = max(0, int(bx1 - pad_w))
                cy1 = max(0, int(by1 - pad_h))
                cx2 = min(img_w, int(bx2 + pad_w))
                cy2 = min(img_h, int(by2 + pad_h))

                patch = rgb_np[cy1:cy2, cx1:cx2]
                raw_patch_mask = self._run_anime_seg_on_patch(patch)

                # Binarize with optimal manga threshold
                _, bin_patch = cv2.threshold(raw_patch_mask, threshold, 255, cv2.THRESH_BINARY)
                bin_patch = cv2.morphologyEx(bin_patch, cv2.MORPH_CLOSE, kernel_close)

                # Place into full canvas
                char_mask_full = np.zeros((img_h, img_w), dtype=np.uint8)
                char_mask_full[cy1:cy2, cx1:cx2] = bin_patch
                char_masks.append(char_mask_full)

            t_infer = time.perf_counter() - t_start
            vram_peak = get_vram_usage_mb()

            # 3. Detect Occlusion between characters
            occlusions = [False] * len(char_ids)
            overlap_counts = [0] * len(char_ids)
            group_ids = [None] * len(char_ids)

            if len(char_ids) > 1:
                for i in range(len(char_ids)):
                    for j in range(i + 1, len(char_ids)):
                        inter = np.bitwise_and(char_masks[i] > 127, char_masks[j] > 127)
                        overlap_px = int(np.count_nonzero(inter))
                        if overlap_px > 100:  # Threshold for occlusion overlap
                            occlusions[i] = True
                            occlusions[j] = True
                            overlap_counts[i] = max(overlap_counts[i], overlap_px)
                            overlap_counts[j] = max(overlap_counts[j], overlap_px)
                            gid = f"group_{panel_id}_overlap"
                            group_ids[i] = gid
                            group_ids[j] = gid

            # 4. Generate & Save Character RGBA Assets
            results: List[SegmentedLayer] = []
            combined_fg_mask = np.zeros((img_h, img_w), dtype=np.uint8)

            for idx, cid in enumerate(char_ids):
                c_mask = char_masks[idx]
                combined_fg_mask = np.bitwise_or(combined_fg_mask, c_mask)

                # Build RGBA
                c_rgba = np.dstack((rgb_np, c_mask))
                char_img = Image.fromarray(c_rgba, mode="RGBA")
                mask_img = Image.fromarray(c_mask, mode="L")

                char_filename = f"{panel_id}_{cid}.png"
                mask_filename = f"{panel_id}_{cid}_mask.png"
                meta_filename = f"{panel_id}_{cid}.json"

                char_path = out_dir / char_filename
                mask_path = out_dir / mask_filename
                meta_path = out_dir / meta_filename

                char_img.save(str(char_path), format="PNG")
                mask_img.save(str(mask_path), format="PNG")

                fg_ratio = float(np.count_nonzero(c_mask > 127)) / c_mask.size

                char_meta = {
                    "asset_id": f"{panel_id}_char_{cid}",
                    "panel_id": panel_id,
                    "character_id": cid,
                    "type": "character",
                    "file": f"/assets/{char_filename}",
                    "mask": f"/assets/{mask_filename}",
                    "source_image": f"/assets/{img_path.name}",
                    "source_sha256": source_sha256,
                    "status": "completed",
                    "model": "roi_guided_anime_seg_v2",
                    "model_config": {
                        "anime_model": self.anime_seg_path.name,
                        "yolo_model": self.yolo_path.name,
                        "threshold": threshold,
                        "resolution_mode": "patch_1024_letterbox",
                    },
                    "metrics": {
                        "inference_time_ms": round(t_infer * 1000, 2),
                        "vram_peak_mb": vram_peak,
                        "foreground_ratio": round(fg_ratio, 4),
                    },
                    "occlusion": {
                        "has_occlusion": occlusions[idx],
                        "overlap_pixels": overlap_counts[idx],
                        "group_id": group_ids[idx],
                    },
                    "created_at": time.time(),
                }
                meta_path.write_text(json.dumps(char_meta, ensure_ascii=False, indent=2), encoding="utf-8")

                results.append(SegmentedLayer(
                    layer_id=f"character_{cid}",
                    layer_type="character",
                    character_id=cid,
                    file=f"/assets/{char_filename}",
                    mask=f"/assets/{mask_filename}",
                    status="completed",
                    source_sha256=source_sha256,
                    metadata_file=f"/assets/{meta_filename}",
                    has_occlusion=occlusions[idx],
                    overlap_pixels=overlap_counts[idx],
                    group_id=group_ids[idx],
                    transform={"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": idx + 1}
                ))

            # 5. Generate & Save Uncompleted Background (Clean Plate)
            # Mask out foreground characters: background alpha = 255 - combined_fg_mask
            bg_alpha = 255 - combined_fg_mask
            bg_rgba = np.dstack((rgb_np, bg_alpha))
            bg_img = Image.fromarray(bg_rgba, mode="RGBA")

            bg_filename = f"{panel_id}_bg.png"
            bg_meta_filename = f"{panel_id}_bg.json"
            bg_path = out_dir / bg_filename
            bg_meta_path = out_dir / bg_meta_filename

            bg_img.save(str(bg_path), format="PNG")

            bg_meta = {
                "asset_id": f"{panel_id}_background",
                "panel_id": panel_id,
                "type": "background",
                "file": f"/assets/{bg_filename}",
                "source_image": f"/assets/{img_path.name}",
                "source_sha256": source_sha256,
                "status": "uncompleted_background",
                "model": "roi_guided_anime_seg_v2",
                "metrics": {
                    "hole_ratio": round(float(np.count_nonzero(combined_fg_mask > 127)) / combined_fg_mask.size, 4),
                },
                "created_at": time.time(),
            }
            bg_meta_path.write_text(json.dumps(bg_meta, ensure_ascii=False, indent=2), encoding="utf-8")

            results.insert(0, SegmentedLayer(
                layer_id="background",
                layer_type="background",
                character_id=None,
                file=f"/assets/{bg_filename}",
                mask=None,
                status="uncompleted_background",
                source_sha256=source_sha256,
                metadata_file=f"/assets/{bg_meta_filename}",
                has_occlusion=False,
                overlap_pixels=0,
                group_id=None,
                transform={"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}
            ))

            # Write cache
            cache_payload = {
                "key_data": cache_key_data,
                "layers": [asdict(l) for l in results]
            }
            cache_file.write_text(json.dumps(cache_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            return results

        except Exception as exc:
            # Fallback to original image as composite background
            fallback_bg = SegmentedLayer(
                layer_id="background",
                layer_type="background",
                character_id=None,
                file=f"/assets/{img_path.name}",
                mask=None,
                status="fallback",
                source_sha256=source_sha256,
                metadata_file="",
                has_occlusion=False,
                overlap_pixels=0,
                group_id=None,
                transform={"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}
            )
            print(f"[LayerSegmenter] Segmentation failed for {panel_id}, falling back: {exc}")
            return [fallback_bg]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Test LayerSegmenter on a panel image")
    parser.add_argument("image", help="Path to panel image")
    parser.add_argument("--output", default="build/assets", help="Output directory")
    parser.add_argument("--panel", default="p001_01", help="Panel ID")
    parser.add_argument("--character", default="mio", help="Character ID")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    segmenter = LayerSegmenter()
    layers = segmenter.segment_panel_image(
        image_path=args.image,
        output_dir=args.output,
        panel_id=args.panel,
        character_ids=[args.character],
        force=args.force
    )
    print("Segmented Layers:")
    for l in layers:
        print(f"  [{l.layer_type}] id={l.layer_id}, file={l.file}, status={l.status}, occlusion={l.has_occlusion}")
