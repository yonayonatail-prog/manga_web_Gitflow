"""Deterministic reference copies for mobile previs. Originals remain untouched."""
import hashlib
import io
import json
import math
from pathlib import Path

from PIL import Image, ImageOps

from prbz_manager import atomic_write, event, json_bytes, safe_path, write_json

VERSION = 1
SIZE_ERROR = "canvas size mismatch:"


def policy(config):
    width, height = config.get("width", 512), config.get("height", 768)
    tolerance = config.get("max_aspect_delta", 0.01)
    if not all(type(n) is int and 1 <= n <= 4096 for n in (width, height)):
        raise ValueError("normalization width/height must be integers between 1 and 4096")
    if (not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool)
            or not math.isfinite(tolerance) or not 0 <= tolerance <= 0.05):
        raise ValueError("max_aspect_delta must be between 0 and 0.05")
    return {"version": VERSION, "canvas": [width, height], "max_aspect_delta": tolerance,
            "fit": "contain", "background": "white", "upscale": False,
            "orientation": "exif_transpose", "resample": "LANCZOS"}


def source_eligible(row):
    return (not row.get("missing") and not row.get("metadata_error")
            and row.get("inspection_status") in ("ready_for_generation", "invalid_assets")
            and all(error.startswith(SIZE_ERROR) for error in row.get("errors", []))
            and bool(row.get("required_files")))


def source_fingerprint(row):
    return hashlib.sha256(json_bytes({"status": row["inspection_status"], "errors": row.get("errors", []),
        "required": row["required_files"], "assets": {name: {
            "sha256": row["assets"].get(name, {}).get("sha256"),
            "references": row["assets"].get(name, {}).get("accepted_references", [])}
            for name in row["required_files"]}})).hexdigest()


def proof_matches(row, proof):
    """A cached normalization can never bypass new sync, missing, decode or conflict errors."""
    return (proof.get("status") == "ready" and source_eligible(row)
            and set(proof.get("assets", {})) == set(row["required_files"])
            and all(row["assets"].get(name, {}).get("accepted_references")
                    and row["assets"][name].get("sha256") == asset.get("source_sha256")
                    for name, asset in proof["assets"].items()))


def _cached(base, previous, key, sources, recipe):
    if (not previous or previous.get("key") != key or previous.get("status") != "ready"
            or previous.get("policy") != recipe or set(previous.get("assets", {})) != set(sources)):
        return False
    try:
        for name, source in sources.items():
            asset = previous["assets"][name]
            if asset.get("source_sha256") != source["sha256"] or asset.get("path") != f"{key}/{name}":
                return False
            path = safe_path(base, base / asset["path"])
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != asset["sha256"]:
                return False
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                if image.format != "PNG" or image.mode != "RGB" or list(image.size) != recipe["canvas"]:
                    return False
        return True
    except (OSError, ValueError, KeyError, SyntaxError):
        return False


