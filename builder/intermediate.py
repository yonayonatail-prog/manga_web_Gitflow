"""MangaGitFlow Intermediate Image Processing Pipeline.

Converts composite images (e.g. Gemini-generated panels) into editable,
scalable, print-ready manga intermediate assets.

Core philosophy:
- Shading remains flat gray in the character asset.
- Decorative screentones (hatching, stipple, dots) are rendered at final output resolution.
- Source pixels in non-transparent character areas are untouched.
- Clean background inpainting is preview-only unless clean background is explicitly provided.
"""
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Dict, List, Optional, Tuple, Union
import cv2
import numpy as np
from PIL import Image

from builder.sam_adapter import (
    BaseSamAdapter,
    ManualMaskAdapter,
    MockSamAdapter,
    SamModelNotAvailableError,
    SubprocessSamAdapter,
    UltralyticsSamAdapter,
    validate_mask,
)
from builder.tones import ToneConfig, apply_tone, render_tone_pattern


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Union[str, Path]) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inspect_color_bleed(img_rgb: np.ndarray, diff_threshold: int = 15, low_threshold: int = 5) -> Dict[str, Any]:
    """Inspect residual RGB color bleed in a nominally monochrome image.

    Evaluates peak color difference, subtle low-threshold pixel ratio,
    and global channel bias to prevent overlooking pale tint/sepia cast.
    """
    arr = img_rgb.astype(np.int32)
    diff_rg = arr[:, :, 0] - arr[:, :, 1]
    diff_gb = arr[:, :, 1] - arr[:, :, 2]
    diff_br = arr[:, :, 2] - arr[:, :, 0]

    max_diff = np.maximum(np.abs(diff_rg), np.maximum(np.abs(diff_gb), np.abs(diff_br)))

    max_val = int(max_diff.max())
    mean_val = float(max_diff.mean())
    total_pixels = int(max_diff.size)

    colored_pixels_high = int(np.count_nonzero(max_diff >= diff_threshold))
    colored_pixels_low = int(np.count_nonzero(max_diff >= low_threshold))

    ratio_high = float(colored_pixels_high / total_pixels) if total_pixels > 0 else 0.0
    ratio_low = float(colored_pixels_low / total_pixels) if total_pixels > 0 else 0.0

    mean_bias_rg = float(diff_rg.mean())
    mean_bias_gb = float(diff_gb.mean())
    mean_bias_br = float(diff_br.mean())
    max_mean_bias = max(abs(mean_bias_rg), max(abs(mean_bias_gb), abs(mean_bias_br)))

    # Warning conditions:
    # 1. Strong local color residue (max > 25 or ratio_high > 1%)
    # 2. Widespread subtle color tint (ratio_low > 5% or global mean bias > 1.5)
    has_warning = (max_val > 25) or (ratio_high > 0.01) or (ratio_low > 0.05) or (max_mean_bias > 1.5)

    return {
        'max_channel_diff': max_val,
        'mean_channel_diff': round(mean_val, 4),
        'colored_pixel_count': colored_pixels_high,
        'colored_pixel_ratio': round(ratio_high, 6),
        'subtle_tint_pixel_ratio': round(ratio_low, 6),
        'global_channel_bias': {
            'mean_r_minus_g': round(mean_bias_rg, 4),
            'mean_g_minus_b': round(mean_bias_gb, 4),
            'mean_b_minus_r': round(mean_bias_br, 4),
        },
        'has_color_bleed_warning': has_warning,
    }


def rgb_to_8bit_grayscale(img_rgb: np.ndarray) -> np.ndarray:
    """Convert RGB to strict 8-bit grayscale without auto-contrast, sharpening, or noise reduction."""
    # OpenCV standard Rec. 601 luminance: 0.299 R + 0.587 G + 0.114 B
    return cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)


@dataclass
class PipelineInputs:
    source_path: Path
    panel_id: str
    clean_background_path: Optional[Path] = None
    manual_mask_path: Optional[Path] = None
    tone_config: Optional[ToneConfig] = None
    tone_mask_path: Optional[Path] = None  # Specific mask for tone application (defaults to character)
    prompts: Optional[Dict[str, Any]] = None
    adapter: Optional[BaseSamAdapter] = None
    sam_mode: str = 'auto'  # 'manual', 'mock', 'real', 'auto'
    sam_model_path: Optional[Path] = None
    force: bool = False
    locked: bool = False


