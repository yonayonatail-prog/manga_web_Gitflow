#!/usr/bin/env python3
"""Sanity-check the generated parts: is every cut the same character?

The runner can save the wrong picture (Gemini keeps earlier turns in the DOM, and a
blob: salvage grabs whatever the tab shows). A wrong character is usually obvious only
to a human, but the *composition* is not: expression cuts share one framing, so an
intruder stands out as a low-correlation outlier.

Usage:
  python skills/manga-character-sheet/tools/check_parts.py --char-dir build/characters/numata
  python skills/manga-character-sheet/tools/check_parts.py --char-dir ... --expr-min 0.80
"""
from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path

from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
PROMPTS = HERE.parent / "prompts"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def load_roles() -> dict[str, str]:
    manifest = json.loads((PROMPTS / "manifest.json").read_text(encoding="utf-8"))
    return {c["id"]: c["role"] for c in manifest["cuts"]}


def find_part(char_dir: Path, cut_id: str) -> Path | None:
    for ext in IMAGE_EXTS:
        p = char_dir / f"{cut_id}{ext}"
        if p.exists():
            return p
    return None


def vector(path: Path, size: int = 48) -> list[float]:
    im = ImageOps.fit(Image.open(path).convert("L"), (size, size))
    px = list(im.getdata())
    mean = sum(px) / len(px)
    v = [p - mean for p in px]
    norm = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / norm for x in v]


def corr(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--char-dir", required=True, type=Path)
    ap.add_argument("--expr-min", type=float, default=0.80,
                    help="an expression cut whose best match is below this is suspect")
    ap.add_argument("--full-min", type=float, default=0.50,
                    help="same, for full-body cuts (views differ a lot, keep it low)")
    ap.add_argument("--aspect-tol", type=float, default=0.20,
                    help="allowed deviation from the expected aspect (1:1 expression, 2:3 full)")
    args = ap.parse_args()

    roles = load_roles()
    parts = {}
    for cut_id, role in roles.items():
        p = find_part(args.char_dir, cut_id)
        if p:
            parts[cut_id] = (role, p)

    if len(parts) < 2:
        print("need at least two parts to compare")
        return 1

    vecs = {cid: vector(p) for cid, (_, p) in parts.items()}
    suspects = []
    for cid, (role, p) in sorted(parts.items()):
        others = [(o, corr(vecs[cid], vecs[o])) for o in vecs if o != cid]
        best_id, best = max(others, key=lambda t: t[1])
        floor = args.expr_min if role == "expression" else args.full_min
        # Aspect is a separate, hard signal: Gemini sometimes returns a tall full-body
        # when the cut asked for a 1:1 bust-up (numata 05e came back 1312x3200).
        with Image.open(p) as im:
            aspect = im.width / im.height
        want = 1.0 if role == "expression" else 2 / 3
        notes = []
        if best < floor:
            notes.append("different character?")
        if abs(aspect - want) > args.aspect_tol:
            notes.append(f"aspect {aspect:.2f} != {want:.2f}")
        print(f"{cid:<22} {role:<11} {aspect:5.2f}  best {best:+.3f} vs {best_id:<22}"
              + (f"  <-- SUSPECT ({'; '.join(notes)})" if notes else ""))
        if notes:
            suspects.append(cid)

    if suspects:
        print("\nsuspects:", ", ".join(suspects))
        return 1
    print("\nall parts look like the same character")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
