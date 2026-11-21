"""Utilities for 3D previs + hand-drawn sketch compositing, character mask cutout, and camera provenance."""
import argparse
import json
from pathlib import Path


def composite_underlay_and_sketch(underlay_path, sketch_path, out_path, underlay_opacity=1.0):
    """Alpha-composite a transparent hand-drawn sketch PNG over a 3D previs underlay without altering sources."""
    from PIL import Image

    underlay = Image.open(underlay_path).convert('RGBA')
    sketch = Image.open(sketch_path).convert('RGBA')

    opacity = max(0.0, min(1.0, float(underlay_opacity)))
    if opacity < 1.0:
        r, g, b, a = underlay.split()
        a = a.point(lambda px: int(round(px * opacity)))
        underlay = Image.merge('RGBA', (r, g, b, a))

    u_w, u_h = underlay.size
    s_w, s_h = sketch.size
    if abs((u_w / max(1, u_h)) - (s_w / max(1, s_h))) <= 1e-3:
        if sketch.size != underlay.size:
            sketch = sketch.resize(underlay.size, Image.Resampling.LANCZOS)
        base = Image.new('RGBA', underlay.size, (255, 255, 255, 255))
        combined = Image.alpha_composite(base, underlay)
        combined = Image.alpha_composite(combined, sketch)
    else:
        # Preserve the editor's object-fit: contain alignment when underlay and sketch aspects differ.
        scale = max(1.0, u_w / max(1, s_w), u_h / max(1, s_h))
        canvas_size = (max(1, int(round(s_w * scale))), max(1, int(round(s_h * scale))))
        if sketch.size != canvas_size:
            sketch = sketch.resize(canvas_size, Image.Resampling.LANCZOS)
        fit = min(canvas_size[0] / max(1, u_w), canvas_size[1] / max(1, u_h))
        fit_size = (max(1, int(round(u_w * fit))), max(1, int(round(u_h * fit))))
        underlay_fit = underlay.resize(fit_size, Image.Resampling.LANCZOS) if underlay.size != fit_size else underlay
        offset = ((canvas_size[0] - fit_size[0]) // 2, (canvas_size[1] - fit_size[1]) // 2)
        underlay_layer = Image.new('RGBA', canvas_size, (0, 0, 0, 0))
        underlay_layer.paste(underlay_fit, offset)
        base = Image.new('RGBA', canvas_size, (255, 255, 255, 255))
        combined = Image.alpha_composite(base, underlay_layer)
        combined = Image.alpha_composite(combined, sketch)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    combined.save(out, 'PNG')
    return {'out': str(out), 'width': combined.width, 'height': combined.height}


def apply_character_mask_to_candidate(candidate_path, mask_path, out_path, invert=False, feather=0):
    """Mask a generated character image with a Blender occlusion mask using Pillow RGBA alpha without cv2."""
    import numpy as np
    from PIL import Image, ImageFilter

    img = Image.open(candidate_path).convert('RGBA')
    mask_raw = Image.open(mask_path)
    if mask_raw.mode in ('RGBA', 'LA'):
        mask_alpha = np.array(mask_raw.getchannel('A'))
        if int(mask_alpha.min()) == 255:
            mask_l = mask_raw.convert('L')
        else:
            mask_l = Image.fromarray(mask_alpha, mode='L')
    else:
        mask_l = mask_raw.convert('L')

    if mask_l.size != img.size:
        mask_l = mask_l.resize(img.size, Image.Resampling.BILINEAR)

    mask_np = np.where(np.array(mask_l) > 127, 255, 0).astype(np.uint8)
    if invert:
        mask_np = 255 - mask_np
    mask_img = Image.fromarray(mask_np, mode='L')
    if int(feather) > 0:
        mask_img = mask_img.filter(ImageFilter.GaussianBlur(radius=int(feather)))

    r, g, b, img_alpha = img.split()
    combined_alpha = np.minimum(np.array(img_alpha), np.array(mask_img)).astype(np.uint8)
    result = Image.merge('RGBA', (r, g, b, Image.fromarray(combined_alpha, mode='L')))

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    result.save(out, 'PNG')
    return {'out': str(out), 'width': result.width, 'height': result.height}


def extract_camera_summary(scene_file_path):
    """Extract lightweight camera & scene metadata from a serialized Blender pose_scene.json."""
    if not scene_file_path:
        return None
    p = Path(scene_file_path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return None
    cam = data.get('camera') if isinstance(data, dict) else None
    summary = {
        'frame': data.get('frame'),
        'render_resolution': data.get('render_resolution'),
    }
    if isinstance(cam, dict):
        summary['camera'] = {
            'name': cam.get('name'),
            'focal_length': cam.get('focal_length'),
            'location': cam.get('location'),
            'rotation_euler': cam.get('rotation_euler'),
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description='3D Previs & Sketch Layer helpers')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_comp = sub.add_parser('composite')
    p_comp.add_argument('--underlay', required=True)
    p_comp.add_argument('--sketch', required=True)
    p_comp.add_argument('--out', required=True)
    p_comp.add_argument('--underlay-opacity', type=float, default=1.0)

    p_mask = sub.add_parser('mask-cutout')
    p_mask.add_argument('--candidate', required=True)
    p_mask.add_argument('--mask', required=True)
    p_mask.add_argument('--out', required=True)
    p_mask.add_argument('--invert', action='store_true')
    p_mask.add_argument('--feather', type=int, default=0)

    args = parser.parse_args()
    if args.cmd == 'composite':
        res = composite_underlay_and_sketch(args.underlay, args.sketch, args.out, args.underlay_opacity)
        print(json.dumps(res, ensure_ascii=False))
    elif args.cmd == 'mask-cutout':
        res = apply_character_mask_to_candidate(args.candidate, args.mask, args.out, args.invert, args.feather)
        print(json.dumps(res, ensure_ascii=False))


if __name__ == '__main__':
    main()