@dataclass
class PipelineResult:
    panel_id: str
    output_dir: Path
    status: str  # 'built', 'cached', 'skipped_locked', 'failed'
    cache_key: str
    duration_ms: float
    files: Dict[str, str]
    metadata: Dict[str, Any]
    qa: Dict[str, Any]
    error: Optional[str] = None


class IntermediatePipeline:
    """Executes the intermediate conversion pipeline for a single panel."""

    def __init__(self, output_root: Union[str, Path] = "build/intermediate"):
        self.output_root = Path(output_root)

    def process(self, inputs: PipelineInputs) -> PipelineResult:
        start_time = time.perf_counter()
        panel_dir = self.output_root / inputs.panel_id
        panel_dir.mkdir(parents=True, exist_ok=True)

        source_path = inputs.source_path
        if not source_path.exists():
            raise FileNotFoundError(f"Source image not found: {source_path}")

        source_bytes = source_path.read_bytes()
        source_hash = compute_sha256(source_bytes)

        # Background clean hash
        clean_bg_bytes = inputs.clean_background_path.read_bytes() if (inputs.clean_background_path and inputs.clean_background_path.exists()) else None
        clean_bg_hash = compute_sha256(clean_bg_bytes) if clean_bg_bytes else None

        # Manual mask hash
        manual_mask_bytes = inputs.manual_mask_path.read_bytes() if (inputs.manual_mask_path and inputs.manual_mask_path.exists()) else None
        manual_mask_hash = compute_sha256(manual_mask_bytes) if manual_mask_bytes else None

        # Tone config dict
        tone_dict = inputs.tone_config.to_dict() if inputs.tone_config else None

        # Lock check: if asset is locked in MangaGitFlow, protect it from overwrite
        if inputs.locked and not inputs.force:
            meta_path = panel_dir / 'metadata.json'
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding='utf-8'))
                    qa_path = panel_dir / 'qa.json'
                    qa = json.loads(qa_path.read_text(encoding='utf-8')) if qa_path.exists() else {}
                    return PipelineResult(
                        panel_id=inputs.panel_id,
                        output_dir=panel_dir,
                        status='skipped_locked',
                        cache_key=meta.get('cache_key', ''),
                        duration_ms=0.0,
                        files=meta.get('files', {}),
                        metadata=meta,
                        qa=qa,
                    )
                except Exception:
                    pass

        # Compute cache key
        cache_data = {
            'source_hash': source_hash,
            'clean_bg_hash': clean_bg_hash,
            'manual_mask_hash': manual_mask_hash,
            'tone_config': tone_dict,
            'prompts': inputs.prompts,
            'sam_mode': inputs.sam_mode,
        }
        cache_key = hashlib.sha256(json.dumps(cache_data, sort_keys=True).encode()).hexdigest()

        # Check existing cached outputs
        metadata_file = panel_dir / 'metadata.json'
        qa_file = panel_dir / 'qa.json'
        required_files = [
            panel_dir / 'source.png',
            panel_dir / 'grayscale.png',
            panel_dir / 'character.png',
            panel_dir / 'character_mask.png',
            panel_dir / 'background_hole.png',
            panel_dir / 'preview.png',
            panel_dir / 'effects.json',
        ]
        if not inputs.force and metadata_file.exists() and qa_file.exists():
            try:
                old_meta = json.loads(metadata_file.read_text(encoding='utf-8'))
                if old_meta.get('cache_key') == cache_key and all(f.exists() for f in required_files):
                    old_qa = json.loads(qa_file.read_text(encoding='utf-8'))
                    duration_ms = (time.perf_counter() - start_time) * 1000.0
                    return PipelineResult(
                        panel_id=inputs.panel_id,
                        output_dir=panel_dir,
                        status='cached',
                        cache_key=cache_key,
                        duration_ms=duration_ms,
                        files=old_meta.get('files', {}),
                        metadata=old_meta,
                        qa=old_qa,
                    )
            except Exception:
                pass

        warnings: List[str] = []
        errors: List[str] = []
        qa_data: Dict[str, Any] = {
            'panel_id': inputs.panel_id,
            'timestamp': time.time(),
            'checks': {},
            'warnings': warnings,
            'errors': errors,
        }

        try:
            # 1. Load source image (keep source completely intact)
            pil_source = Image.open(source_path)
            orig_size = pil_source.size  # (W, H)
            orig_mode = pil_source.mode

            # Save immutable source.png
            source_png_path = panel_dir / 'source.png'
            if source_path.suffix.lower() == '.png':
                shutil.copyfile(source_path, source_png_path)
            else:
                pil_source.save(source_png_path, format='PNG')

            # Convert to RGB array for inspection and grayscale
            pil_rgb = pil_source.convert('RGB')
            np_rgb = np.array(pil_rgb)

            # 2. Grayscale Normalization (Requirement A)
            color_bleed = inspect_color_bleed(np_rgb)
            qa_data['color_bleed'] = color_bleed
            if color_bleed['has_color_bleed_warning']:
                warn_msg = (
                    f"Color residue in source RGB: max diff={color_bleed['max_channel_diff']}, "
                    f"colored pixels={color_bleed['colored_pixel_ratio']:.2%}"
                )
                warnings.append(warn_msg)

            np_gray = rgb_to_8bit_grayscale(np_rgb)
            if np_gray.shape[0] != orig_size[1] or np_gray.shape[1] != orig_size[0]:
                raise ValueError(f"Grayscale conversion changed dimensions: {np_gray.shape[::-1]} vs {orig_size}")

            qa_data['checks']['dimension_preserved'] = True

            gray_png_path = panel_dir / 'grayscale.png'
            Image.fromarray(np_gray, mode='L').save(gray_png_path, format='PNG')

            # 3. Character Separation (Requirement B)
            # Choose adapter: Manual mask > Explicit adapter > SAM mode
            adapter = inputs.adapter
            adapter_id = "unknown"

            if inputs.manual_mask_path and inputs.manual_mask_path.exists():
                adapter = ManualMaskAdapter(inputs.manual_mask_path)
                adapter_id = adapter.identifier
            elif adapter is None:
                isolated_python = Path(".venv-sam/Scripts/python.exe")
                default_model = str(inputs.sam_model_path) if inputs.sam_model_path else "sam2.1_t.pt"

                if inputs.sam_mode == 'manual':
                    raise ValueError("SAM mode is 'manual' but no manual_mask_path was provided.")
                elif inputs.sam_mode == 'mock':
                    adapter = MockSamAdapter()
                    adapter_id = adapter.identifier
                elif inputs.sam_mode == 'real':
                    if isolated_python.exists():
                        adapter = SubprocessSamAdapter(venv_python=isolated_python, model_name=default_model)
                    else:
                        adapter = UltralyticsSamAdapter(model_path=default_model)
                    adapter_id = adapter.identifier
                else:  # 'auto'
                    if inputs.manual_mask_path:
                        adapter = ManualMaskAdapter(inputs.manual_mask_path)
                    elif isolated_python.exists():
                        try:
                            adapter = SubprocessSamAdapter(venv_python=isolated_python, model_name=default_model)
                        except Exception as exc:
                            warnings.append(f"Isolated SAM unavailable ({exc}). Using mock segmentation.")
                            adapter = MockSamAdapter()
                    else:
                        try:
                            adapter = UltralyticsSamAdapter(model_path=default_model)
                            adapter._load_model()
                        except SamModelNotAvailableError as exc:
                            warnings.append(f"SAM model unavailable ({exc}). Using mock segmentation.")
                            adapter = MockSamAdapter()
                    adapter_id = adapter.identifier

            # Execute segmentation
            char_mask = adapter.segment(np_gray, prompts=inputs.prompts)
            val = validate_mask(char_mask, (orig_size[1], orig_size[0]))
            qa_data['checks']['mask_validation'] = {
                'is_valid': val.is_valid,
                'is_empty': val.is_empty,
                'is_full': val.is_full,
                'size_matched': val.size_matched,
                'foreground_ratio': val.foreground_ratio,
            }
            if not val.is_valid:
                errors.append(val.message)
                raise ValueError(f"Mask validation failed: {val.message}")

            # Save character_mask.png
            mask_png_path = panel_dir / 'character_mask.png'
            Image.fromarray(char_mask, mode='L').save(mask_png_path, format='PNG')

            # Create character.png: RGBA where RGB is np_gray and Alpha is char_mask
            # Verify: In opaque pixels, source gray pixels MUST BE INTACT.
            char_rgba = np.zeros((orig_size[1], orig_size[0], 4), dtype=np.uint8)
            char_rgba[:, :, 0] = np_gray
            char_rgba[:, :, 1] = np_gray
            char_rgba[:, :, 2] = np_gray
            char_rgba[:, :, 3] = char_mask

            char_png_path = panel_dir / 'character.png'
            Image.fromarray(char_rgba, mode='RGBA').save(char_png_path, format='PNG')

            # Verification test 2 check
            opaque_mask = char_mask > 127
            preserved = np.all(char_rgba[opaque_mask, 0] == np_gray[opaque_mask])
            qa_data['checks']['character_opaque_pixels_preserved'] = bool(preserved)

            # 4. Background Separation (Requirement C)
            bg_clean_path = None
            has_clean_bg = False
            if inputs.clean_background_path and inputs.clean_background_path.exists():
                clean_img = Image.open(inputs.clean_background_path)
                if clean_img.size != orig_size:
                    warn_bg = (
                        f"Clean background size mismatch: got {clean_img.size}, expected {orig_size}. "
                        "Background not used."
                    )
                    warnings.append(warn_bg)
                    qa_data['checks']['clean_background_size_match'] = False
                else:
                    qa_data['checks']['clean_background_size_match'] = True
                    has_clean_bg = True
                    bg_clean_file = panel_dir / 'background_clean.png'
                    clean_gray = clean_img.convert('L')
                    clean_gray.save(bg_clean_file, format='PNG')
                    bg_clean_path = bg_clean_file

            # Create background_hole.png: RGBA with character region transparent
            bg_hole_rgba = np.zeros((orig_size[1], orig_size[0], 4), dtype=np.uint8)
            bg_hole_rgba[:, :, 0] = np_gray
            bg_hole_rgba[:, :, 1] = np_gray
            bg_hole_rgba[:, :, 2] = np_gray
            # Alpha is inverted character mask (255 where background, 0 where character)
            bg_hole_rgba[:, :, 3] = 255 - char_mask

            bg_hole_path = panel_dir / 'background_hole.png'
            Image.fromarray(bg_hole_rgba, mode='RGBA').save(bg_hole_path, format='PNG')
            qa_data['checks']['background_hole_generated'] = True

            # Inpaint background for preview only (Requirement C: OpenCV inpaint is preview-only)
            # Inpainting mask: 255 at character region
            # We dilate the mask slightly (e.g. 5px) to remove outline edge bleed during inpaint
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            inpaint_mask = cv2.dilate(char_mask, kernel, iterations=1)
            inpainted_bg = cv2.inpaint(np_gray, inpaint_mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)

            # 5. Screentone & Effects (Requirement D)
            # Tone settings stored in effects.json, not burned into source assets
            tone_cfg = inputs.tone_config or ToneConfig(preset='dots', density=0.0)
            effects_data = {
                'schema_version': '1.0',
                'panel_id': inputs.panel_id,
                'tones': [tone_cfg.to_dict()],
            }
            effects_json_path = panel_dir / 'effects.json'
            effects_json_path.write_text(json.dumps(effects_data, indent=2, ensure_ascii=False), encoding='utf-8')

            # Render Preview (preview.png)
            # Preview composes:
            # - base background: either clean background (if provided) or inpainted preview background
            # - character with tone applied (if tone density > 0)
            preview_base = np.array(Image.open(bg_clean_path).convert('L')) if (has_clean_bg and bg_clean_path) else inpainted_bg

            # Apply tone to character if specified
            char_preview_gray = np_gray.copy()
            if tone_cfg.density > 0:
                tone_pat = render_tone_pattern(orig_size[0], orig_size[1], tone_cfg)
                # Apply tone within character mask (or tone_mask if provided)
                t_mask = char_mask
                if inputs.tone_mask_path and inputs.tone_mask_path.exists():
                    t_mask_img = Image.open(inputs.tone_mask_path).convert('L')
                    if t_mask_img.size == orig_size:
                        t_mask = np.array(t_mask_img)
                char_preview_gray = apply_tone(char_preview_gray, tone_pat, t_mask, blend_mode=tone_cfg.blend_mode)

            # Composite character over preview base using char_mask
            alpha_f = (char_mask.astype(np.float32) / 255.0)
            preview_composite = (char_preview_gray.astype(np.float32) * alpha_f +
                                 preview_base.astype(np.float32) * (1.0 - alpha_f)).clip(0, 255).astype(np.uint8)

            preview_png_path = panel_dir / 'preview.png'
            Image.fromarray(preview_composite, mode='L').save(preview_png_path, format='PNG')
            qa_data['checks']['preview_generated'] = True

            # 6. Metadata (Requirement 4)
            files_dict = {
                'source': 'source.png',
                'grayscale': 'grayscale.png',
                'character': 'character.png',
                'character_mask': 'character_mask.png',
                'background_hole': 'background_hole.png',
                'preview': 'preview.png',
                'effects': 'effects.json',
                'metadata': 'metadata.json',
                'qa': 'qa.json',
            }
            if bg_clean_path:
                files_dict['background_clean'] = 'background_clean.png'

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            qa_data['duration_ms'] = round(duration_ms, 2)
            qa_data['status'] = 'pass' if not errors else 'fail'
            qa_file.write_text(json.dumps(qa_data, indent=2, ensure_ascii=False), encoding='utf-8')

            metadata_data = {
                'schema_version': '1.0',
                'panel_id': inputs.panel_id,
                'source_hash': source_hash,
                'cache_key': cache_key,
                'created_at': time.time(),
                'duration_ms': round(duration_ms, 2),
                'adapter_identifier': adapter_id,
                'inputs': {
                    'source': str(source_path),
                    'clean_background': str(inputs.clean_background_path) if inputs.clean_background_path else None,
                    'manual_mask': str(inputs.manual_mask_path) if inputs.manual_mask_path else None,
                    'tone_config': tone_dict,
                },
                'image_size': {'width': orig_size[0], 'height': orig_size[1]},
                'status': 'built',
                'files': files_dict,
            }
            metadata_file.write_text(json.dumps(metadata_data, indent=2, ensure_ascii=False), encoding='utf-8')

            return PipelineResult(
                panel_id=inputs.panel_id,
                output_dir=panel_dir,
                status='built',
                cache_key=cache_key,
                duration_ms=duration_ms,
                files=files_dict,
                metadata=metadata_data,
                qa=qa_data,
            )

        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            qa_data['duration_ms'] = round(duration_ms, 2)
            qa_data['status'] = 'fail'
            errors.append(str(exc))
            try:
                qa_file.write_text(json.dumps(qa_data, indent=2, ensure_ascii=False), encoding='utf-8')
            except Exception:
                pass
            raise


