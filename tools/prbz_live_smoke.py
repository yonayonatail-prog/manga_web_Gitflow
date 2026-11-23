#!/usr/bin/env python3
"""Explicit local ComfyUI transport smoke test. No diffusion, LLM, paid API or publication."""
import argparse
import json
from pathlib import Path
import time
import uuid

from PIL import Image

from prbz_manager import required, scan_root, write_json
from prbz_service import cycle


def run(base, comfy_url):
    target = Path(base) / str(uuid.uuid4())
    root = target / "requests"
    root.mkdir(parents=True)
    item = {"panel_id": "p999_99", "work": "TRANSPORT TEST ONLY", "title": "No diffusion",
            "characters": [{"name": "smoke", "color": "blue"}]}
    write_json(root / "p999_99" / "p999_99_meta.json", item)
    for name in required(item):
        Image.new("RGB", (32, 32), "blue").save(root / name)
    reference = target / "reference.png"
    Image.new("RGB", (32, 32), "white").save(reference)
    workflow = target / "workflow.json"
    write_json(workflow, {
        "1": {"class_type": "LoadImage", "inputs": {"image": "guide.png"}},
        "2": {"class_type": "SolidMask", "inputs": {"value": 0, "width": 32, "height": 32}},
        "3": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["1", 0], "alpha": ["2", 0]}},
        "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": "MangaGitflow/smoke_rgba"}},
        "5": {"class_type": "InvertMask", "inputs": {"mask": ["2", 0]}},
        "6": {"class_type": "MaskToImage", "inputs": {"mask": ["5", 0]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "MangaGitflow/smoke_mask"}}
    })
    config = {"version": 1, "root": str(root), "output": str(target / "progress.md"),
              "projects": {"enabled": False}, "publish": {"enabled": False},
              "generation": {"enabled": True, "comfy_url": comfy_url, "workflow": str(workflow),
                             "output_dir": str(target / "outputs"), "width": 32, "height": 32,
                             "bindings": {"guide": "1.image", "width": "2.width", "height": "2.height"},
                             "outputs": {"foreground": "4", "mask": "7"},
                             "characters": {"smoke": {"image": str(reference), "tags": "transport test"}}}}
    write_json(target / "config.json", config)
    scan_root(root, config["output"])
    time.sleep(2.1)
    for _ in range(15):
        state = cycle(config)
        jobs = list(state.get("generation", {}).get("jobs", {}).values())
        print(json.dumps({"target": str(target), "phases": [j["phase"] for j in jobs]}, ensure_ascii=True), flush=True)
        if jobs and all(j["phase"] == "awaiting_selection" for j in jobs):
            result = {"kind": "ComfyUI transport smoke only; no diffusion", "success": True,
                      "prompt_ids": [j["prompt_id"] for j in jobs], "outputs": [j["outputs"] for j in jobs]}
            write_json(target / "result.json", result)
            print(json.dumps(result, ensure_ascii=True), flush=True)
            return 0
        if any(j["phase"] in ("failed", "submission_unknown") for j in jobs):
            raise RuntimeError(json.dumps(jobs, ensure_ascii=True))
        if state.get("service", {}).get("generation", {}).get("last_error"):
            raise RuntimeError(state["service"]["generation"]["last_error"])
        time.sleep(2)
    raise TimeoutError("smoke job did not complete; state retained at " + str(target))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="build/prbz-validation/comfy-smoke")
    parser.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    args = parser.parse_args()
    raise SystemExit(run(args.output, args.comfy_url))
