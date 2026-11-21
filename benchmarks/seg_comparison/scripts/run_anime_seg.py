from pathlib import Path
import os
import time
import json
import numpy as np
from PIL import Image, ImageDraw
import cv2
import onnxruntime as ort

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_DIR = BASE_DIR / "inputs"
OUTPUT_DIR = BASE_DIR / "outputs" / "anime_seg"
MODEL_PATH = BASE_DIR.parent / "models" / "isnetis.onnx"
MANIFEST_PATH = INPUT_DIR / "manifest.json"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

# Initialize ONNX Runtime with DirectML (GPU)
options = ort.SessionOptions()
options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

providers = ['DmlExecutionProvider', 'CPUExecutionProvider']

print(f"Loading Anime Segmentation model from {MODEL_PATH}...")
load_start = time.perf_counter()
session = ort.InferenceSession(MODEL_PATH, options, providers=providers)
load_time = time.perf_counter() - load_start
print(f"Model loaded in {load_time:.3f}s. Active provider: {session.get_providers()[0]}")

input_name = session.get_inputs()[0].name
output_name = session.get_outputs()[0].name

results = {
    "model_id": "skytnt_anime_seg",
    "model_name": "SkyTNT Anime Segmentation (IS-Net)",
    "provider": session.get_providers()[0],
    "load_time_sec": load_time,
    "license": "MIT (Commercial Use Allowed)",
    "items": []
}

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
    
    # Shift RGBA
    shifted = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shifted.paste(rgba_img, (dx, dy))
    
    # Composite onto BG
    comp = bg.copy()
    comp.paste(shifted, (0, 0), mask=shifted.split()[3])
    return comp

base_vram = get_vram_usage()
print(f"Base VRAM: {base_vram} MB")

# Warmup
warmup_canvas = np.zeros((1, 3, 1024, 1024), dtype=np.float32)
_ = session.run([output_name], {input_name: warmup_canvas})

max_vram_seen = base_vram

for idx, item in enumerate(manifest):
    img_id = item["id"]
    in_path = item["input_path"]
    
    orig_img = Image.open(in_path).convert("RGB")
    orig_w, orig_h = orig_img.size
    
    # 1. Preprocess: letterbox/resize to 1024x1024
    target_size = (1024, 1024)
    img_thumb = orig_img.copy()
    img_thumb.thumbnail(target_size, Image.Resampling.BILINEAR)
    
    tw, th = img_thumb.size
    dw = (1024 - tw) // 2
    dh = (1024 - th) // 2
    
    canvas = Image.new("RGB", target_size, (0, 0, 0))
    canvas.paste(img_thumb, (dw, dh))
    
    img_data = np.array(canvas, dtype=np.float32) / 255.0
    img_data = img_data.transpose((2, 0, 1))
    img_data = np.expand_dims(img_data, axis=0)
    
    # 2. Inference & Timing (3 runs average for stability)
    times = []
    for _ in range(3):
        t0 = time.perf_counter()
        out = session.run([output_name], {input_name: img_data})
        times.append((time.perf_counter() - t0) * 1000.0)
    
    infer_time_ms = float(np.mean(times))
    vram_now = get_vram_usage()
    if vram_now > max_vram_seen:
        max_vram_seen = vram_now
    
    # 3. Postprocess
    raw_mask = out[0][0, 0]
    cropped_mask = raw_mask[dh:dh+th, dw:dw+tw]
    resized_mask = cv2.resize(cropped_mask, (orig_w, orig_h), interpolation=cv2.INTER_LINEAR)
    mask_norm = np.clip(resized_mask, 0.0, 1.0)
    mask_uint8 = (mask_norm * 255.0).astype(np.uint8)
    
    # Binarized mask for discrete checks
    binary_mask = np.where(mask_uint8 > 127, 255, 0).astype(np.uint8)
    
    # Create RGBA
    orig_np = np.array(orig_img)
    rgba_np = np.dstack((orig_np, mask_uint8))
    rgba_img = Image.fromarray(rgba_np, mode="RGBA")
    mask_img = Image.fromarray(mask_uint8, mode="L")
    
    # Save standard files
    rgba_path = OUTPUT_DIR / f"{img_id}_rgba.png"
    mask_path = OUTPUT_DIR / f"{img_id}_mask.png"
    rgba_img.save(str(rgba_path), format="PNG")
    mask_img.save(str(mask_path), format="PNG")
    
    # 4. Create 10px shifted composites on different backgrounds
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
    
    fg_ratio = float(np.count_nonzero(mask_uint8 > 127)) / mask_uint8.size
    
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
        "rgba_path": str(rgba_path),
        "mask_path": str(mask_path),
        "shift10_white_path": str(shift_white_path),
        "shift10_black_path": str(shift_black_path),
        "shift10_gray_path": str(shift_gray_path),
        "shift10_check_path": str(shift_check_path)
    }
    results["items"].append(res_entry)
    print(f"[{idx+1}/10] {img_id:25s}: {infer_time_ms:6.2f} ms | VRAM: {vram_now} MB")

results["max_vram_mb"] = max_vram_seen
results["max_vram_delta_mb"] = max_vram_seen - base_vram

out_json = OUTPUT_DIR / "results.json"
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)

print(f"\nCompleted! Max VRAM: {max_vram_seen} MB. Results saved to {out_json}")
