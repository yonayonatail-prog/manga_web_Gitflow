"""Thin adapter connecting MangaGitFlow pipeline with the Intermediate Image Pipeline.

Preserves existing master/script.json integrity.
Never overwrites locked assets.
Operates strictly on disposable build derivations.
"""
from pathlib import Path
from typing import Any, Dict, Optional
import json

from builder.intermediate import IntermediatePipeline, PipelineInputs
from builder.tones import ToneConfig


def run_intermediate_for_panel(
    panel: Dict[str, Any],
    build_dir: Path,
    source_image_path: Path,
    clean_background_path: Optional[Path] = None,
    manual_mask_path: Optional[Path] = None,
    tone_config: Optional[Dict[str, Any]] = None,
    force: bool = False,
    sam_mode: str = 'auto',
) -> Dict[str, Any]:
    """Execute intermediate pipeline for a single panel within the build directory."""
    panel_id = panel['id']
    intermediate_root = Path(build_dir) / 'intermediate'
    pipeline = IntermediatePipeline(output_root=intermediate_root)

    tone_cfg = ToneConfig.from_dict(tone_config) if tone_config else None
    is_locked = bool(panel.get('asset', {}).get('locked', False))

    inputs = PipelineInputs(
        source_path=Path(source_image_path),
        panel_id=panel_id,
        clean_background_path=Path(clean_background_path) if clean_background_path else None,
        manual_mask_path=Path(manual_mask_path) if manual_mask_path else None,
        tone_config=tone_cfg,
        sam_mode=sam_mode,
        force=force,
        locked=is_locked,
    )

    result = pipeline.process(inputs)
    return {
        'panel_id': result.panel_id,
        'status': result.status,
        'output_dir': str(result.output_dir),
        'cache_key': result.cache_key,
        'files': result.files,
        'qa': result.qa,
    }
