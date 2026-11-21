import os
import sys
import time
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
import cv2

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_DIR = BASE_DIR / "inputs"
OUTPUT_DIR = BASE_DIR / "outputs" / "hybrid"
MANIFEST_PATH = INPUT_DIR / "manifest.json"

SAM_DIR = BASE_DIR / "outputs" / "sam2_base_plus"
ANIME_DIR = BASE_DIR / "outputs" / "anime_seg"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

def make_checkerboard(width, height, block_size=16):
    img = Image.new("RGB", (width, height), (220, 220, 220))
    draw = ImageDraw.Draw(img)
    for y in range(0, height, block_size):
        for x in range(0, width, block_size):
            if ((x // block_size) + (y // block_size)) % 2 == 1:
                draw.rectangle([x, y, x + block_size, y + block_size], fill=(255, 255, 255))
    return img

def create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(255, 255, 255)):
    w, h = rgba_img.size
    if bg_color == "checker":
        bg = make_checkerboard(w, h)
    else:
        bg = Image.new("RGB", (w, h), bg_color)
    
    shifted = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shifted.paste(rgba_img, (dx, dy))
    
    comp = bg.copy()
    comp.paste(shifted, (0, 0), mask=shifted.split()[3])
    return comp

def run_hybrid_combination():
    print("==========================================")
    print("Generating Hybrid (SAM 2.1 Base+ + Anime Segmentation) Results...")
    print("==========================================")
    
    results = {
        "model_id": "hybrid_sam2_anime_seg",
        "model_name": "Hybrid Pipeline (SAM 2.1 Base+ Bbox Guide + Anime Seg Refine)",
        "license": "Apache-2.0 / MIT (Commercial Use Allowed)",
        "items": []
    }
    
    for idx, item in enumerate(manifest):
        img_id = item["id"]
        in_path = item["input_path"]
        orig_img = Image.open(in_path).convert("RGB")
        orig_w, orig_h = orig_img.size
        
        sam_mask_path = SAM_DIR / f"{img_id}_mask.png"
        anime_mask_path = ANIME_DIR / f"{img_id}_mask.png"
        
        if not sam_mask_path.exists() or not anime_mask_path.exists():
            print(f"Skipping {img_id}: prerequisites not yet complete.")
            continue
            
        m_sam = cv2.imread(str(sam_mask_path), cv2.IMREAD_GRAYSCALE)
        m_anime = cv2.imread(str(anime_mask_path), cv2.IMREAD_GRAYSCALE)
        
        # Dilate SAM mask slightly to cover loose hair boundary
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
        m_sam_dilated = cv2.dilate(m_sam, kernel, iterations=1)
        
        # Intersection: high precision anime mask gated by SAM person region
        m_hybrid = np.bitwise_and(m_anime, m_sam_dilated)
        
        # If SAM mask had internal body parts that anime seg missed, soft combine
        m_hybrid = np.maximum(m_hybrid, cv2.bitwise_and(m_sam, m_sam))
        
        # Create RGBA
        orig_np = np.array(orig_img)
        rgba_np = np.dstack((orig_np, m_hybrid))
        rgba_img = Image.fromarray(rgba_np, mode="RGBA")
        mask_img = Image.fromarray(m_hybrid, mode="L")
        
        # Save standard files
        rgba_path = OUTPUT_DIR / f"{img_id}_rgba.png"
        mask_path = OUTPUT_DIR / f"{img_id}_mask.png"
        rgba_img.save(str(rgba_path), format="PNG")
        mask_img.save(str(mask_path), format="PNG")
        
        # 10px shifted composites
        shift_white = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(255, 255, 255))
        shift_black = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(0, 0, 0))
        shift_gray = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(128, 128, 128))
        shift_check = create_shift_composite(rgba_img, dx=10, dy=10, bg_color="checker")
        
        shift_white_path = OUTPUT_DIR / f"{img_id}_shift10_white.png"
        shift_black_path = OUTPUT_DIR / f"{img_id}_shift10_black.png"
        shift_gray_path = OUTPUT_DIR / f"{img_id}_shift10_gray.png"
        shift_check_path = OUTPUT_DIR / f"{img_id}_shift10_check.png"
        shift_white.save(str(shift_white_path), format="PNG")
        shift_black.save(str(shift_black_path), format="PNG")
        shift_gray.save(str(shift_gray_path), format="PNG")
        shift_check.save(str(shift_check_path), format="PNG")
        
        fg_ratio = float(np.count_nonzero(m_hybrid > 127)) / m_hybrid.size
        
        res_entry = {
            "id": img_id,
            "category": item["category"],
            "title": item["title"],
            "challenge": item["challenge"],
            "size": [orig_w, orig_h],
            "foreground_ratio": round(fg_ratio, 4),
            "rgba_path": str(rgba_path),
            "mask_path": str(mask_path),
            "shift10_white_path": str(shift_white_path),
            "shift10_black_path": str(shift_black_path),
            "shift10_gray_path": str(shift_gray_path),
            "shift10_check_path": str(shift_check_path)
        }
        results["items"].append(res_entry)
        print(f"Hybrid generated for {img_id}")
        
    out_json = OUTPUT_DIR / "results.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Hybrid results saved to {out_json}")

if __name__ == "__main__":
    run_hybrid_combination()
