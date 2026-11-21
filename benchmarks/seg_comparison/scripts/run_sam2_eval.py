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

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_DIR = BASE_DIR / "inputs"
MANIFEST_PATH = INPUT_DIR / "manifest.json"

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

def get_vram_usage():
    try:
        import subprocess
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,nounits,noheader"],
            text=True
        )
        return int(out.strip().split("\n")[0])
    except Exception:
        return 0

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

# Detect person bounding boxes using YOLO11n
print("Detecting person bounding boxes using YOLO11n...")
yolo_model = YOLO("yolo11n.pt")
yolo_bboxes = {}

for item in manifest:
    img_id = item["id"]
    in_path = item["input_path"]
    img = cv2.imread(in_path)
    h, w = img.shape[:2]
    
    # Run YOLO detection for persons (class 0)
    yolo_res = yolo_model(img, verbose=False, classes=[0])
    boxes = []
    if len(yolo_res) > 0 and yolo_res[0].boxes is not None:
        for b in yolo_res[0].boxes.xyxy.cpu().numpy():
            boxes.append([float(v) for v in b])
    
    # Fallback if no person detected by generic YOLO on manga ink art
    if not boxes:
        # Default center-wide box (10% to 90%)
        boxes = [[float(w * 0.10), float(h * 0.10), float(w * 0.90), float(h * 0.90)]]
    
    yolo_bboxes[img_id] = boxes
    print(f"  {img_id}: found {len(boxes)} person box(es)")

