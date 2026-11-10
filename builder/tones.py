"""Decorative screentone drawing presets using OpenCV and NumPy.

Presets:
- hatching: cross-hatching or multi-angle parallel lines
- stipple: random / sand-like dots with seed-based reproducibility
- dots: regular halftone dots on a rotated grid

Tones are generated at final output resolution so that dot pitch, line width,
and spacing remain constant independent of character scaling.
"""
from dataclasses import asdict, dataclass, field
import math
from typing import Any, Dict, List, Optional, Tuple, Union
import cv2
import numpy as np


@dataclass
class ToneConfig:
    preset: str = 'dots'  # 'hatching', 'stipple', 'dots'
    density: float = 0.5  # 0.0 to 1.0 (coverage or darkness)
    line_width: int = 1   # Line width for hatching / dot radius for stipple/dots
    spacing: int = 10     # Spacing between lines or dot pitch in pixels
    angle: float = 45.0   # Base angle in degrees
    angles: Optional[List[float]] = None  # Specific angles for multi-angle hatching
    seed: int = 42        # Seed for reproducible random generation
    invert: bool = False  # If True, invert tone pattern (black background, white pattern)
    blend_mode: str = 'multiply'  # 'multiply', 'replace', or 'overlay'

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ToneConfig':
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


def generate_hatching(
    width: int,
    height: int,
    spacing: int = 8,
    line_width: int = 1,
    angle: float = 45.0,
    angles: Optional[List[float]] = None,
    density: float = 0.5,
    seed: int = 42,
) -> np.ndarray:
    """Generate cross-hatching tone pattern (uint8, 0=black line, 255=white paper).

    Args:
        width: Output canvas width in pixels.
        height: Output canvas height in pixels.
        spacing: Distance between lines in pixels.
        line_width: Thickness of lines in pixels.
        angle: Base angle in degrees.
        angles: List of angles for cross-hatching (e.g. [45.0, 135.0]).
        density: Tone density modifier (0.0 to 1.0).
        seed: Random seed for optional phase offset.
    """
    canvas = np.full((height, width), 255, dtype=np.uint8)
    if density <= 0.0 or line_width <= 0:
        return canvas

    effective_spacing = max(2, int(spacing * (1.5 - density * 0.8)))
    effective_width = max(1, int(line_width))

    if angles is None:
        angles = [angle, (angle + 90.0) % 360.0]

    rng = np.random.RandomState(seed)
    diag = int(math.hypot(width, height)) + 10

    for idx, ang in enumerate(angles):
        rad = math.radians(ang)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)

        offset = rng.randint(0, effective_spacing) if seed else 0
        cx, cy = width / 2.0, height / 2.0

        for d in range(-diag + offset, diag + offset, effective_spacing):
            # Perpendicular vector: (-sin_a, cos_a)
            # Parallel vector along the line: (cos_a, sin_a)
            px = cx + d * (-sin_a)
            py = cy + d * (cos_a)

            p1_x = int(px - diag * cos_a)
            p1_y = int(py - diag * sin_a)
            p2_x = int(px + diag * cos_a)
            p2_y = int(py + diag * sin_a)

            cv2.line(canvas, (p1_x, p1_y), (p2_x, p2_y), color=0, thickness=effective_width, lineType=cv2.LINE_AA)

    return canvas


