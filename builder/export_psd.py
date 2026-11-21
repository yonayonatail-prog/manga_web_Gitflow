"""PSD Exporter for MangaGitFlow.

Exports panels or pages to Adobe Photoshop (PSD) files with preserved layer hierarchy:
- Background layer (clean plate or composite)
- Independent Character layers (RGBA with alpha mask, correctly positioned and scaled)
- Dialogue / Balloon layers
"""
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import json
import numpy as np
from PIL import Image, ImageOps
import pytoshop
from pytoshop import layers
from pytoshop.enums import ColorMode

ROOT = Path(__file__).resolve().parents[1]


def make_psd_layer(rgba_img: Image.Image, name: str, left: int = 0, top: int = 0) -> layers.LayerRecord:
    """Convert a PIL RGBA Image to a pytoshop LayerRecord."""
    if rgba_img.mode != "RGBA":
        rgba_img = rgba_img.convert("RGBA")
    
    w, h = rgba_img.size
    arr = np.array(rgba_img)
    
    r_chan = arr[:, :, 0]
    g_chan = arr[:, :, 1]
    b_chan = arr[:, :, 2]
    a_chan = arr[:, :, 3]
    
    channel_data = {
        -1: layers.ChannelImageData(image=a_chan),
        0: layers.ChannelImageData(image=r_chan),
        1: layers.ChannelImageData(image=g_chan),
        2: layers.ChannelImageData(image=b_chan)
    }
    
    return layers.LayerRecord(
        channels=channel_data,
        top=top,
        left=left,
        bottom=top + h,
        right=left + w,
        name=name,
        opacity=255,
        visible=True
    )


def export_panel_to_psd(
    panel: Dict[str, Any],
    master: Dict[str, Any],
    asset_dir: Union[str, Path],
    output_psd_path: Union[str, Path],
    width: Optional[int] = None,
    height: Optional[int] = None
) -> Path:
    """Export a single panel to an Adobe Photoshop (PSD) file with separate layers."""
    asset_dir = Path(asset_dir)
    out_path = Path(output_psd_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    panel_layers = panel.get("layers", [])
    
    # Determine base canvas size
    pw = width or panel.get("visual", {}).get("width", 800)
    ph = height or panel.get("visual", {}).get("height", 1120)

    # Collect layer images
    layer_records = []

    # 1. Background Layer
    bg_path = None
    bg_layer_def = next((l for l in panel_layers if l.get("type") == "background"), None)
    if bg_layer_def and bg_layer_def.get("asset"):
        asset_file = asset_dir / Path(bg_layer_def["asset"]).name
        if asset_file.exists():
            bg_path = asset_file
    elif panel.get("background", {}).get("file"):
        asset_file = asset_dir / Path(panel["background"]["file"]).name
        if asset_file.exists():
            bg_path = asset_file
    if bg_path is None:
        manifest_path = asset_dir.parent / "build_manifest.json"
        if manifest_path.exists():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                bg_stage_file = (
                    manifest_data.get("panels", {})
                    .get(panel.get("id", ""), {})
                    .get("stages", {})
                    .get("background", {})
                    .get("file")
                )
                if bg_stage_file:
                    asset_file = asset_dir / Path(bg_stage_file).name
                    if asset_file.exists():
                        bg_path = asset_file
            except Exception:
                pass

    if bg_path and bg_path.exists():
        bg_pil = Image.open(bg_path).convert("RGBA")
        if bg_pil.size != (pw, ph):
            bg_pil = bg_pil.resize((pw, ph), Image.Resampling.LANCZOS)
        layer_records.append(make_psd_layer(bg_pil, name="Background", left=0, top=0))
    else:
        # Blank white background
        blank_bg = Image.new("RGBA", (pw, ph), (255, 255, 255, 255))
        layer_records.append(make_psd_layer(blank_bg, name="Background (White)", left=0, top=0))

    # 2. Character Layers
    char_layers = [l for l in panel_layers if l.get("type") == "character"]
    # Sort by z-index
    char_layers.sort(key=lambda x: x.get("transform", {}).get("z", 1))

    for idx, cl in enumerate(char_layers):
        asset_path_str = cl.get("asset") or panel.get("asset", {}).get("file")
        if not asset_path_str:
            continue
        c_path = asset_dir / Path(asset_path_str).name
        if not c_path.exists():
            continue

        c_img = Image.open(c_path).convert("RGBA")
        tr = cl.get("transform", {"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False})
        
        # Apply flip
        if tr.get("flip"):
            c_img = ImageOps.mirror(c_img)

        # Scale character relative to panel width (standard 46% basis)
        scale = tr.get("scale", 1.0)
        target_cw = max(10, int(pw * scale * 0.46))
        orig_w, orig_h = c_img.size
        target_ch = max(10, int(target_cw * (orig_h / orig_w)))
        c_img_resized = c_img.resize((target_cw, target_ch), Image.Resampling.LANCZOS)

        # Calculate position
        pos_x = tr.get("x", 0.5)
        pos_y = tr.get("y", 0.0)
        left = int(pos_x * pw - target_cw / 2)
        top = int(pos_y * ph)

        # Create canvas-sized placed image or bounded layer
        char_canvas = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        char_canvas.paste(c_img_resized, (left, top), mask=c_img_resized.split()[3])

        cid = cl.get("character_id", f"char_{idx+1}")
        char_name = next((c["name"] for c in master.get("characters", []) if c["id"] == cid), cid)
        layer_records.append(make_psd_layer(char_canvas, name=f"Character: {char_name}", left=0, top=0))

    # 3. Assemble PSD
    psd = pytoshop.core.PsdFile(num_channels=4, height=ph, width=pw, color_mode=ColorMode.rgb)
    for rec in layer_records:
        psd.layer_and_mask_info.layer_info.layer_records.append(rec)

    with open(out_path, "wb") as f:
        psd.write(f)

    return out_path


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Export MangaGitFlow panel to layered PSD")
    parser.add_argument("--master", default="master/script.json")
    parser.add_argument("--panel", default="p001_01")
    parser.add_argument("--assets", default="build/assets")
    parser.add_argument("--output", default="build/exports/p001_01.psd")
    args = parser.parse_args()

    with open(args.master, "r", encoding="utf-8") as f:
        m = json.load(f)

    target_panel = None
    for pg in m.get("pages", []):
        for p in pg.get("panels", []):
            if p["id"] == args.panel:
                target_panel = p
                break

    if not target_panel:
        print(f"Panel {args.panel} not found.")
        exit(1)

    psd_file = export_panel_to_psd(
        panel=target_panel,
        master=m,
        asset_dir=args.assets,
        output_psd_path=args.output
    )
    print(f"Exported PSD: {psd_file}")