def run_evaluation(model_name, model_path, output_dir_name, license_str):
    out_dir = BASE_DIR / "outputs" / output_dir_name
    out_dir.mkdir(parents=True, exist_ok=True)
    
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"\n==========================================")
    print(f"Evaluating {model_name} on {device}...")
    print(f"==========================================")
    
    base_vram = get_vram_usage()
    print(f"Base VRAM: {base_vram} MB")
    
    t_load = time.perf_counter()
    sam_model = SAM(str(model_path))
    load_time = time.perf_counter() - t_load
    print(f"Model loaded in {load_time:.3f}s")
    
    results = {
        "model_id": output_dir_name,
        "model_name": model_name,
        "device": device,
        "load_time_sec": round(load_time, 3),
        "license": license_str,
        "items": []
    }
    
    max_vram_seen = base_vram
    
    for idx, item in enumerate(manifest):
        img_id = item["id"]
        in_path = item["input_path"]
        
        orig_img = Image.open(in_path).convert("RGB")
        orig_w, orig_h = orig_img.size
        img_cv = cv2.imread(in_path)
        
        boxes = yolo_bboxes.get(img_id, [])
        # Primary bbox is largest box
        primary_box = sorted(boxes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]), reverse=True)[0]
        
        # Timing (3 runs average)
        times = []
        for run_idx in range(3):
            torch.cuda.empty_cache() if torch.cuda.is_available() else None
            t0 = time.perf_counter()
            preds = sam_model.predict(
                img_cv,
                bboxes=[primary_box],
                device=device,
                verbose=False
            )
            times.append((time.perf_counter() - t0) * 1000.0)
        
        infer_time_ms = float(np.mean(times))
        vram_now = get_vram_usage()
        if vram_now > max_vram_seen:
            max_vram_seen = vram_now
            
        # Postprocess primary mask
        if preds and preds[0].masks is not None and len(preds[0].masks.data) > 0:
            masks_data = preds[0].masks.data.cpu().numpy()
            if masks_data.shape[0] > 1:
                combined = np.any(masks_data > 0.5, axis=0)
            else:
                combined = masks_data[0] > 0.5
            mask_uint8 = cv2.resize((combined.astype(np.uint8) * 255), (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)
        else:
            mask_uint8 = np.zeros((orig_h, orig_w), dtype=np.uint8)
            
        # Create RGBA
        orig_np = np.array(orig_img)
        rgba_np = np.dstack((orig_np, mask_uint8))
        rgba_img = Image.fromarray(rgba_np, mode="RGBA")
        mask_img = Image.fromarray(mask_uint8, mode="L")
        
        # Save standard files
        rgba_path = out_dir / f"{img_id}_rgba.png"
        mask_path = out_dir / f"{img_id}_mask.png"
        rgba_img.save(str(rgba_path), format="PNG")
        mask_img.save(str(mask_path), format="PNG")
        
        # 10px shifted composites
        shift_white = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(255, 255, 255))
        shift_black = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(0, 0, 0))
        shift_gray = create_shift_composite(rgba_img, dx=10, dy=10, bg_color=(128, 128, 128))
        shift_check = create_shift_composite(rgba_img, dx=10, dy=10, bg_color="checker")
        
        shift_white_path = out_dir / f"{img_id}_shift10_white.png"
        shift_black_path = out_dir / f"{img_id}_shift10_black.png"
        shift_gray_path = out_dir / f"{img_id}_shift10_gray.png"
        shift_check_path = out_dir / f"{img_id}_shift10_check.png"
        shift_white.save(str(shift_white_path), format="PNG")
        shift_black.save(str(shift_black_path), format="PNG")
        shift_gray.save(str(shift_gray_path), format="PNG")
        shift_check.save(str(shift_check_path), format="PNG")
        
        fg_ratio = float(np.count_nonzero(mask_uint8 > 127)) / mask_uint8.size
        
        # Multi-person individual segmentation check: if multiple boxes exist, test separating box 0 vs box 1
        multi_sep_success = None
        if len(boxes) > 1 and item["category"] in ("multi_person", "overlap_characters", "overlap_prop"):
            box_a = boxes[0]
            box_b = boxes[1]
            p_a = sam_model.predict(img_cv, bboxes=[box_a], device=device, verbose=False)
            p_b = sam_model.predict(img_cv, bboxes=[box_b], device=device, verbose=False)
            if p_a and p_b and p_a[0].masks is not None and p_b[0].masks is not None:
                m_a = p_a[0].masks.data[0].cpu().numpy() > 0.5
                m_b = p_b[0].masks.data[0].cpu().numpy() > 0.5
                iou = float(np.logical_and(m_a, m_b).sum()) / max(1, float(np.logical_or(m_a, m_b).sum()))
                multi_sep_success = (iou < 0.6) # Successfully separated if masks are largely distinct
                
                # Save individual person masks for comparison
                ma_uint8 = cv2.resize((m_a.astype(np.uint8)*255), (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)
                mb_uint8 = cv2.resize((m_b.astype(np.uint8)*255), (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)
                Image.fromarray(ma_uint8).save(str(out_dir / f"{img_id}_person_a_mask.png"))
                Image.fromarray(mb_uint8).save(str(out_dir / f"{img_id}_person_b_mask.png"))
        
        res_entry = {
            "id": img_id,
            "category": item["category"],
            "title": item["title"],
            "challenge": item["challenge"],
            "size": [orig_w, orig_h],
            "inference_time_ms": round(infer_time_ms, 2),
            "vram_mb": vram_now,
            "vram_delta_mb": vram_now - base_vram,
            "foreground_ratio": round(fg_ratio, 4),
            "multi_person_separated": multi_sep_success,
            "detected_boxes": len(boxes),
            "rgba_path": str(rgba_path),
            "mask_path": str(mask_path),
            "shift10_white_path": str(shift_white_path),
            "shift10_black_path": str(shift_black_path),
            "shift10_gray_path": str(shift_gray_path),
            "shift10_check_path": str(shift_check_path)
        }
        results["items"].append(res_entry)
        print(f"[{idx+1}/10] {img_id:25s}: {infer_time_ms:6.2f} ms | VRAM: {vram_now} MB | MultiSep: {multi_sep_success}")
        
    results["max_vram_mb"] = max_vram_seen
    results["max_vram_delta_mb"] = max_vram_seen - base_vram
    
    out_json = out_dir / "results.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Results saved to {out_json}")
    return results

if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "all"
    if target in ("tiny", "all"):
        run_evaluation("SAM 2.1 Tiny (Current)", "sam2.1_t.pt", "sam2_tiny", "Apache-2.0")
    if target in ("base_plus", "all"):
        run_evaluation("SAM 2.1 Base+", "benchmarks/models/sam2.1_b.pt", "sam2_base_plus", "Apache-2.0")