def generate_stipple(
    width: int,
    height: int,
    density: float = 0.3,
    dot_size: int = 2,
    spacing: int = 6,
    seed: int = 42,
) -> np.ndarray:
    """Generate sand-like stipple tone pattern (uint8, 0=black dots, 255=white paper).

    Reproducible given the same seed.
    """
    canvas = np.full((height, width), 255, dtype=np.uint8)
    if density <= 0.0:
        return canvas

    rng = np.random.RandomState(seed)
    effective_spacing = max(2, spacing)
    effective_radius = max(1, dot_size // 2)

    # Grid-based jitter sampling to avoid clumps and ensure even sand grain distribution
    grid_y = np.arange(0, height, effective_spacing)
    grid_x = np.arange(0, width, effective_spacing)

    for y in grid_y:
        for x in grid_x:
            if rng.uniform(0.0, 1.0) < density:
                jx = int(x + rng.randint(-effective_spacing // 2, effective_spacing // 2 + 1))
                jy = int(y + rng.randint(-effective_spacing // 2, effective_spacing // 2 + 1))
                if 0 <= jx < width and 0 <= jy < height:
                    if effective_radius <= 1:
                        canvas[jy, jx] = 0
                    else:
                        cv2.circle(canvas, (jx, jy), effective_radius, color=0, thickness=-1)

    return canvas


def generate_dots(
    width: int,
    height: int,
    spacing: int = 12,
    dot_radius: int = 2,
    angle: float = 45.0,
    density: float = 0.5,
    seed: int = 42,
) -> np.ndarray:
    """Generate regular halftone dots on a rotated grid (uint8, 0=black dots, 255=white paper)."""
    canvas = np.full((height, width), 255, dtype=np.uint8)
    if density <= 0.0:
        return canvas

    effective_spacing = max(3, spacing)
    # Calculate radius from density if dot_radius is default
    calc_radius = max(1, int(round((effective_spacing / 2.0) * math.sqrt(density / math.pi) * 1.5)))
    radius = dot_radius if dot_radius > 0 else calc_radius

    rad = math.radians(angle)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    rng = np.random.RandomState(seed)
    offset_x = rng.randint(0, effective_spacing) if seed else 0
    offset_y = rng.randint(0, effective_spacing) if seed else 0

    diag = int(math.hypot(width, height)) + effective_spacing * 2
    cx, cy = width / 2.0, height / 2.0

    for u in range(-diag + offset_x, diag + offset_x, effective_spacing):
        for v in range(-diag + offset_y, diag + offset_y, effective_spacing):
            # Rotate back from grid coordinates (u, v) to canvas coordinates
            x = int(cx + u * cos_a - v * sin_a)
            y = int(cy + u * sin_a + v * cos_a)

            if -radius <= x < width + radius and -radius <= y < height + radius:
                cv2.circle(canvas, (x, y), radius, color=0, thickness=-1, lineType=cv2.LINE_AA)

    return canvas


def render_tone_pattern(width: int, height: int, config: ToneConfig) -> np.ndarray:
    """Render a tone pattern based on ToneConfig."""
    preset = config.preset.lower()
    if preset == 'hatching':
        pattern = generate_hatching(
            width=width,
            height=height,
            spacing=config.spacing,
            line_width=config.line_width,
            angle=config.angle,
            angles=config.angles,
            density=config.density,
            seed=config.seed,
        )
    elif preset == 'stipple':
        pattern = generate_stipple(
            width=width,
            height=height,
            density=config.density,
            dot_size=config.line_width if config.line_width > 1 else 2,
            spacing=config.spacing,
            seed=config.seed,
        )
    elif preset == 'dots':
        pattern = generate_dots(
            width=width,
            height=height,
            spacing=config.spacing,
            dot_radius=config.line_width,
            angle=config.angle,
            density=config.density,
            seed=config.seed,
        )
    else:
        raise ValueError(f"Unknown tone preset '{config.preset}'. Available: hatching, stipple, dots")

    if config.invert:
        pattern = 255 - pattern
    return pattern


def apply_tone(
    image: np.ndarray,
    tone_pattern: np.ndarray,
    mask: np.ndarray,
    blend_mode: str = 'multiply',
) -> np.ndarray:
    """Apply screentone pattern only to masked region. Outside mask is strictly untouched.

    Args:
        image: Source grayscale (H, W) or BGR/RGBA image.
        tone_pattern: Grayscale tone pattern (H, W), 255=white, 0=black.
        mask: Grayscale mask (H, W), 0=outside (untouched), 255=full tone.
        blend_mode: 'multiply' or 'replace'.
    """
    if image.shape[:2] != tone_pattern.shape[:2] or image.shape[:2] != mask.shape[:2]:
        raise ValueError(f"Shape mismatch: image {image.shape[:2]}, tone {tone_pattern.shape[:2]}, mask {mask.shape[:2]}")

    result = image.copy()
    m_bool = mask > 127

    if not np.any(m_bool):
        return result  # Mask is completely empty, 100% untouched

    # Normalize tone pattern (0.0 to 1.0)
    tone_norm = tone_pattern.astype(np.float32) / 255.0

    if image.ndim == 2:  # Grayscale image
        orig_norm = image.astype(np.float32)
        if blend_mode == 'multiply':
            blended = (orig_norm * tone_norm).clip(0, 255).astype(np.uint8)
        elif blend_mode == 'replace':
            blended = tone_pattern
        else:
            blended = (orig_norm * tone_norm).clip(0, 255).astype(np.uint8)
        result[m_bool] = blended[m_bool]

    elif image.ndim == 3:
        orig_norm = image.astype(np.float32)
        channels = image.shape[2]
        if channels in (3, 4):  # BGR or BGRA / RGBA
            color_channels = 3
            if blend_mode == 'multiply':
                blended_channels = orig_norm[:, :, :color_channels] * tone_norm[:, :, np.newaxis]
                result[m_bool, :color_channels] = blended_channels.clip(0, 255).astype(np.uint8)[m_bool]
            elif blend_mode == 'replace':
                result[m_bool, 0] = tone_pattern[m_bool]
                result[m_bool, 1] = tone_pattern[m_bool]
                result[m_bool, 2] = tone_pattern[m_bool]

    return result
