"""SAM (Segment Anything Model) adapter layer with manual mask and mock fallback.

Priority:
1. Manual mask (ManualMaskAdapter) - Always preferred when provided, zero GPU dependency.
2. SAM model (UltralyticsSamAdapter / TorchSamAdapter / ComfySamAdapter) - Direct inference.
   If dependencies/weights are missing, raises SamModelNotAvailableError with an actionable message.
3. Mock adapter (MockSamAdapter) - For automated tests and pipeline mock mode.
"""
import abc
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import cv2
import numpy as np
from PIL import Image


class SamModelNotAvailableError(RuntimeError):
    """Raised when the requested SAM model or its runtime dependencies are missing."""
    pass


@dataclass
class MaskValidationResult:
    is_valid: bool
    is_empty: bool
    is_full: bool
    size_matched: bool
    foreground_ratio: float
    message: str


def validate_mask(
    mask: np.ndarray,
    expected_shape: Tuple[int, int],
    empty_threshold: float = 0.0005,  # 0.05%
    full_threshold: float = 0.995,    # 99.5%
) -> MaskValidationResult:
    """Validate binary mask against empty, full, or dimension mismatch.

    Args:
        mask: 2D uint8 mask array (H, W).
        expected_shape: (expected_height, expected_width).
    """
    h, w = mask.shape[:2]
    exp_h, exp_w = expected_shape[:2]

    size_matched = (h == exp_h and w == exp_w)
    if not size_matched:
        return MaskValidationResult(
            is_valid=False,
            is_empty=False,
            is_full=False,
            size_matched=False,
            foreground_ratio=0.0,
            message=f"Mask size mismatch: got ({w}x{h}), expected ({exp_w}x{exp_h})",
        )

    total_pixels = mask.size
    fg_pixels = int(np.count_nonzero(mask > 127))
    ratio = fg_pixels / float(total_pixels) if total_pixels > 0 else 0.0

    is_empty = (ratio < empty_threshold) or (int(mask.max()) < 16)
    is_full = (ratio > full_threshold) or (int(mask.min()) > 240)

    if is_empty:
        return MaskValidationResult(
            is_valid=False,
            is_empty=True,
            is_full=False,
            size_matched=True,
            foreground_ratio=ratio,
            message=f"Mask is empty (foreground ratio: {ratio:.4%}). Check prompt or threshold.",
        )
    if is_full:
        return MaskValidationResult(
            is_valid=False,
            is_empty=False,
            is_full=True,
            size_matched=True,
            foreground_ratio=ratio,
            message=f"Mask covers entire image (foreground ratio: {ratio:.4%}). Check prompt or threshold.",
        )

    return MaskValidationResult(
        is_valid=True,
        is_empty=False,
        is_full=False,
        size_matched=True,
        foreground_ratio=ratio,
        message="Valid mask",
    )


class BaseSamAdapter(abc.ABC):
    """Abstract interface for character segmentation adapters."""

    @property
    @abc.abstractmethod
    def identifier(self) -> str:
        """Model or adapter identifier string."""
        pass

    @abc.abstractmethod
    def segment(
        self,
        image_np: np.ndarray,
        prompts: Optional[Dict[str, Any]] = None,
    ) -> np.ndarray:
        """Generate a binary uint8 mask (H, W) where 255=character, 0=background."""
        pass


class ManualMaskAdapter(BaseSamAdapter):
    """Adapter for manually edited mask files. GPU-free, pure Pillow/NumPy."""

    def __init__(self, mask_source: Union[str, Path, np.ndarray, Image.Image]):
        self._source = mask_source
        self._identifier = "manual"

    @property
    def identifier(self) -> str:
        return self._identifier

    def segment(
        self,
        image_np: np.ndarray,
        prompts: Optional[Dict[str, Any]] = None,
    ) -> np.ndarray:
        h, w = image_np.shape[:2]

        if isinstance(self._source, (str, Path)):
            path = Path(self._source)
            if not path.exists():
                raise FileNotFoundError(f"Manual mask file not found: {path}")
            mask_img = Image.open(path)
            # If mask has alpha channel, use alpha channel or convert to grayscale
            if mask_img.mode in ('RGBA', 'LA'):
                mask_np = np.array(mask_img.getchannel('A'))
            else:
                mask_np = np.array(mask_img.convert('L'))
        elif isinstance(self._source, Image.Image):
            if self._source.mode in ('RGBA', 'LA'):
                mask_np = np.array(self._source.getchannel('A'))
            else:
                mask_np = np.array(self._source.convert('L'))
        elif isinstance(self._source, np.ndarray):
            mask_np = self._source
            if mask_np.ndim == 3:
                mask_np = cv2.cvtColor(mask_np, cv2.COLOR_BGR2GRAY)
        else:
            raise TypeError(f"Unsupported mask source type: {type(self._source)}")

        # Validate
        val = validate_mask(mask_np, (h, w))
        if not val.size_matched:
            raise ValueError(val.message)
        if not val.is_valid:
            raise ValueError(val.message)

        # Binarize to crisp 0 or 255
        binary = np.where(mask_np > 127, 255, 0).astype(np.uint8)
        return binary


