"""Local SAM / ROI-guided Anime Segmentation adapter for headless worker (Phase 4).

Design guarantees:
- Strict serial execution (concurrency = 1) via process-wide lock + optional thread limits
  so a living-room PC stays quiet during background cutout runs.
- Produces filled RGBA PNG per character, a separate binary mask PNG, optional uncompleted
  background plate, and provenance metadata (matching AGENTS.md contracts).
- Real mode (LocalSamSegmenter) validates dependencies, weights, alpha channels, and
  forbids silent fallback to mock or unsegmented composite images.
- Mock mode (MockSamSegmenter) requires zero GPU, zero model weights, and zero network.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import zlib

from worker.sheets_client import ERR_SAM_SEGMENTATION_ERROR


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAM_VENV_PYTHON = ROOT / ".venv-bench-sam2" / "Scripts" / "python.exe"
DEFAULT_ANIME_SEG_PATH = ROOT / "benchmarks" / "models" / "isnetis.onnx"
DEFAULT_YOLO_PATH = ROOT / "yolo11n.pt"

# Global lock enforcing strict serial (concurrency=1) local SAM inference across threads.
_SERIAL_SAM_LOCK = threading.Lock()


class SegmentationError(RuntimeError):
    """Non-retryable local SAM / cutout failure (never silently falls back to mock)."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.error_code = ERR_SAM_SEGMENTATION_ERROR
        self.retryable = retryable


@dataclass
class CharacterCutout:
    character_id: str
    layer_id: str
    rgba_png_bytes: bytes
    mask_png_bytes: bytes
    foreground_ratio: float
    has_occlusion: bool = False
    overlap_pixels: int = 0
    group_id: Optional[str] = None
    transform: Dict[str, Any] = field(
        default_factory=lambda: {"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": 1}
    )
    frame_aligned: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SegmentationResult:
    panel_id: str
    source_sha256: str
    model: str
    character_layers: List[CharacterCutout]
    background_png_bytes: Optional[bytes] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    provenance: Dict[str, Any] = field(default_factory=dict)


def inspect_png_header(png_bytes: bytes, *, require_alpha: bool = True) -> Tuple[int, int, int]:
    """Validate PNG signature, dimensions, and optional alpha channel (color type 4 or 6)."""
    if not isinstance(png_bytes, (bytes, bytearray)) or len(png_bytes) < 33:
        raise SegmentationError("PNG バイト列が不正または短すぎます")
    if bytes(png_bytes[:8]) != b"\x89PNG\r\n\x1a\n":
        raise SegmentationError("出力が有効な PNG 形式ではありません")
    width = struct.unpack(">I", png_bytes[16:20])[0]
    height = struct.unpack(">I", png_bytes[20:24])[0]
    color_type = int(png_bytes[25])
    if width <= 0 or height <= 0 or width > 12000 or height > 12000:
        raise SegmentationError(f"PNG サイズが範囲外です: {width}x{height}")
    if require_alpha and color_type not in (4, 6):
        raise SegmentationError(
            f"切り抜きキャラクター PNG にアルファチャンネルがありません (color_type={color_type})"
        )
    return width, height, color_type


def _encode_png_stdlib(width: int, height: int, raw_rows: bytes, color_type: int) -> bytes:
    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(raw_rows)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_rect_cutout_stdlib(
    width: int,
    height: int,
    box: Tuple[int, int, int, int],
    fill_rgb: Tuple[int, int, int] = (45, 45, 50),
) -> Tuple[bytes, bytes, float]:
    x1, y1, x2, y2 = box
    rgba_rows = bytearray()
    mask_rows = bytearray()
    fg = 0
    r, g, b = fill_rgb
    for y in range(height):
        rgba_rows.append(0)
        mask_rows.append(0)
        in_y = y1 <= y < y2
        for x in range(width):
            if in_y and x1 <= x < x2:
                rgba_rows.extend((r, g, b, 255))
                mask_rows.append(255)
                fg += 1
            else:
                rgba_rows.extend((0, 0, 0, 0))
                mask_rows.append(0)
    rgba_png = _encode_png_stdlib(width, height, bytes(rgba_rows), color_type=6)
    mask_png = _encode_png_stdlib(width, height, bytes(mask_rows), color_type=0)
    ratio = fg / float(max(1, width * height))
    return rgba_png, mask_png, ratio


class BasePanelSegmenter(abc.ABC):
    """Abstract interface for panel character cutout segmentation."""

    @abc.abstractmethod
    def segment_panel(
        self,
        image_bytes: bytes,
        *,
        panel_id: str,
        character_ids: Sequence[str],
    ) -> SegmentationResult:
        pass


