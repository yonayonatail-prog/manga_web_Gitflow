#!/usr/bin/env python3
"""
prepare_grid.py — 漫画ページ画像に薄い10%正規化グリッド(0.0〜1.0)を重ねた確認用画像を生成する。

元画像は一切上書きしない。Gemini チャット等でコマ比率(rect_ratio)や
フキダシ比率(balloon_ratio)を安定して読み取るための任意補助ツール。
"""
import argparse
import os
import sys

import cv2
import numpy as np


def imread_unicode(path):
    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def imwrite_unicode(path, img):
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if ok:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        buf.tofile(path)
    return ok


def draw_normalized_grid(img, step=0.1, alpha=0.25):
    h, w = img.shape[:2]
    overlay = img.copy()

    for i in range(1, int(round(1.0 / step))):
        frac = round(i * step, 2)
        is_half = abs(frac - 0.5) < 1e-6
        color = (220, 90, 40) if is_half else (210, 140, 80)
        thickness = 2 if is_half else 1

        px = int(round(w * frac))
        py = int(round(h * frac))
        cv2.line(overlay, (px, 0), (px, h), color, thickness)
        cv2.line(overlay, (0, py), (w, py), color, thickness)

        label = f"{frac:.1f}"
        cv2.putText(overlay, label, (px + 2, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.38, color, 1, cv2.LINE_AA)
        cv2.putText(overlay, label, (3, py - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.38, color, 1, cv2.LINE_AA)

    return cv2.addWeighted(overlay, alpha, img, 1.0 - alpha, 0)


def main():
    ap = argparse.ArgumentParser(description="10%正規化グリッドを重ねたVL入力補助画像を出力")
    ap.add_argument("images", nargs="+", help="入力ページ画像")
    ap.add_argument("--out-dir", required=True, help="グリッド付き画像の出力ディレクトリ")
    ap.add_argument("--alpha", type=float, default=0.35, help="グリッドの不透明度 (0.1〜0.6)")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    for path in args.images:
        img = imread_unicode(path)
        if img is None:
            print(f"cannot read image: {path}", file=sys.stderr)
            sys.exit(1)
        gridded = draw_normalized_grid(img, alpha=max(0.05, min(0.8, args.alpha)))
        base = os.path.splitext(os.path.basename(path))[0] + "_grid.png"
        out_path = os.path.join(args.out_dir, base)
        if not imwrite_unicode(out_path, gridded):
            print(f"failed to write: {out_path}", file=sys.stderr)
            sys.exit(1)
        print(out_path)


if __name__ == "__main__":
    main()