class MockSamAdapter(BaseSamAdapter):
    """Mock segmentation adapter for testing and GPU-free pipelines."""

    def __init__(self, identifier: str = "mock_sam"):
        self._identifier = identifier

    @property
    def identifier(self) -> str:
        return self._identifier

    def segment(
        self,
        image_np: np.ndarray,
        prompts: Optional[Dict[str, Any]] = None,
    ) -> np.ndarray:
        h, w = image_np.shape[:2]
        mask = np.zeros((h, w), dtype=np.uint8)

        prompts = prompts or {}
        bbox = prompts.get('bbox')
        points = prompts.get('points')

        if bbox and len(bbox) == 4:
            x1, y1, x2, y2 = [int(v) for v in bbox]
            cv2.rectangle(mask, (x1, y1), (x2, y2), color=255, thickness=-1)
        elif points and len(points) > 0:
            for pt in points:
                px, py = int(pt[0]), int(pt[1])
                cv2.circle(mask, (px, py), radius=max(10, min(w, h) // 10), color=255, thickness=-1)
        else:
            # Generate deterministic character-like ellipse in center
            cx, cy = w // 2, int(h * 0.55)
            rx, ry = int(w * 0.28), int(h * 0.38)
            cv2.ellipse(mask, (cx, cy), (rx, ry), angle=0, startAngle=0, endAngle=360, color=255, thickness=-1)

        val = validate_mask(mask, (h, w))
        if not val.is_valid:
            raise ValueError(f"Mock generated invalid mask: {val.message}")

        return mask


class UltralyticsSamAdapter(BaseSamAdapter):
    """Adapter for ultralytics SAM models (e.g. sam2.pt, sam_b.pt)."""

    def __init__(self, model_path: Union[str, Path] = "sam2.pt", device: Optional[str] = None):
        self.model_path = str(model_path)
        self.device = device
        self._model = None
        self._identifier = f"ultralytics_sam({Path(model_path).name})"

    @property
    def identifier(self) -> str:
        return self._identifier

    def _load_model(self):
        if self._model is not None:
            return self._model
        try:
            from ultralytics import SAM
        except ImportError as exc:
            raise SamModelNotAvailableError(
                f"ultralytics package is not installed: {exc}"
            ) from exc
        except Exception as exc:
            raise SamModelNotAvailableError(
                f"Failed to import ultralytics SAM due to environment conflict: {exc}"
            ) from exc

        path = Path(self.model_path)
        if not path.exists():
            raise SamModelNotAvailableError(
                f"SAM model weights not found at '{path.resolve()}'. "
                "Download SAM weights (e.g. sam2_b.pt or sam_b.pt) or provide a valid --sam-model path."
            )

        try:
            self._model = SAM(str(path))
            return self._model
        except Exception as exc:
            raise SamModelNotAvailableError(
                f"Failed to initialize SAM model from '{path}': {exc}"
            ) from exc

    def segment(
        self,
        image_np: np.ndarray,
        prompts: Optional[Dict[str, Any]] = None,
    ) -> np.ndarray:
        model = self._load_model()
        h, w = image_np.shape[:2]
        prompts = prompts or {}

        # Convert image to RGB if needed
        if image_np.ndim == 2:
            img_rgb = cv2.cvtColor(image_np, cv2.COLOR_GRAY2RGB)
        elif image_np.shape[2] == 4:
            img_rgb = cv2.cvtColor(image_np, cv2.COLOR_RGBA2RGB)
        elif image_np.shape[2] == 3:
            img_rgb = cv2.cvtColor(image_np, cv2.COLOR_BGR2RGB)
        else:
            img_rgb = image_np

        kwargs: Dict[str, Any] = {}
        if self.device:
            kwargs['device'] = self.device
        if 'bbox' in prompts:
            kwargs['bboxes'] = [prompts['bbox']]
        if 'points' in prompts:
            kwargs['points'] = prompts['points']

        try:
            results = model.predict(img_rgb, **kwargs)
            if not results or results[0].masks is None:
                raise RuntimeError("SAM returned no mask.")
            # Take the primary or combined mask
            masks_data = results[0].masks.data.cpu().numpy()
            if masks_data.ndim == 3 and masks_data.shape[0] > 1:
                combined = np.any(masks_data > 0.5, axis=0)
            else:
                combined = masks_data[0] > 0.5

            mask = cv2.resize(
                (combined.astype(np.uint8) * 255),
                (w, h),
                interpolation=cv2.INTER_NEAREST,
            )
        except Exception as exc:
            raise RuntimeError(f"SAM inference failed: {exc}") from exc

        val = validate_mask(mask, (h, w))
        if not val.is_valid:
            raise ValueError(val.message)

        return mask


class SubprocessSamAdapter(BaseSamAdapter):
    """Adapter executing SAM in an isolated virtual environment via subprocess.

    Protects the main Python environment from PyTorch / torchvision ABI conflicts.
    """

    def __init__(
        self,
        venv_python: Union[str, Path] = ".venv-sam/Scripts/python.exe",
        model_name: str = "sam2.1_t.pt",
    ):
        self.venv_python = Path(venv_python).resolve()
        self.model_name = model_name
        self._identifier = f"subprocess_sam({Path(model_name).name})"

        if not self.venv_python.exists():
            raise SamModelNotAvailableError(
                f"Isolated SAM environment python not found at '{self.venv_python}'. "
                "Set up .venv-sam with compatible torch/torchvision/ultralytics."
            )

    @property
    def identifier(self) -> str:
        return self._identifier

    def segment(
        self,
        image_np: np.ndarray,
        prompts: Optional[Dict[str, Any]] = None,
    ) -> np.ndarray:
        import subprocess
        import tempfile
        import json
        import os

        h, w = image_np.shape[:2]
        prompts = prompts or {}

        # Default prompt: bounding box covering central character if nothing passed
        if 'bbox' not in prompts and 'points' not in prompts:
            prompts['bbox'] = [int(w * 0.15), int(h * 0.15), int(w * 0.85), int(h * 0.95)]

        with tempfile.TemporaryDirectory(prefix="sam-ipc-") as temp_dir:
            temp_path = Path(temp_dir)
            in_img_path = temp_path / "input.png"
            out_mask_path = temp_path / "mask.png"
            prompt_json_path = temp_path / "prompts.json"

            # Save input image
            Image.fromarray(image_np).save(in_img_path)
            prompt_json_path.write_text(json.dumps(prompts), encoding='utf-8')

            # Script to run inside isolated venv
            worker_script = f"""
import sys, json, cv2, numpy as np
from ultralytics import SAM

img_path = r"{in_img_path}"
out_mask = r"{out_mask_path}"
prompts = json.loads(r'''{json.dumps(prompts)}''')

model = SAM(r"{self.model_name}")
img = cv2.imread(img_path)
h, w = img.shape[:2]

kwargs = {{'verbose': False}}
if 'bbox' in prompts:
    kwargs['bboxes'] = [prompts['bbox']]
if 'points' in prompts:
    kwargs['points'] = prompts['points']
    if 'labels' in prompts:
        kwargs['labels'] = prompts['labels']

res = model.predict(img, **kwargs)
if not res or res[0].masks is None or len(res[0].masks.data) == 0:
    raise RuntimeError("SAM returned no masks.")

masks_data = res[0].masks.data.cpu().numpy()
if masks_data.shape[0] == 0:
    raise RuntimeError("SAM detected no objects for given prompts.")
elif masks_data.shape[0] > 1:
    combined = np.any(masks_data > 0.5, axis=0)
else:
    combined = masks_data[0] > 0.5

mask = cv2.resize(
    (combined.astype(np.uint8) * 255),
    (w, h),
    interpolation=cv2.INTER_NEAREST,
)
cv2.imwrite(out_mask, mask)
"""
            run_res = subprocess.run(
                [str(self.venv_python), "-c", worker_script],
                capture_output=True,
                text=True,
                encoding='utf-8',
            )

            if run_res.returncode != 0 or not out_mask_path.exists():
                err = run_res.stderr.strip() or run_res.stdout.strip() or "Unknown error"
                raise RuntimeError(f"SAM worker failed in isolated venv: {err}")

            mask = cv2.imread(str(out_mask_path), cv2.IMREAD_GRAYSCALE)
            if mask is None:
                raise RuntimeError("Failed to read SAM mask from worker.")

            val = validate_mask(mask, (h, w))
            if not val.is_valid:
                raise ValueError(val.message)

            return mask

