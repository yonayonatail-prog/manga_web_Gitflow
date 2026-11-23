#!/usr/bin/env python3
"""Polling service: Drive-synced folder -> inspection -> local ComfyUI -> GitHub.

All outbound channels are opt-in in config and have independent durable retries.
No access token is stored in this config or in the inspection state.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import prbz_generation
import prbz_normalize
from prbz_github import GitHubProjects, provision
from prbz_manager import (event, json_bytes, load_state, root_lock, save_reports, scan_root,
                          utc, validate, write_json)
from prbz_projects import deliver, queue_update
from prbz_publish import publish

REPOSITORY = Path(__file__).resolve().parents[1]


def load_config(path):
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("version") != 1:
        raise ValueError("integration config version must be 1")
    for field in ("root", "output"):
        value = Path(config[field])
        config[field] = str(value if value.is_absolute() else REPOSITORY / value)
    if Path(config["output"]).suffix.lower() != ".md":
        raise ValueError("output must be Markdown")
    generation = config.get("generation", {})
    for key in ("workflow", "output_dir"):
        if key in generation:
            path = Path(generation[key])
            generation[key] = str(path if path.is_absolute() else REPOSITORY / path)
    for reference in generation.get("characters", {}).values():
        path = Path(reference["image"])
        reference["image"] = str(path if path.is_absolute() else REPOSITORY / path)
    normalization = config.get("normalization", {})
    if normalization.get("enabled"):
        normalization.setdefault("width", generation.get("width", 512))
        normalization.setdefault("height", generation.get("height", 768))
        normalization.setdefault("output_dir", "build/prbz-normalized")
        path = Path(normalization["output_dir"])
        normalization["output_dir"] = str(path if path.is_absolute() else REPOSITORY / path)
        prbz_normalize.policy(normalization)
    interval = config.get("interval", 60)
    if not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be positive and finite")
    return config


def summarize_generation(state):
    for row in state["panels"]:
        jobs = [j for j in state.get("generation", {}).get("jobs", {}).values()
                if prbz_generation.job_matches_row(j, row)]
        summary = [{"key": j["key"], "character": j["character"]["name"], "phase": j["phase"],
                    "prompt_id": j["prompt_id"], "error": j.get("error")} for j in jobs]
        if summary or "generation_summary" in row:
            row["generation_summary"] = summary
        if row["status"] == "finalized":
            continue
        if any(j["phase"] in ("submitting", "generating", "submission_unknown") for j in jobs):
            row["status"] = "generating"
        elif (row.get("generation_input_status", row["inspection_status"]) == "ready_for_generation" and jobs
              and len({j["character"]["name"] for j in jobs if j["phase"] == "awaiting_selection"})
              == row["required_count"] - 1):
            row["status"] = "awaiting_selection"
        else:
            row["status"] = row.get("generation_input_status", row["inspection_status"])


def cycle(config, now=None, client=None, projects_sender=None, publisher=None):
    now = time.time() if now is None else now
    root, output = Path(config["root"]), Path(config["output"])
    scan_root(root, output, settle=config.get("settle_seconds", 2), now=now,
              aliases=config.get("asset_aliases"))
    with root_lock(root):
        state = load_state(root)
        channels = state.setdefault("service", {})
        before_rows = json_bytes(state["panels"])
        previous = {r["panel_id"]: r["status"] for r in state["panels"]}

        def save():
            write_json(root / ".prbz" / "state.json", state)

        def attempt(channel, operation):
            progress = channels.get(channel, {})
            if progress.get("next_attempt", 0) > now or progress.get("attempts", 0) >= config.get("max_retry_attempts", 10):
                return False
            try:
                operation()
            except Exception as exc:
                count = progress.get("attempts", 0) + 1
                # Exception messages originate in our adapters, not a credential helper's raw stderr.
                channels[channel] = {"attempts": count, "last_error": str(exc),
                                     "next_attempt": now + min(3600, 60 * 2 ** (count - 1)), "at": utc(now)}
                event(state, "integration_error", now, channel=channel, error=str(exc))
                save()
                return False
            if progress.get("last_error"):
                event(state, "integration_recovered", now, channel=channel)
            channels[channel] = {"attempts": 0, "last_error": None, "next_attempt": 0}
            save()
            return True

        normalization = config.get("normalization", {})
        normalized = True
        if normalization.get("enabled"):
            normalized = attempt("normalization", lambda: prbz_normalize.apply(root, state, normalization, now))
        else:
            for row in state["panels"]:
                row.pop("normalization", None)
                row.pop("generation_input_status", None)
        if config.get("generation", {}).get("enabled") and normalized:
            attempt("generation", lambda: prbz_generation.tick(root, state, config["generation"], now, save, client,
                                                               normalization=normalization))
        summarize_generation(state)
        if before_rows != json_bytes(state["panels"]):
            state["scanned_at"] = utc(now)
        for row in state["panels"]:
            if previous[row["panel_id"]] != row["status"]:
                event(state, "generation_state_changed", now, panel_id=row["panel_id"],
                      before=previous[row["panel_id"]], after=row["status"])
            if row.get("metadata_error"):
                continue
            meta_path = root / row["panel_id"] / f'{row["panel_id"]}_meta.json'
            item = json.loads(meta_path.read_text(encoding="utf-8"))
            validate(item)
            write_json(meta_path, {**item, "status": row["status"], "inspection": row})
        queue_update(state)
        save()
        save_reports(state, output)
        if config.get("projects", {}).get("enabled") and state["projects"]["pending"]:
            def send():
                sender = projects_sender or GitHubProjects(config["projects"]).sync
                if not deliver(state, sender):
                    raise RuntimeError(state["projects"]["last_error"])
            attempt("projects", send)
        publish_config = config.get("publish", {})
        if publish_config.get("enabled"):
            fingerprint = hashlib.sha256(output.read_bytes() + output.with_suffix(".json").read_bytes()).hexdigest()
            if state.get("published", {}).get("fingerprint") != fingerprint:
                def push():
                    result = (publisher or publish)(output, publish_config)
                    state["published"] = {**result, "fingerprint": fingerprint, "at": utc(now)}
                attempt("publish", push)
        save()
        return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--initialize-project", action="store_true")
    parser.add_argument("--retry-failed", action="store_true", help="reset external-channel retry backoff")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.initialize_project:
            project = provision(config["projects"]["owner"])
            original = json.loads(Path(args.config).read_text(encoding="utf-8"))
            original["projects"].update(project_id=project["id"], url=project["url"])
            write_json(Path(args.config), original)
            print(json.dumps(project, ensure_ascii=True))
            return 0
        if args.retry_failed:
            root = Path(config["root"])
            with root_lock(root):
                state = load_state(root)
                state["service"] = {}
                write_json(root / ".prbz" / "state.json", state)
        while True:
            try:
                state = cycle(config)
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                print(json.dumps({"channel": "inspection", "error": str(exc)}, ensure_ascii=True), flush=True)
                if args.once:
                    return 1
                time.sleep(config.get("interval", 60))
                continue
            print(json.dumps({"at": state.get("scanned_at"),
                              "panels": {r["panel_id"]: r["status"] for r in state["panels"]},
                              "errors": {k: v["last_error"] for k, v in state["service"].items() if v.get("last_error")}},
                             ensure_ascii=True), flush=True)
            if args.once:
                return 1 if any(v.get("last_error") for v in state["service"].values()) else 0
            time.sleep(config.get("interval", 60))
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