def render_character_at_target_resolution(
    character_png_path: Union[str, Path],
    target_width: int,
    target_height: int,
    tone_config: ToneConfig,
    tone_mask_png_path: Optional[Union[str, Path]] = None,
) -> np.ndarray:
    """Render character at target output resolution with resolution-independent screentones.

    Crucial requirement: Tone pitch, line width, and spacing remain constant
    independent of character scaling.
    """
    char_img = Image.open(character_png_path).convert('RGBA')
    scaled_char = char_img.resize((target_width, target_height), Image.Resampling.LANCZOS)
    np_char = np.array(scaled_char)

    gray = np_char[:, :, 0]
    alpha = np_char[:, :, 3]

    # Generate tone pattern directly at target canvas resolution
    tone_pattern = render_tone_pattern(target_width, target_height, tone_config)

    # Tone mask: default to scaled character alpha
    if tone_mask_png_path and Path(tone_mask_png_path).exists():
        t_mask_img = Image.open(tone_mask_png_path).convert('L')
        scaled_t_mask = t_mask_img.resize((target_width, target_height), Image.Resampling.LANCZOS)
        mask = np.array(scaled_t_mask)
    else:
        mask = alpha

    toned_gray = apply_tone(gray, tone_pattern, mask, blend_mode=tone_config.blend_mode)

    result_rgba = np.zeros((target_height, target_width, 4), dtype=np.uint8)
    result_rgba[:, :, 0] = toned_gray
    result_rgba[:, :, 1] = toned_gray
    result_rgba[:, :, 2] = toned_gray
    result_rgba[:, :, 3] = alpha
    return result_rgba


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="MangaGitFlow Intermediate Image Pipeline (Gemini/AI composite -> Manga intermediates)",
    )
    parser.add_argument("source", help="Path to input image (JPEG or PNG)")
    parser.add_argument("--panel-id", help="Panel identifier (defaults to source filename stem)")
    parser.add_argument("--output-dir", default="build/intermediate", help="Root directory for outputs")
    parser.add_argument("--clean-background", help="Path to character-removed clean background image")
    parser.add_argument("--manual-mask", help="Path to manually edited character mask PNG")
    parser.add_argument("--tone-config", help="Path to JSON file containing ToneConfig parameters")
    parser.add_argument("--tone-preset", choices=['dots', 'hatching', 'stipple'], default=None)
    parser.add_argument("--tone-density", type=float, default=None)
    parser.add_argument("--tone-spacing", type=int, default=None)
    parser.add_argument("--tone-line-width", type=int, default=None)
    parser.add_argument("--tone-angle", type=float, default=None)
    parser.add_argument("--sam-mode", choices=['manual', 'mock', 'real', 'auto'], default='auto')
    parser.add_argument("--sam-model", help="Path to SAM model weights (e.g. sam2_b.pt)")
    parser.add_argument("--force", action="store_true", help="Force rebuild ignoring cache")
    parser.add_argument("--locked", action="store_true", help="Protect locked assets from overwrite")
    parser.add_argument("--json", action="store_true", help="Output result as JSON to stdout")

    args = parser.parse_args(argv)

    source_path = Path(args.source)
    panel_id = args.panel_id or source_path.stem

    # Build ToneConfig
    tone_cfg = None
    if args.tone_config and Path(args.tone_config).exists():
        cfg_dict = json.loads(Path(args.tone_config).read_text(encoding='utf-8'))
        tone_cfg = ToneConfig.from_dict(cfg_dict)
    elif args.tone_preset:
        tone_cfg = ToneConfig(preset=args.tone_preset)

    if tone_cfg:
        if args.tone_density is not None:
            tone_cfg.density = args.tone_density
        if args.tone_spacing is not None:
            tone_cfg.spacing = args.tone_spacing
        if args.tone_line_width is not None:
            tone_cfg.line_width = args.tone_line_width
        if args.tone_angle is not None:
            tone_cfg.angle = args.tone_angle

    pipeline = IntermediatePipeline(output_root=args.output_dir)
    inputs = PipelineInputs(
        source_path=source_path,
        panel_id=panel_id,
        clean_background_path=Path(args.clean_background) if args.clean_background else None,
        manual_mask_path=Path(args.manual_mask) if args.manual_mask else None,
        tone_config=tone_cfg,
        sam_mode=args.sam_mode,
        sam_model_path=Path(args.sam_model) if args.sam_model else None,
        force=args.force,
        locked=args.locked,
    )

    try:
        result = pipeline.process(inputs)
        if args.json:
            print(json.dumps({
                'panel_id': result.panel_id,
                'status': result.status,
                'output_dir': str(result.output_dir),
                'cache_key': result.cache_key,
                'duration_ms': result.duration_ms,
                'files': result.files,
                'qa_status': result.qa.get('status'),
                'warnings': result.qa.get('warnings', []),
            }, ensure_ascii=False, indent=2))
        else:
            print(f"[{result.status.upper()}] Panel: {result.panel_id} -> {result.output_dir} ({result.duration_ms:.1f}ms)")
            if result.qa.get('warnings'):
                for w in result.qa['warnings']:
                    print(f"  [WARN] {w}")
        return 0
    except Exception as exc:
        print(f"[ERROR] Panel: {panel_id} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

