import os
import json
from pathlib import Path
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent.parent
AUDIT_DIR = BASE_DIR / "outputs" / "additional_audit"
SHEETS_DIR = AUDIT_DIR / "comparison_sheets"
SHEETS_DIR.mkdir(parents=True, exist_ok=True)

MANIFEST_PATH = BASE_DIR / "inputs" / "manifest.json"
with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

def add_banner(img, title, subtitle="", height=48, bg_color=(25, 25, 25), fg_color=(255, 255, 255)):
    w, h = img.size
    banner = Image.new("RGB", (w, height), bg_color)
    draw = ImageDraw.Draw(banner)
    draw.text((12, 8), title, fill=fg_color)
    if subtitle:
        draw.text((12, 26), subtitle, fill=(180, 180, 180))
    res = Image.new("RGB", (w, h + height))
    res.paste(banner, (0, 0))
    res.paste(img, (0, height))
    return res

def create_panel_audit_sheet(item):
    img_id = item["id"]
    title = item["title"]
    p_dir = AUDIT_DIR / img_id
    
    # Check if files exist
    orig_path = item["source"]
    orig_img = Image.open(orig_path).convert("RGB")
    
    # We want a 2x3 or 2x4 grid:
    # Top Row:
    # 1. Original (Full Res thumb)
    # 2. Anime Seg Mask
    # 3. Person A Hybrid V1 Mask (Dilation 15px)
    # 4. Person A Shifted +10px on White (#FFFFFF)
    # Bottom Row:
    # 5. Person A Shifted +10px on Black (#000000 - reveals white fringe)
    # 6. Person A Shifted +10px on Tone (Screentone dots)
    # 7. Person B / Overlap detail (if multi-person) or Dilation 45px variant
    # 8. Person A Hybrid RGBA on Checker
    
    thumb_size = (480, 360)
    
    def load_thumb(p, default_color=(50, 50, 50)):
        if p and p.exists():
            im = Image.open(p).convert("RGB")
            im.thumbnail(thumb_size, Image.Resampling.LANCZOS)
            return im
        return Image.new("RGB", thumb_size, default_color)

    c1 = add_banner(load_thumb(Path(orig_path)), "1. Original Frame", f"Full Res {orig_img.size[0]}x{orig_img.size[1]}")
    c2 = add_banner(load_thumb(p_dir / "anime_seg_full_mask.png"), "2. Anime Seg (Full Image)", "Global Saliency Edge (All chars)")
    c3 = add_banner(load_thumb(p_dir / "person_a_hybrid_v1_mask.png"), "3. Hybrid Person A Mask", "SAM Bbox Gate + Anime Seg Edge")
    c4 = add_banner(load_thumb(p_dir / "person_a_shift10_full_white.png"), "4. Person A +10px on White", "Standard Manga Background")
    
    c5 = add_banner(load_thumb(p_dir / "person_a_shift10_full_black.png"), "5. Person A +10px on Black", "Exposes White/Tone Fringe & Halos")
    c6 = add_banner(load_thumb(p_dir / "person_a_shift10_full_tone.png"), "6. Person A +10px on Screentone", "Screen Tone Artifact Inspection")
    
    # Check if person B exists
    p_b_path = p_dir / "person_b_hybrid_v1_rgba.png"
    if p_b_path.exists():
        c7 = add_banner(load_thumb(p_dir / "person_b_shift10_full_white.png"), "7. Person B +10px on White", "Individually Separated Character B")
    else:
        c7 = add_banner(load_thumb(p_dir / "person_a_hybrid_v2_dil45_mask.png"), "7. Variant: Dilate 45px Mask", "Wider Hair Tolerance Comparison")
        
    c8 = add_banner(load_thumb(p_dir / "person_a_shift10_full_check.png"), "8. Person A on Checkerboard", "Transparency & Edge Alpha Matting")
    
    row1 = [c1, c2, c3, c4]
    row2 = [c5, c6, c7, c8]
    
    max_w = max(c.size[0] for c in row1)
    max_h = max(c.size[1] for c in row1)
    
    sheet_w = max_w * 4 + 50
    sheet_h = max_h * 2 + 70
    
    sheet = Image.new("RGB", (sheet_w, sheet_h), (15, 15, 15))
    draw = ImageDraw.Draw(sheet)
    draw.text((15, 8), f"Full-Resolution Audit Sheet: {img_id} - {title}", fill=(255, 255, 255))
    
    for i, c in enumerate(row1):
        x = 10 + i * (max_w + 10)
        sheet.paste(c, (x, 35))
        
    for i, c in enumerate(row2):
        x = 10 + i * (max_w + 10)
        sheet.paste(c, (x, 35 + max_h + 10))
        
    out_file = SHEETS_DIR / f"{img_id}_fullres_audit_sheet.png"
    sheet.save(str(out_file), format="PNG")
    print(f"Audit sheet saved: {out_file.name}")

for item in manifest:
    create_panel_audit_sheet(item)

print("\nAll full-resolution audit sheets generated successfully!")
