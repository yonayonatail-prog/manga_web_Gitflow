"""Batch Segment: Production multi-panel layerization pipeline for MangaGitFlow.

Processes comic panels non-destructively:
- Extracts characters (RGBA PNG + crisp binary mask)
- Generates uncompleted background clean plates
- Records SHA-256, model configuration, and performance metrics
- Updates master/script.json panel.layers safely
- Supports single panel, single page, or full-book batch processing
- Emits comprehensive JSON execution log
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from builder.layer_segmenter import LayerSegmenter, compute_file_sha256, get_vram_usage_mb


def load_master_script(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_master_script(path: Path, data: Dict[str, Any]) -> None:
    # Atomic write via temp file
    temp_path = path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    temp_path.replace(path)


def run_batch_segmentation(
    master_path: Path,
    assets_dir: Path,
    target_panel: Optional[str] = None,
    target_page: Optional[str] = None,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    master = load_master_script(master_path)
    segmenter = LayerSegmenter()

    reports = []
    total_panels = 0
    processed_count = 0
    skipped_count = 0
    failed_count = 0

    t_batch_start = time.perf_counter()

    for page in master.get("pages", []):
        page_id = page.get("id")
        if target_page and page_id != target_page:
            continue

        for panel in page.get("panels", []):
            panel_id = panel.get("id")
            total_panels += 1

            if target_panel and panel_id != target_panel:
                continue

            bg_info = panel.get("background", {})
            bg_file = bg_info.get("file")

            # Check if source image exists
            if not bg_file:
                reports.append({
                    "panel_id": panel_id,
                    "status": "skipped_no_background",
                    "reason": "Panel has no background file"
                })
                skipped_count += 1
                continue

            # Strip leading slash if present
            filename = Path(bg_file).name
            src_img_path = assets_dir / filename

            # If background file points to existing segmented bg (e.g. p001_01_bg.png),
            # check if original asset exists (e.g. ep01_p001_01.png)
            if "_bg.png" in filename:
                candidates = list(assets_dir.glob(f"*{panel_id}*.png"))
                candidates = [c for c in candidates if "_bg" not in c.name and "_mask" not in c.name and not any(f"_{ch}" in c.name for ch in ["mio", "emi", "nagi"])]
                if candidates:
                    src_img_path = candidates[0]
            elif not src_img_path.exists():
                # Also check public/assets or workspace root / assets
                alt_paths = [ROOT / "public/assets" / filename, ROOT / "assets" / filename]
                for alt in alt_paths:
                    if alt.exists():
                        src_img_path = alt
                        break

            if not src_img_path.exists():
                reports.append({
                    "panel_id": panel_id,
                    "status": "skipped_file_missing",
                    "file": str(src_img_path),
                    "reason": "Source image does not exist"
                })
                skipped_count += 1
                continue

            # Determine characters in panel
            characters = []
            if "visual" in panel and "character" in panel["visual"]:
                c = panel["visual"]["character"]
                if c:
                    characters.append(c)
            # Add dialogue speakers
            for d in panel.get("dialogue", []):
                spk = d.get("speaker")
                if spk and spk not in characters:
                    characters.append(spk)

            if not characters:
                characters = ["subject"]

            print(f"[{panel_id}] Processing: source={src_img_path.name}, characters={characters}...")

            t_p_start = time.perf_counter()
            try:
                layers = segmenter.segment_panel_image(
                    image_path=src_img_path,
                    output_dir=assets_dir,
                    panel_id=panel_id,
                    character_ids=characters,
                    force=force,
                )

                t_p_elapsed = time.perf_counter() - t_p_start

                # Check if segmentation succeeded
                is_fallback = any(l.status == "fallback" for l in layers)
                if is_fallback:
                    reports.append({
                        "panel_id": panel_id,
                        "status": "fallback",
                        "time_ms": round(t_p_elapsed * 1000, 2),
                        "reason": "Segmentation engine fell back to original composite"
                    })
                    failed_count += 1
                    continue

                # Update panel layers in master JSON
                if not dry_run:
                    new_layers = []
                    for l in layers:
                        layer_dict = {
                            "id": l.layer_id,
                            "type": l.layer_type,
                            "asset": l.file,
                            "transform": l.transform,
                        }
                        if l.character_id:
                            layer_dict["character_id"] = l.character_id
                            layer_dict["source"] = "manual"

                        new_layers.append(layer_dict)

                    panel["layers"] = new_layers
                    # Set background to uncompleted clean plate
                    bg_layer = next((l for l in layers if l.layer_type == "background"), None)
                    if bg_layer:
                        panel["background"] = {
                            "type": "image",
                            "file": bg_layer.file,
                            "composite": False
                        }

                processed_count += 1
                reports.append({
                    "panel_id": panel_id,
                    "status": "success",
                    "time_ms": round(t_p_elapsed * 1000, 2),
                    "layers_count": len(layers),
                    "character_layers": [l.layer_id for l in layers if l.layer_type == "character"],
                    "has_occlusion": any(l.has_occlusion for l in layers),
                })
                print(f"[{panel_id}] Success: {len(layers)} layers created in {t_p_elapsed*1000:.1f}ms")

            except Exception as e:
                t_p_elapsed = time.perf_counter() - t_p_start
                failed_count += 1
                reports.append({
                    "panel_id": panel_id,
                    "status": "error",
                    "error": str(e),
                    "time_ms": round(t_p_elapsed * 1000, 2)
                })
                print(f"[{panel_id}] Error: {e}")

    t_batch_total = time.perf_counter() - t_batch_start

    # Save updated master script
    if not dry_run and processed_count > 0:
        save_master_script(master_path, master)
        print(f"Saved updated master script: {master_path}")

    summary = {
        "timestamp": datetime.now().isoformat(),
        "total_panels": total_panels,
        "processed": processed_count,
        "skipped": skipped_count,
        "failed": failed_count,
        "total_time_s": round(t_batch_total, 2),
        "peak_vram_mb": get_vram_usage_mb(),
        "reports": reports
    }

    # Save summary report
    report_file = ROOT / "build" / "batch_segment_report.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"\nBatch Completed in {t_batch_total:.2f}s:")
    print(f"  Processed: {processed_count}, Skipped: {skipped_count}, Failed: {failed_count}")
    print(f"  Report written to: {report_file}")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MangaGitFlow Batch Panel Layerization")
    parser.add_argument("--master", default="master/script.json", help="Path to master/script.json")
    parser.add_argument("--assets", default="build/assets", help="Path to assets dir")
    parser.add_argument("--panel", default=None, help="Target specific panel ID")
    parser.add_argument("--page", default=None, help="Target specific page ID")
    parser.add_argument("--force", action="store_true", help="Force recomputation ignoring cache")
    parser.add_argument("--dry-run", action="store_true", help="Run segmentation without writing master JSON")
    args = parser.parse_args()

    run_batch_segmentation(
        master_path=ROOT / args.master,
        assets_dir=ROOT / args.assets,
        target_panel=args.panel,
        target_page=args.page,
        force=args.force,
        dry_run=args.dry_run
    )