class MockSamSegmenter(BasePanelSegmenter):
    """Deterministic, GPU-free, network-free mock segmenter for automated tests & mock mode."""

    def __init__(self, *, model_name: str = "mock_sam_v1"):
        self.model_name = model_name
        self.calls: List[Dict[str, Any]] = []
        self.max_observed_concurrency = 0
        self._active = 0
        self._active_lock = threading.Lock()

    def segment_panel(
        self,
        image_bytes: bytes,
        *,
        panel_id: str,
        character_ids: Sequence[str],
    ) -> SegmentationResult:
        with _SERIAL_SAM_LOCK:
            with self._active_lock:
                self._active += 1
                self.max_observed_concurrency = max(self.max_observed_concurrency, self._active)
            try:
                return self._segment_locked(image_bytes, panel_id=panel_id, character_ids=character_ids)
            finally:
                with self._active_lock:
                    self._active -= 1

    def _segment_locked(
        self,
        image_bytes: bytes,
        *,
        panel_id: str,
        character_ids: Sequence[str],
    ) -> SegmentationResult:
        t0 = time.perf_counter()
        source_sha = hashlib.sha256(image_bytes).hexdigest()
        cids = [str(c).strip() for c in character_ids if str(c).strip()] or ["character_01"]
        self.calls.append({"panel_id": panel_id, "character_ids": list(cids), "source_sha256": source_sha})

        width, height = 32, 32
        pil_rgb = None
        try:
            from PIL import Image

            with Image.open(io.BytesIO(image_bytes)) as im:
                pil_rgb = im.convert("RGB")
                width, height = pil_rgb.size
        except Exception:
            try:
                width, height, _ = inspect_png_header(image_bytes, require_alpha=False)
            except Exception:
                width, height = 32, 32

        n = len(cids)
        layers: List[CharacterCutout] = []
        for idx, cid in enumerate(cids):
            seg_w = max(4, width // n)
            x1 = min(width - 2, max(1, idx * seg_w + max(1, seg_w // 8)))
            x2 = min(width - 1, max(x1 + 2, (idx + 1) * seg_w - max(1, seg_w // 8)))
            y1 = max(1, int(height * 0.12))
            y2 = min(height - 1, max(y1 + 2, int(height * 0.92)))

            if pil_rgb is not None:
                from PIL import Image, ImageDraw

                mask_img = Image.new("L", (width, height), 0)
                draw = ImageDraw.Draw(mask_img)
                draw.ellipse([x1, y1, x2, y2], fill=255)
                rgba_img = pil_rgb.copy()
                rgba_img.putalpha(mask_img)

                rgba_buf = io.BytesIO()
                rgba_img.save(rgba_buf, format="PNG")
                rgba_png = rgba_buf.getvalue()

                mask_buf = io.BytesIO()
                mask_img.save(mask_buf, format="PNG")
                mask_png = mask_buf.getvalue()

                mask_data = mask_img.get_flattened_data() if hasattr(mask_img, "get_flattened_data") else mask_img.getdata()
                fg_ratio = sum(1 for px in mask_data if px > 127) / float(max(1, width * height))
            else:
                rgba_png, mask_png, fg_ratio = _make_rect_cutout_stdlib(
                    width,
                    height,
                    (x1, y1, x2, y2),
                    fill_rgb=(40 + (idx * 25) % 120, 40, 45),
                )

            inspect_png_header(rgba_png, require_alpha=True)
            layers.append(
                CharacterCutout(
                    character_id=cid,
                    layer_id=f"character_{cid}",
                    rgba_png_bytes=rgba_png,
                    mask_png_bytes=mask_png,
                    foreground_ratio=round(fg_ratio, 4),
                    has_occlusion=False,
                    overlap_pixels=0,
                    group_id=None,
                    transform={"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": idx + 1},
                    frame_aligned=True,
                    metadata={
                        "adapter": self.model_name,
                        "panel_id": panel_id,
                        "character_id": cid,
                        "source_sha256": source_sha,
                    },
                )
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return SegmentationResult(
            panel_id=panel_id,
            source_sha256=source_sha,
            model=self.model_name,
            character_layers=layers,
            background_png_bytes=None,
            metrics={"inference_time_ms": elapsed_ms, "serial_enforced": True},
            provenance={"adapter": self.model_name, "source_sha256": source_sha, "characters": cids},
        )


def resolve_local_sam_python(explicit_python: Optional[Path] = None) -> Path:
    """Resolve SAM venv Python path WITHOUT dereferencing symlinks (preserves pyvenv.cfg)."""
    if explicit_python is not None:
        return Path(os.path.abspath(str(explicit_python)))
    env_py = os.environ.get("MGF_SAM_PYTHON", "").strip()
    if env_py:
        return Path(os.path.abspath(env_py))
    if DEFAULT_SAM_VENV_PYTHON.exists():
        return Path(os.path.abspath(str(DEFAULT_SAM_VENV_PYTHON)))
    return Path(os.path.abspath(sys.executable))


_SUBPROCESS_SAM_RUNNER = r"""
import json, os, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
in_img = Path(sys.argv[2]).resolve()
out_dir = Path(sys.argv[3]).resolve()
panel_id = sys.argv[4]
char_ids = json.loads(sys.argv[5])
anime_path = Path(sys.argv[6]).resolve()
yolo_path = Path(sys.argv[7]).resolve()
device = sys.argv[8]
threshold = int(sys.argv[9])

sys.path.insert(0, str(root))
if device == "cpu":
    try:
        import torch
        torch.cuda.is_available = lambda: False
        torch.set_num_threads(int(os.environ.get("OMP_NUM_THREADS", "4")))
    except Exception:
        pass
from builder.layer_segmenter import LayerSegmenter

segmenter = LayerSegmenter(
    anime_seg_path=anime_path,
    yolo_path=yolo_path,
    cache_dir=out_dir / "_cache",
    device=device,
)
layers = segmenter.segment_panel_image(
    image_path=in_img,
    output_dir=out_dir,
    panel_id=panel_id,
    character_ids=char_ids,
    force=True,
    threshold=threshold,
)
payload = {
    "layers": [
        {
            "layer_id": l.layer_id,
            "layer_type": l.layer_type,
            "character_id": l.character_id,
            "file": l.file,
            "mask": l.mask,
            "status": l.status,
            "source_sha256": l.source_sha256,
            "metadata_file": l.metadata_file,
            "has_occlusion": l.has_occlusion,
            "overlap_pixels": l.overlap_pixels,
            "group_id": l.group_id,
            "transform": l.transform,
        }
        for l in layers
    ]
}
print(json.dumps(payload, ensure_ascii=False))
"""


class LocalSamSegmenter(BasePanelSegmenter):
    """Production local SAM/AnimeSeg runner with strict concurrency=1 quiet execution.

    Runs builder.layer_segmenter.LayerSegmenter in an isolated Python subprocess
    (defaulting to .venv-bench-sam2 when present) and enforces strict validation:
    missing weights, subprocess failure, fallback status, or missing alpha channel
    all raise SegmentationError (never silently falling back to mock).
    """

    def __init__(
        self,
        *,
        python_executable: Optional[Path] = None,
        anime_seg_path: Path = DEFAULT_ANIME_SEG_PATH,
        yolo_path: Path = DEFAULT_YOLO_PATH,
        device: str = "cpu",
        threshold: int = 60,
        quiet_threads: int = 4,
        timeout_seconds: float = 180.0,
    ):
        self.python_executable = resolve_local_sam_python(python_executable)
        self.anime_seg_path = Path(anime_seg_path).resolve()
        self.yolo_path = Path(yolo_path).resolve()
        self.device = device
        self.threshold = int(threshold)
        self.quiet_threads = max(1, int(quiet_threads))
        self.timeout_seconds = float(timeout_seconds)

    def validate_environment(self) -> None:
        if not self.python_executable.exists():
            raise SegmentationError(
                f"ローカル SAM 用 Python 実行ファイルが見つかりません: {self.python_executable}"
            )
        if not self.anime_seg_path.exists():
            raise SegmentationError(
                f"Anime Segmentation モデルが見つかりません: {self.anime_seg_path}"
            )
        if not self.yolo_path.exists():
            raise SegmentationError(
                f"YOLO モデルが見つかりません: {self.yolo_path}"
            )

    def segment_panel(
        self,
        image_bytes: bytes,
        *,
        panel_id: str,
        character_ids: Sequence[str],
    ) -> SegmentationResult:
        self.validate_environment()
        with _SERIAL_SAM_LOCK:
            return self._segment_locked(image_bytes, panel_id=panel_id, character_ids=character_ids)

    def _segment_locked(
        self,
        image_bytes: bytes,
        *,
        panel_id: str,
        character_ids: Sequence[str],
    ) -> SegmentationResult:
        t0 = time.perf_counter()
        source_sha = hashlib.sha256(image_bytes).hexdigest()
        cids = [str(c).strip() for c in character_ids if str(c).strip()] or ["character_01"]

        env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "OMP_NUM_THREADS": str(self.quiet_threads),
            "MKL_NUM_THREADS": str(self.quiet_threads),
            "OPENBLAS_NUM_THREADS": str(self.quiet_threads),
        }

        with tempfile.TemporaryDirectory(prefix=f"mgf-sam-{panel_id}-") as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / f"{panel_id}_source.png"
            out_dir = tmp_dir / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            in_path.write_bytes(image_bytes)

            try:
                proc = subprocess.run(
                    [
                        str(self.python_executable),
                        "-c",
                        _SUBPROCESS_SAM_RUNNER,
                        str(ROOT),
                        str(in_path),
                        str(out_dir),
                        panel_id,
                        json.dumps(cids, ensure_ascii=False),
                        str(self.anime_seg_path),
                        str(self.yolo_path),
                        self.device,
                        str(self.threshold),
                    ],
                    cwd=str(ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise SegmentationError(
                    f"ローカル SAM 切り抜きがタイムアウトしました ({panel_id}, {self.timeout_seconds}s)"
                ) from exc
            except OSError as exc:
                raise SegmentationError(
                    f"ローカル SAM サブプロセス起動に失敗しました ({self.python_executable}): {exc}"
                ) from exc

            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[-1000:]
                raise SegmentationError(
                    f"ローカル SAM 切り抜きが失敗しました ({panel_id}, exit={proc.returncode}): {detail}"
                )

            parsed = None
            for line in reversed((proc.stdout or "").splitlines()):
                line = line.strip()
                if not line:
                    continue
                try:
                    candidate = json.loads(line)
                    if isinstance(candidate, dict) and isinstance(candidate.get("layers"), list):
                        parsed = candidate
                        break
                except json.JSONDecodeError:
                    continue

            if parsed is None:
                raise SegmentationError(
                    f"ローカル SAM 出力 JSON を解析できませんでした ({panel_id}): {(proc.stdout or '')[-400:]}"
                )

            raw_layers = parsed["layers"]
            if any(item.get("status") == "fallback" for item in raw_layers):
                diag_lines = [
                    ln.strip()
                    for ln in (proc.stdout or "").splitlines()
                    if ln.strip() and not ln.strip().startswith("{")
                ]
                diag = " | ".join(diag_lines)[:400] or (proc.stderr or "")[:400]
                raise SegmentationError(
                    f"ローカル SAM ({panel_id}) が fallback を返しました。モデルまたは依存パッケージを確認してください ({diag})"
                )

            char_cutouts: List[CharacterCutout] = []
            bg_bytes: Optional[bytes] = None
            for item in raw_layers:
                ltype = item.get("layer_type")
                file_name = Path(str(item.get("file") or "")).name
                file_path = out_dir / file_name
                if not file_name or not file_path.exists():
                    raise SegmentationError(f"ローカル SAM 成果物ファイルが見つかりません: {item.get('file')}")
                file_bytes = file_path.read_bytes()

                if ltype == "background":
                    bg_bytes = file_bytes
                    continue
                if ltype != "character":
                    continue

                inspect_png_header(file_bytes, require_alpha=True)
                mask_name = Path(str(item.get("mask") or "")).name
                mask_path = out_dir / mask_name
                if not mask_name or not mask_path.exists():
                    raise SegmentationError(f"ローカル SAM マスク PNG が見つかりません: {item.get('mask')}")
                mask_bytes = mask_path.read_bytes()
                inspect_png_header(mask_bytes, require_alpha=False)

                meta_obj: Dict[str, Any] = {}
                meta_name = Path(str(item.get("metadata_file") or "")).name
                if meta_name and (out_dir / meta_name).exists():
                    try:
                        meta_obj = json.loads((out_dir / meta_name).read_text(encoding="utf-8"))
                    except Exception:
                        meta_obj = {}

                fg_ratio = float((meta_obj.get("metrics") or {}).get("foreground_ratio") or 0.0)
                char_cutouts.append(
                    CharacterCutout(
                        character_id=str(item.get("character_id") or "character_01"),
                        layer_id=str(item.get("layer_id") or f"character_{len(char_cutouts) + 1}"),
                        rgba_png_bytes=file_bytes,
                        mask_png_bytes=mask_bytes,
                        foreground_ratio=fg_ratio,
                        has_occlusion=bool(item.get("has_occlusion", False)),
                        overlap_pixels=int(item.get("overlap_pixels") or 0),
                        group_id=item.get("group_id"),
                        transform=item.get("transform") or {"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": 1},
                        frame_aligned=True,
                        metadata=meta_obj,
                    )
                )

            if not char_cutouts:
                raise SegmentationError(f"ローカル SAM ({panel_id}) からキャラクターレイヤーが出力されませんでした")

            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            return SegmentationResult(
                panel_id=panel_id,
                source_sha256=source_sha,
                model="roi_guided_anime_seg_v2",
                character_layers=char_cutouts,
                background_png_bytes=bg_bytes,
                metrics={
                    "inference_time_ms": elapsed_ms,
                    "device": self.device,
                    "quiet_threads": self.quiet_threads,
                    "serial_enforced": True,
                },
                provenance={
                    "adapter": "local_sam_subprocess",
                    "python": str(self.python_executable),
                    "anime_model": self.anime_seg_path.name,
                    "yolo_model": self.yolo_path.name,
                    "source_sha256": source_sha,
                    "characters": cids,
                },
            )
