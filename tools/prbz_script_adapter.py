#!/usr/bin/env python3
"""Read-only MangaGitFlow script -> previs manifest adapter (no canonical schema changes)."""
import argparse
import json
from pathlib import Path
import sys

from prbz_manager import validate, write_json


def extract(script, config):
    if not isinstance(script, dict) or not isinstance(config, dict) or not isinstance(script.get("pages"), list):
        raise ValueError("script/config must be objects; script.pages must be an array")
    definitions = script.get("characters", [])
    if not isinstance(definitions, list) or not all(isinstance(c, dict) and c.get("id") and c.get("name")
                                                   for c in definitions):
        raise ValueError("script.characters must define id/name")
    characters = {c["id"]: c for c in definitions}
    if len(characters) != len(definitions):
        raise ValueError("duplicate character ID")
    colors = config.get("colors", {})
    overrides = config.get("panels", {})
    if not isinstance(colors, dict) or not isinstance(overrides, dict):
        raise ValueError("config colors/panels must be objects")
    items = []
    for page_number, page in enumerate(script["pages"], 1):
        for panel_number, panel in enumerate(page["panels"], 1):
            pid = f"p{page_number:03}_{panel_number:02}"
            override = overrides.get(pid, {})
            if not isinstance(override, dict):
                raise ValueError(f"{pid}: override must be an object")
            visual = panel.get("visual", {})
            ids = override.get("character_ids")
            if ids is None:
                # Only visual/layer declarations imply presence. Dialogue speakers may be off-screen.
                ids = [layer["character_id"] for layer in panel.get("layers", [])
                       if layer.get("type") == "character" and layer.get("character_id")]
                if visual.get("character"):
                    ids.insert(0, visual["character"])
            if not isinstance(ids, list) or not all(isinstance(cid, str) for cid in ids):
                raise ValueError(f"{pid}: character_ids must be an array of IDs")
            cast = []
            for cid in dict.fromkeys(ids):
                if cid not in characters or cid not in colors:
                    raise ValueError(f"{pid}: missing character definition/color: {cid}")
                cast.append({"id": cid, "name": characters[cid]["name"], "color": colors[cid]})
            if not cast:
                raise ValueError(f"{pid}: no explicit visible characters; set panels.{pid}.character_ids")
            item = {"panel_id": pid, "work": script.get("title", ""), "title": panel.get("title", ""),
                    "intent": panel.get("direction", ""), "composition": visual.get("shot", ""),
                    "acting": " / ".join(str(visual[k]) for k in ("pose", "expression") if visual.get(k)),
                    "lighting": "", "notes": panel.get("direction_note", ""), "characters": cast,
                    "source_ref": {"page_id": page.get("id"), "panel_id": panel.get("id"),
                                   "page_number": page_number, "panel_number": panel_number}}
            # Explicit mapping supplies information that cannot be inferred deterministically.
            for key in ("work", "title", "intent", "composition", "acting", "lighting", "notes",
                        "canvas", "start", "due"):
                if key in override:
                    item[key] = override[key]
            validate(item)
            items.append(item)
    unknown = set(overrides) - {i["panel_id"] for i in items}
    if unknown:
        raise ValueError(f"unknown panel overrides: {sorted(unknown)}")
    return {"panels": items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--script", required=True)
    parser.add_argument("--config", required=True, help="JSON colors map and optional panels overrides")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        output = Path(args.output)
        canonical = Path(__file__).resolve().parents[1] / "master" / "script.json"
        if output.resolve() in {Path(args.script).resolve(), Path(args.config).resolve(), canonical.resolve()}:
            raise ValueError("output must differ from script/config")
        manifest = extract(json.loads(Path(args.script).read_text(encoding="utf-8")),
                           json.loads(Path(args.config).read_text(encoding="utf-8")))
        write_json(output, manifest)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
