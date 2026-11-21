import os
import sys
import time
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
import cv2
import torch
from ultralytics import SAM, YOLO
import onnxruntime as ort

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_DIR = BASE_DIR / "inputs"
MANIFEST_PATH = INPUT_DIR / "manifest.json"
AUDIT_OUT_DIR = BASE_DIR / "outputs" / "additional_audit"
AUDIT_OUT_DIR.mkdir(parents=True, exist_ok=True)

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

# Initialize models
device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Loading SAM 2.1 Base+ on {device}...")
sam_base = SAM(str(BASE_DIR.parent / "models" / "sam2.1_b.pt"))
yolo_model = YOLO("yolo11n.pt")

print("Loading SkyTNT Anime Seg with DirectML/CUDA...")
ort_opts = ort.SessionOptions()
ort_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
providers = ['DmlExecutionProvider', 'CPUExecutionProvider']
anime_sess = ort.InferenceSession(str(BASE_DIR.parent / "models" / "isnetis.onnx"), ort_opts, providers=providers)
anime_in = anime_sess.get_inputs()[0].name
anime_out = anime_sess.get_outputs()[0].name

def make_checkerboard(width, height, block_size=24):
    img = Image.new("RGB", (width, height), (220, 220, 220))
    draw = ImageDraw.Draw(img)
    for y in range(0, height, block_size):
        for x in range(0, width, block_size):
            if ((x // block_size) + (y // block_size)) % 2 == 1:
                draw.rectangle([x, y, x + block_size, y + block_size], fill=(255, 255, 255))
    return img

def make_screentone(width, height, dot_pitch=8, dot_radius=2):
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(0, height, dot_pitch):
        offset = (dot_pitch // 2) if (y // dot_pitch) % 2 == 1 else 0
        for x in range(offset, width, dot_pitch):
            draw.ellipse([x-dot_radius, y-dot_radius, x+dot_radius, y+dot_radius], fill=(80, 80, 80))
    return img

def create_shift_composite(rgba_img, dx=10, dy=10, bg_type="white"):
    w, h = rgba_img.size
    if bg_type == "checker":
        bg = make_checkerboard(w, h)
    elif bg_type == "black":
        bg = Image.new("RGB", (w, h), (0, 0, 0))
    elif bg_type == "tone":
        bg = make_screentone(w, h)
    else:
        bg = Image.new("RGB", (w, h), (255, 255, 255))
    
    shifted = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shifted.paste(rgba_img, (dx, dy))
    
    comp = bg.copy()
    comp.paste(shifted, (0, 0), mask=shifted.split()[3])
    return comp

def run_anime_seg_inference(img_pil):
    orig_w, orig_h = img_pil.size
    target_size = (1024, 1024)
    thumb = img_pil.copy()
    thumb.thumbnail(target_size, Image.Resampling.BILINEAR)
    tw, th = thumb.size
    dw = (1024 - tw) // 2
    dh = (1024 - th) // 2
    
    canvas = Image.new("RGB", target_size, (0, 0, 0))
    canvas.paste(thumb, (dw, dh))
    
    img_data = (np.array(canvas, dtype=np.float32) / 255.0).transpose((2, 0, 1))
    img_data = np.expand_dims(img_data, axis=0)
    
    out = anime_sess.run([anime_out], {anime_in: img_data})
    raw_mask = out[0][0, 0]
    cropped = raw_mask[dh:dh+th, dw:dw+tw]
    resized = cv2.resize(cropped, (orig_w, orig_h), interpolation=cv2.INTER_LINEAR)
    mask_uint8 = (np.clip(resized, 0.0, 1.0) * 255.0).astype(np.uint8)
    return mask_uint8

audit_records = []

# Process specific targeted panels, both at full resolution and 1024px
print("\n==========================================")
print("Executing Additional Audit on Original Full Resolution...")
print("==========================================")

for item in manifest:
    img_id = item["id"]
    src_rel = item["source"]
    orig_full_img = Image.open(src_rel).convert("RGB")
    fw, fh = orig_full_img.size
    img_cv_full = cv2.imread(src_rel)
    
    print(f"\nProcessing {img_id} (Full Res: {fw}x{fh})...")
    item_out_dir = AUDIT_OUT_DIR / img_id
    item_out_dir.mkdir(parents=True, exist_ok=True)
    
    # 1. Full-res Anime Seg
    anime_mask_full = run_anime_seg_inference(orig_full_img)
    Image.fromarray(anime_mask_full).save(str(item_out_dir / "anime_seg_full_mask.png"))
    
    # 2. YOLO boxes on full-res
    yolo_res = yolo_model(img_cv_full, verbose=False, classes=[0])
    boxes = []
    if len(yolo_res) > 0 and yolo_res[0].boxes is not None:
        for b in yolo_res[0].boxes.xyxy.cpu().numpy():
            boxes.append([float(v) for v in b])
            
    if not boxes:
        boxes = [[float(fw * 0.1), float(fh * 0.1), float(fw * 0.9), float(fh * 0.9)]]
        
    # Sort boxes by area descending
    boxes = sorted(boxes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]), reverse=True)
    
    # Evaluate individual person masks and Hybrid synthesis variants
    person_results = []
    
    for p_idx, p_box in enumerate(boxes[:2]): # Top 2 characters
        label = f"person_{chr(ord('a') + p_idx)}"
        # SAM predict for this specific person
        preds = sam_base.predict(img_cv_full, bboxes=[p_box], device=device, verbose=False)
        if preds and preds[0].masks is not None and len(preds[0].masks.data) > 0:
            m_sam_raw = preds[0].masks.data[0].cpu().numpy() > 0.5
            sam_mask_full = cv2.resize((m_sam_raw.astype(np.uint8)*255), (fw, fh), interpolation=cv2.INTER_NEAREST)
        else:
            sam_mask_full = np.zeros((fh, fw), dtype=np.uint8)
            
        Image.fromarray(sam_mask_full).save(str(item_out_dir / f"{label}_sam_mask.png"))
        
        # Test 3 Hybrid combination variants to investigate hair loss conditions:
        # Variant 1: Dilation 15px (Current)
        k15 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
        sam_dil15 = cv2.dilate(sam_mask_full, k15)
        hybrid_v1 = np.bitwise_and(anime_mask_full, sam_dil15)
        
        # Variant 2: Dilation 45px (Wider hair tolerance)
        k45 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (45, 45))
        sam_dil45 = cv2.dilate(sam_mask_full, k45)
        hybrid_v2 = np.bitwise_and(anime_mask_full, sam_dil45)
        
        # Variant 3: Bbox crop inference (Independent from SAM mask shape)
        # Bbox expanded by 30px
        bx1 = max(0, int(p_box[0] - 30))
        by1 = max(0, int(p_box[1] - 30))
        bx2 = min(fw, int(p_box[2] + 30))
        by2 = min(fh, int(p_box[3] + 30))
        bbox_gate = np.zeros((fh, fw), dtype=np.uint8)
        bbox_gate[by1:by2, bx1:bx2] = 255
        hybrid_v3 = np.bitwise_and(anime_mask_full, bbox_gate)
        
        # Save Hybrid V1 (Primary)
        rgba_full = np.dstack((np.array(orig_full_img), hybrid_v1))
        rgba_img = Image.fromarray(rgba_full, mode="RGBA")
        rgba_img.save(str(item_out_dir / f"{label}_hybrid_v1_rgba.png"))
        Image.fromarray(hybrid_v1).save(str(item_out_dir / f"{label}_hybrid_v1_mask.png"))
        
        # Save Variant comparisons
        Image.fromarray(hybrid_v2).save(str(item_out_dir / f"{label}_hybrid_v2_dil45_mask.png"))
        Image.fromarray(hybrid_v3).save(str(item_out_dir / f"{label}_hybrid_v3_bbox_mask.png"))
        
        # Generate 10px shifted composites at full resolution
        shift_white = create_shift_composite(rgba_img, dx=10, dy=10, bg_type="white")
        shift_black = create_shift_composite(rgba_img, dx=10, dy=10, bg_type="black")
        shift_tone = create_shift_composite(rgba_img, dx=10, dy=10, bg_type="tone")
        shift_check = create_shift_composite(rgba_img, dx=10, dy=10, bg_type="checker")
        
        shift_white.save(str(item_out_dir / f"{label}_shift10_full_white.png"))
        shift_black.save(str(item_out_dir / f"{label}_shift10_full_black.png"))
        shift_tone.save(str(item_out_dir / f"{label}_shift10_full_tone.png"))
        shift_check.save(str(item_out_dir / f"{label}_shift10_full_check.png"))
        
        # Analyze hair tip differences: count pixels in Anime Seg missed by Hybrid V1
        hair_diff = np.bitwise_and(anime_mask_full > 127, hybrid_v1 <= 127)
        # Only in the vicinity of the person Bbox
        hair_diff_in_roi = np.bitwise_and(hair_diff, bbox_gate > 0)
        missed_pixels = int(np.count_nonzero(hair_diff_in_roi))
        
        person_results.append({
            "label": label,
            "bbox": [round(v, 1) for v in p_box],
            "foreground_pixels": int(np.count_nonzero(hybrid_v1 > 127)),
            "missed_anime_pixels_v1": missed_pixels,
            "missed_ratio_pct": round(missed_pixels / max(1, int(np.count_nonzero(anime_mask_full > 127))) * 100, 2),
            "paths": {
                "sam_mask": str(item_out_dir / f"{label}_sam_mask.png"),
                "hybrid_mask": str(item_out_dir / f"{label}_hybrid_v1_mask.png"),
                "hybrid_rgba": str(item_out_dir / f"{label}_hybrid_v1_rgba.png"),
                "shift_white": str(item_out_dir / f"{label}_shift10_full_white.png"),
                "shift_black": str(item_out_dir / f"{label}_shift10_full_black.png"),
                "shift_tone": str(item_out_dir / f"{label}_shift10_full_tone.png")
            }
        })
        
    audit_records.append({
        "id": img_id,
        "title": item["title"],
        "category": item["category"],
        "full_resolution": [fw, fh],
        "detected_persons": len(boxes),
        "person_details": person_results
    })
    print(f"  Completed audit for {img_id}: {len(person_results)} person(s) audited.")

out_audit_json = AUDIT_OUT_DIR / "audit_details.json"
with open(out_audit_json, "w", encoding="utf-8") as f:
    json.dump(audit_records, f, ensure_ascii=False, indent=2)

print(f"\nAudit completed! Summary saved to {out_audit_json}")