def normalize_panel(root, row, item, config, previous=None):
    """Return a separate derived inspection record; raw inspection stays strict."""
    root, base = Path(root), Path(config["output_dir"])
    recipe = policy(config)
    blocked = {"version": VERSION, "status": "blocked", "canvas": recipe["canvas"],
               "alignment": "not_verified", "reasons": [], "assets": {},
               "source_fingerprint": source_fingerprint(row)}
    if not source_eligible(row):
        return {**blocked, "reasons": ["source must be complete, stable, decoded and conflict-free"]}
    sources, data = {}, {}
    for name in row["required_files"]:
        accepted = row["assets"][name]
        if not accepted.get("accepted_references") or not accepted.get("sha256"):
            return {**blocked, "reasons": [f"unaccepted source: {name}"]}
        relative = accepted["accepted_references"][0]
        raw = safe_path(root, root / relative).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != accepted["sha256"]:
            return {**blocked, "reasons": ["source changed after inspection; rescan"]}
        sources[name] = {"path": relative, "sha256": digest, "bytes": len(raw)}
        data[name] = raw
    key = hashlib.sha256(json_bytes({"policy": recipe, "sources": sources,
                                    "declared_canvas": item.get("canvas")})).hexdigest()
    if _cached(base, previous, key, sources, recipe):
        return previous
    headers = {}
    for name, raw in data.items():
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG" or getattr(image, "n_frames", 1) != 1:
                return {**blocked, "reasons": [f"expected static PNG: {name}"]}
            orientation = image.getexif().get(274, 1)
            dimensions = list(image.size)
            oriented = dimensions[::-1] if orientation in (5, 6, 7, 8) else dimensions
            headers[name] = {"source_dimensions": dimensions, "oriented_dimensions": oriented,
                             "exif_orientation": orientation}
    overall = headers[row["required_files"][0]]["oriented_dimensions"]
    aspect = overall[0] / overall[1]
    ratios = [size["oriented_dimensions"][0] / size["oriented_dimensions"][1] for size in headers.values()]
    delta = max(max(ratios) / min(ratios) - 1, 0)
    declared = item.get("canvas")
    if declared:
        expected = declared["width"] / declared["height"]
        delta = max(delta, max(aspect, expected) / min(aspect, expected) - 1)
    if delta > recipe["max_aspect_delta"]:
        return {**blocked, "status": "needs_review", "key": key, "aspect_delta": delta,
                "reasons": ["source aspect ratios differ; resize cannot establish common framing"]}
    width, height = recipe["canvas"]
    scale = min(width / overall[0], height / overall[1], 1.0)
    box = [max(1, round(overall[0] * scale)), max(1, round(overall[1] * scale))]
    # Use one shared content box, also when one mobile export is smaller than target.
    # Independent thumbnail-with-no-upscale would otherwise give different subject scales.
    limit = min(1.0, *(min(v["oriented_dimensions"][0] / box[0],
                          v["oriented_dimensions"][1] / box[1]) for v in headers.values()))
    box = [max(1, int(n * limit)) for n in box]
    assets = {}
    for name, raw in data.items():
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
        source_width, source_height = image.size
        factor = min(box[0] / source_width, box[1] / source_height, 1.0)
        size = (max(1, round(source_width * factor)), max(1, round(source_height * factor)))
        resized = image.resize(size, Image.Resampling.LANCZOS)
        offset = ((width - size[0]) // 2, (height - size[1]) // 2)
        canvas = Image.new("RGB", (width, height), "white")
        canvas.paste(resized, offset, resized.getchannel("A"))
        buffer = io.BytesIO()
        canvas.save(buffer, format="PNG")
        content = buffer.getvalue()
        relative = f"{key}/{name}"
        atomic_write(safe_path(base, base / relative), content)
        assets[name] = {"path": relative, "sha256": hashlib.sha256(content).hexdigest(),
                        "dimensions": [width, height], "bytes": len(content),
                        "source_path": sources[name]["path"], "source_sha256": sources[name]["sha256"],
                        "source_bytes": sources[name]["bytes"], **headers[name],
                        "transform": {"resized": list(size), "offset": list(offset),
                                      "scale_xy": [size[0] / source_width, size[1] / source_height]}}
    # A file changed during conversion is never accepted from a stale scan snapshot.
    for name, source in sources.items():
        if hashlib.sha256(safe_path(root, root / source["path"]).read_bytes()).hexdigest() != source["sha256"]:
            return {**blocked, "reasons": ["source changed during normalization; rescan"]}
    result = {"version": VERSION, "status": "ready", "key": key, "policy": recipe,
              "canvas": [width, height], "content_box": box, "aspect_delta": delta,
              "alignment": "not_verified", "notes": ["uniform scale and centered padding; no crop",
                  "same canvas does not prove same camera or composition"], "reasons": [], "assets": assets,
              "source_bytes": sum(a["source_bytes"] for a in assets.values()),
              "derived_bytes": sum(a["bytes"] for a in assets.values())}
    result["source_fingerprint"] = source_fingerprint(row)
    if limit < 1 or scale == 1:
        result["notes"].append("content size limited by smallest source; no detail invented by upscaling")
    write_json(safe_path(base, base / key / "manifest.json"), result)
    return result


def apply(root, state, config, now):
    for row in state["panels"]:
        previous = row.get("normalization")
        try:
            item = json.loads((Path(root) / row["panel_id"] / f'{row["panel_id"]}_meta.json').read_text(encoding="utf-8"))
            result = normalize_panel(root, row, item, config, previous)
        except (OSError, ValueError, KeyError, SyntaxError) as exc:
            result = {"version": VERSION, "status": "blocked", "alignment": "not_verified",
                      "assets": {}, "reasons": [str(exc)]}
        row["normalization"] = result
        row["generation_input_status"] = ("ready_for_generation" if result["status"] == "ready" else
                                           "invalid_assets" if row["inspection_status"] == "ready_for_generation" else
                                           row["inspection_status"])
        if result != previous:
            event(state, "reference_normalized", now, panel_id=row["panel_id"],
                  before=previous.get("status") if previous else None, after=result["status"],
                  key=result.get("key"), reasons=result.get("reasons", []))
