import os
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
import cv2
import torch
from ultralytics import SAM

BASE_DIR = Path(__file__).resolve().parent.parent
AUDIT_OUT_DIR = BASE_DIR / "outputs" / "additional_audit" / "deep_overlap"
AUDIT_OUT_DIR.mkdir(parents=True, exist_ok=True)

device = "cuda" if torch.cuda.is_available() else "cpu"
sam_base = SAM(str(BASE_DIR.parent / "models" / "sam2.1_b.pt"))

def make_checkerboard(width, height, block_size=20):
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
    elif bg_color == "black":
        bg = Image.new("RGB", (w, h), (0, 0, 0))
    else:
        bg = Image.new("RGB", (w, h), bg_color)
    shifted = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shifted.paste(rgba_img, (dx, dy))
    comp = bg.copy()
    comp.paste(shifted, (0, 0), mask=shifted.split()[3])
    return comp

# 1. Panel 08: Overlap carry (ep01_p012_05.jpg)
# Size: 1200 x 896
# Prompting Mio (unconscious, held in arms) vs Emi (standing/holding)
img_p08_path = "examples/psd/ep1/ep01_p012_05.jpg"
img_p08 = cv2.imread(img_p08_path)
h8, w8 = img_p08.shape[:2]
pil_p08 = Image.open(img_p08_path).convert("RGB")

# Prompt for Mio (lying horizontally, lower/middle)
# Bbox approximately covering Mio: [150, 350, 950, 750]
bbox_mio = [150, 350, 950, 750]
# Prompt for Emi (standing vertically, upper body: [350, 100, 850, 800])
bbox_emi = [350, 100, 850, 800]

print("Predicting Panel 08: Emi vs Mio individual masks...")
res_mio = sam_base.predict(img_p08, bboxes=[bbox_mio], device=device, verbose=False)
res_emi = sam_base.predict(img_p08, bboxes=[bbox_emi], device=device, verbose=False)

mask_mio = cv2.resize((res_mio[0].masks.data[0].cpu().numpy().astype(np.uint8)*255), (w8, h8), interpolation=cv2.INTER_NEAREST)
mask_emi = cv2.resize((res_emi[0].masks.data[0].cpu().numpy().astype(np.uint8)*255), (w8, h8), interpolation=cv2.INTER_NEAREST)

# Check overlap/occlusion
overlap_intersection = np.bitwise_and(mask_mio > 127, mask_emi > 127)
overlap_pixels = int(np.count_nonzero(overlap_intersection))
print(f"Panel 08: Mio mask {np.count_nonzero(mask_mio > 127)} px, Emi mask {np.count_nonzero(mask_emi > 127)} px, Overlap: {overlap_pixels} px")

# Save PNGs
rgba_mio = Image.fromarray(np.dstack((np.array(pil_p08), mask_mio)))
rgba_emi = Image.fromarray(np.dstack((np.array(pil_p08), mask_emi)))

rgba_mio.save(str(AUDIT_OUT_DIR / "panel_08_mio_only_rgba.png"))
rgba_emi.save(str(AUDIT_OUT_DIR / "panel_08_emi_only_rgba.png"))
Image.fromarray(mask_mio).save(str(AUDIT_OUT_DIR / "panel_08_mio_only_mask.png"))
Image.fromarray(mask_emi).save(str(AUDIT_OUT_DIR / "panel_08_emi_only_mask.png"))

# Create 10px shift on white and black
create_shift_composite(rgba_mio, 10, 10, "white").save(str(AUDIT_OUT_DIR / "panel_08_mio_shift10_white.png"))
create_shift_composite(rgba_mio, 10, 10, "black").save(str(AUDIT_OUT_DIR / "panel_08_mio_shift10_black.png"))
create_shift_composite(rgba_emi, 10, 10, "white").save(str(AUDIT_OUT_DIR / "panel_08_emi_shift10_white.png"))
create_shift_composite(rgba_emi, 10, 10, "black").save(str(AUDIT_OUT_DIR / "panel_08_emi_shift10_black.png"))

# 2. Panel 07: Overlap Scissors (ep01_p008_03.jpg)
# Size: 2528 x 1696
img_p07_path = "examples/psd/ep1/ep01_p008_03.jpg"
img_p07 = cv2.imread(img_p07_path)
h7, w7 = img_p07.shape[:2]
pil_p07 = Image.open(img_p07_path).convert("RGB")

# Prompt for Emi (left), Nagi (right), and Scissors specifically
# Emi is on left: [200, 200, 1400, 1600]
# Nagi neck on right: [1100, 300, 2400, 1600]
bbox_p07_emi = [200, 200, 1400, 1600]
bbox_p07_nagi = [1100, 300, 2400, 1600]

print("Predicting Panel 07: Emi vs Nagi with Scissors...")
res_p07_emi = sam_base.predict(img_p07, bboxes=[bbox_p07_emi], device=device, verbose=False)
res_p07_nagi = sam_base.predict(img_p07, bboxes=[bbox_p07_nagi], device=device, verbose=False)

m7_emi = cv2.resize((res_p07_emi[0].masks.data[0].cpu().numpy().astype(np.uint8)*255), (w7, h7), interpolation=cv2.INTER_NEAREST)
m7_nagi = cv2.resize((res_p07_nagi[0].masks.data[0].cpu().numpy().astype(np.uint8)*255), (w7, h7), interpolation=cv2.INTER_NEAREST)

rgba_p07_emi = Image.fromarray(np.dstack((np.array(pil_p07), m7_emi)))
rgba_p07_nagi = Image.fromarray(np.dstack((np.array(pil_p07), m7_nagi)))

rgba_p07_emi.save(str(AUDIT_OUT_DIR / "panel_07_emi_scissors_rgba.png"))
rgba_p07_nagi.save(str(AUDIT_OUT_DIR / "panel_07_nagi_neck_rgba.png"))
Image.fromarray(m7_emi).save(str(AUDIT_OUT_DIR / "panel_07_emi_scissors_mask.png"))
Image.fromarray(m7_nagi).save(str(AUDIT_OUT_DIR / "panel_07_nagi_neck_mask.png"))

create_shift_composite(rgba_p07_emi, 10, 10, "white").save(str(AUDIT_OUT_DIR / "panel_07_emi_shift10_white.png"))
create_shift_composite(rgba_p07_emi, 10, 10, "black").save(str(AUDIT_OUT_DIR / "panel_07_emi_shift10_black.png"))
create_shift_composite(rgba_p07_nagi, 10, 10, "white").save(str(AUDIT_OUT_DIR / "panel_07_nagi_shift10_white.png"))
create_shift_composite(rgba_p07_nagi, 10, 10, "black").save(str(AUDIT_OUT_DIR / "panel_07_nagi_shift10_black.png"))

print("Deep overlap analysis images saved!")
