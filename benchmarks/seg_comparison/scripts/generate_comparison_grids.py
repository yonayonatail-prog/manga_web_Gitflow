import os
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_DIR = BASE_DIR / "inputs"
OUTPUT_DIR = BASE_DIR / "outputs"
COMP_DIR = OUTPUT_DIR / "comparison"
MANIFEST_PATH = INPUT_DIR / "manifest.json"

COMP_DIR.mkdir(parents=True, exist_ok=True)

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

def add_header(img, text, height=36, font_size=18, bg_color=(30, 30, 30), fg_color=(255, 255, 255)):
    w, h = img.size
    header = Image.new("RGB", (w, height), bg_color)
    draw = ImageDraw.Draw(header)
    # Simple draw text
    draw.text((10, height//4), text, fill=fg_color)
    combined = Image.new("RGB", (w, h + height))
    combined.paste(header, (0, 0))
    combined.paste(img, (0, height))
    return combined

def generate_panel_grid(item):
    img_id = item["id"]
    title = item["title"]
    
    # Sources
    orig_path = item["input_path"]
    orig_img = Image.open(orig_path).convert("RGB")
    
    models = [
        ("sam2_tiny", "SAM 2.1 Tiny"),
        ("sam2_base_plus", "SAM 2.1 Base+"),
        ("anime_seg", "SkyTNT Anime Seg"),
        ("hybrid", "Hybrid (SAM+AnimeSeg)")
    ]
    
    target_thumb_size = (320, 240)
    
    # Row 1: Original + Cutout Checkerboard
    cells_row1 = []
    # Orig
    orig_cell = orig_img.copy()
    orig_cell.thumbnail(target_thumb_size, Image.Resampling.LANCZOS)
    cells_row1.append(add_header(orig_cell, "Original Frame"))
    
    for m_id, m_name in models:
        p = OUTPUT_DIR / m_id / f"{img_id}_shift10_check.png"
        if not p.exists():
            p = OUTPUT_DIR / m_id / f"{img_id}_rgba.png"
        if p.exists():
            im = Image.open(p).convert("RGB")
            im.thumbnail(target_thumb_size, Image.Resampling.LANCZOS)
            cells_row1.append(add_header(im, f"{m_name} (Checker)"))
        else:
            placeholder = Image.new("RGB", target_thumb_size, (60, 60, 60))
            cells_row1.append(add_header(placeholder, f"{m_name} (Pending)"))
            
    # Row 2: 10px Shift on White Background
    cells_row2 = []
    # Header label for row
    for m_id, m_name in models:
        p = OUTPUT_DIR / m_id / f"{img_id}_shift10_white.png"
        if p.exists():
            im = Image.open(p).convert("RGB")
            im.thumbnail(target_thumb_size, Image.Resampling.LANCZOS)
            cells_row2.append(add_header(im, f"{m_name} (+10px White BG)"))
        else:
            placeholder = Image.new("RGB", target_thumb_size, (60, 60, 60))
            cells_row2.append(add_header(placeholder, f"{m_name} (Pending)"))
            
    # Row 3: 10px Shift on Black Background
    cells_row3 = []
    for m_id, m_name in models:
        p = OUTPUT_DIR / m_id / f"{img_id}_shift10_black.png"
        if p.exists():
            im = Image.open(p).convert("RGB")
            im.thumbnail(target_thumb_size, Image.Resampling.LANCZOS)
            cells_row3.append(add_header(im, f"{m_name} (+10px Black BG)"))
        else:
            placeholder = Image.new("RGB", target_thumb_size, (60, 60, 60))
            cells_row3.append(add_header(placeholder, f"{m_name} (Pending)"))
            
    # Assemble into single grid image
    # Cell size uniform
    cell_w = max(c.size[0] for c in cells_row1)
    cell_h = max(c.size[1] for c in cells_row1)
    
    grid_w = cell_w * 5 + 30
    grid_h = cell_h * 3 + 80
    
    grid_img = Image.new("RGB", (grid_w, grid_h), (20, 20, 20))
    draw = ImageDraw.Draw(grid_img)
    draw.text((15, 10), f"Evaluation Grid: {img_id} - {title}", fill=(255, 255, 255))
    
    # Paste Row 1
    y_offset = 40
    for idx, c in enumerate(cells_row1):
        x_offset = 10 + idx * (cell_w + 5)
        grid_img.paste(c, (x_offset, y_offset))
        
    # Paste Row 2
    y_offset += cell_h + 10
    draw.text((15, y_offset - 15), "10px Shifted onto Standard Manga White Background (#FFFFFF):", fill=(200, 200, 200))
    for idx, c in enumerate(cells_row2):
        x_offset = 10 + (idx + 1) * (cell_w + 5)
        grid_img.paste(c, (x_offset, y_offset))
        
    # Paste Row 3
    y_offset += cell_h + 10
    draw.text((15, y_offset - 15), "10px Shifted onto Black Background (#000000 - Exposes White Fringe & Halo):", fill=(200, 200, 200))
    for idx, c in enumerate(cells_row3):
        x_offset = 10 + (idx + 1) * (cell_w + 5)
        grid_img.paste(c, (x_offset, y_offset))
        
    out_path = COMP_DIR / f"{img_id}_comparison_grid.png"
    grid_img.save(str(out_path), format="PNG")
    print(f"Comparison grid saved: {out_path.name}")

def generate_all_grids():
    for item in manifest:
        generate_panel_grid(item)
    print("\nAll comparison grids generated!")

if __name__ == "__main__":
    generate_all_grids()
