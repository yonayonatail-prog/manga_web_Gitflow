#!/usr/bin/env python3
"""Turn generated character-sheet parts into a LoRA-ready dataset (NN.png + NN.txt).

Captions keep only the variable axes (angle / shot / expression / prop) and a fixed
style suffix; identity is left to the trigger word. This mirrors the two-layer rule
in .opencode/wiki/concepts/model-agnostic-prompt-grammar.md.

Usage:
  python skills/manga-character-sheet/tools/make_dataset.py --char-dir build/characters/blackdress
  python skills/manga-character-sheet/tools/make_dataset.py --char-dir ... --trigger blackdress --out ...
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPTS = HERE.parent / "prompts"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def load_manifest() -> dict:
    return json.loads((PROMPTS / "manifest.json").read_text(encoding="utf-8"))


def find_part(char_dir: Path, cut_id: str) -> Path | None:
    for ext in IMAGE_EXTS:
        p = char_dir / f"{cut_id}{ext}"
        if p.exists():
            return p
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--char-dir", required=True, type=Path)
    ap.add_argument("--trigger", default=None, help="defaults to the manifest id")
    ap.add_argument("--out", default=None, type=Path, help="defaults to <char-dir>/dataset")
    ap.add_argument("--no-style-suffix", action="store_true")
    args = ap.parse_args()

    manifest = load_manifest()
    trigger = args.trigger or manifest["id"]
    out = args.out or (args.char_dir / "dataset")
    suffix = "" if args.no_style_suffix else manifest.get("styleSuffix", "")

    out.mkdir(parents=True, exist_ok=True)
    for old in out.iterdir():
        if old.suffix.lower() in IMAGE_EXTS or old.suffix == ".txt":
            old.unlink()

    rows = []
    for cut in manifest["cuts"]:
        src = find_part(args.char_dir, cut["id"])
        if not src:
            continue
        idx = len(rows) + 1
        dst = out / f"{idx:02d}{src.suffix.lower()}"
        shutil.copy2(src, dst)
        parts = [trigger, cut.get("caption", "")]
        if suffix:
            parts.append(suffix)
        caption = ", ".join(p for p in parts if p)
        (out / f"{idx:02d}.txt").write_text(caption, encoding="utf-8")
        rows.append({"file": dst.name, "caption": caption, "source": cut["id"]})

    if not rows:
        print(f"no parts found in {args.char_dir}")
        return 1

    (out / "dataset.json").write_text(
        json.dumps(
            {
                "trigger": trigger,
                "style_suffix": suffix,
                "count": len(rows),
                "items": rows,
                "notes": [
                    "captions describe only the variable axes; identity is carried by the trigger",
                    "expression parts share one framing and add little composition variety - prefer the angle parts",
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"{len(rows)} items -> {out}")
    for r in rows:
        print(f"  {r['file']:<10} {r['caption']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
