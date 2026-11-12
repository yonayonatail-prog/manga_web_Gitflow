#!/usr/bin/env python3
"""Compose the generated character-sheet parts into one sheet with Pillow.

This is deterministic layout only: it never redraws anything. The parts are the
approved artwork, so the sheet is just those pixels scaled and aligned.

Usage:
  python skills/manga-character-sheet/tools/compose_sheet.py --char-dir build/characters/blackdress
  python skills/manga-character-sheet/tools/compose_sheet.py --char-dir ... --labels --out sheet_py.png
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
PROMPTS = HERE.parent / "prompts"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def load_manifest(char_dir: Path) -> dict:
    local = char_dir / "manifest.json"
    if local.exists():
        return json.loads(local.read_text(encoding="utf-8"))
    return json.loads((PROMPTS / "manifest.json").read_text(encoding="utf-8"))


def find_part(char_dir: Path, cut: dict) -> Path | None:
    if cut.get("image"):
        p = char_dir / cut["image"]
        if p.exists():
            return p
    cut_id = cut["id"]
    for ext in IMAGE_EXTS:
        p = char_dir / f"{cut_id}{ext}"
        if p.exists():
            return p
    return None


def trim(im: Image.Image, thr: int = 14) -> Image.Image:
    """Drop the flat white surround so the figure, not the canvas, sets the size."""
    if im.mode == "RGBA":
        bbox = im.getchannel("A").getbbox()
        return im.crop(bbox) if bbox else im
    gray = im.convert("L")
    ink = gray.point(lambda p: 255 if p < 255 - thr else 0)
    bbox = ink.getbbox()
    return im.crop(bbox) if bbox else im


def fit_height(im: Image.Image, height: int) -> Image.Image:
    w = max(1, round(im.width * height / im.height))
    return im.resize((w, height), Image.LANCZOS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--char-dir", required=True, type=Path)
    ap.add_argument("--out", default=Path("sheet_py.png"), type=Path)
    ap.add_argument("--full-height", type=int, default=1500)
    ap.add_argument("--expr-height", type=int, default=560)
    ap.add_argument("--gap", type=int, default=48)
    ap.add_argument("--margin", type=int, default=48)
    ap.add_argument("--labels", action="store_true", help="draw the cut id under each part")
    ap.add_argument("--bg", default="white")
    args = ap.parse_args()

    manifest = load_manifest(args.char_dir)
    cuts_all = list(manifest["cuts"])
    known_ids = {c["id"] for c in cuts_all}
    for extra_id in ("01b-front-quarter", "07-front-quarter", "04b-back-quarter", "08-back-quarter"):
        if extra_id not in known_ids:
            cuts_all.append({"id": extra_id, "role": "quarter"})

    full_roles = ["front", "left", "right", "back", "quarter", "prop"]
    expr_roles = ["expression"]

    def collect(roles):
        out = []
        for r in roles:
            cuts = [c for c in cuts_all if c.get("role") == r]
            for c in cuts:
                p = find_part(args.char_dir, c)
                if p:
                    out.append((c["id"], trim(Image.open(p).convert("RGB"))))
        return out

    fulls = collect(full_roles)
    exprs = collect(expr_roles)
    if not fulls:
        print(f"no full-body parts in {args.char_dir}")
        return 1

    fulls = [(i, fit_height(im, args.full_height)) for i, im in fulls]
    exprs = [(i, fit_height(im, args.expr_height)) for i, im in exprs]

    def row_width(items):
        return sum(im.width for _, im in items) + args.gap * max(0, len(items) - 1)

    label_h = 26 if args.labels else 0
    row1_w = row_width(fulls)
    row2_w = row_width(exprs)
    width = max(row1_w, row2_w) + args.margin * 2
    height = args.margin * 2 + args.full_height + label_h
    if exprs:
        height += args.gap + args.expr_height + label_h

    canvas = Image.new("RGB", (width, height), args.bg)
    draw = ImageDraw.Draw(canvas)

    def place(items, top, total_w):
        x = (width - total_w) // 2
        for cut_id, im in items:
            canvas.paste(im, (x, top))
            if args.labels:
                draw.text((x + 4, top + im.height + 4), cut_id, fill="black")
            x += im.width + args.gap

    place(fulls, args.margin, row1_w)
    if exprs:
        place(exprs, args.margin + args.full_height + label_h + args.gap, row2_w)

    out = args.out if args.out.is_absolute() else (args.char_dir / args.out)
    canvas.save(out, "PNG")
    print(f"{len(fulls)} full-body + {len(exprs)} expression -> {out} ({canvas.width}x{canvas.height})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
