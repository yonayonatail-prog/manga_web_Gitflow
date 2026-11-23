"""Isolated Phase 3 sandbox & real Google Sheets/Drive roundtrip verifier.

NEVER touches canonical master/script.json. Uses an isolated project directory
under .manga/phase3_sandbox/ seeded from examples/master.json and launches an
ephemeral MangaGitFlow server instance on a separate port.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, Optional

from worker.external_api import MockExternalApiClient, make_minimal_rgba_png
from worker.google_auth import DEFAULT_CLIENT_PATH, DEFAULT_TOKEN_PATH, GoogleOAuthProvider
from worker.google_sheets_client import GoogleSheetsDriveClient
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.sheets_client import TAB_CONTROL, TAB_QUEUE, TAB_REVIEW


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SANDBOX_DIR = ROOT / ".manga" / "phase3_sandbox"


def prepare_sandbox(sandbox_dir: Path = DEFAULT_SANDBOX_DIR) -> Path:
    sandbox_dir = Path(sandbox_dir).resolve()
    master_dir = sandbox_dir / "master"
    master_dir.mkdir(parents=True, exist_ok=True)
    target_master = master_dir / "script.json"
    if not target_master.exists():
        shutil.copy2(ROOT / "examples" / "master.json", target_master)
    return sandbox_dir


def start_isolated_studio(sandbox_dir: Path) -> tuple[subprocess.Popen, str]:
    env = {
        **os.environ,
        "MANGA_PROJECT_DIR": str(sandbox_dir),
        "HOST": "127.0.0.1",
        "PORT": "0",
    }
    proc = subprocess.Popen(
        ["node", str(ROOT / "server" / "index.mjs")],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + 30.0
    collected = []
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
            continue
        collected.append(line.strip())
        if "Studio: http://127.0.0.1:" in line:
            url = line.split("Studio: ", 1)[1].strip()
            return proc, url
    proc.terminate()
    raise RuntimeError("Isolated Studio failed to start: " + " | ".join(collected))


def run_smoke_test(
    *,
    spreadsheet_id: str,
    client_path: Path = DEFAULT_CLIENT_PATH,
    token_path: Path = DEFAULT_TOKEN_PATH,
    upload_probe: bool = True,
) -> Dict[str, Any]:
    """Verify real Google Sheets + Drive API connectivity without mutating canonical master."""
    auth = GoogleOAuthProvider(client_path=client_path, token_path=token_path)
    sheets = GoogleSheetsDriveClient(spreadsheet_id=spreadsheet_id, drive_auth=auth)

    parent_folder_id = sheets.resolve_drive_root_folder_id()
    control = sheets.get_control()
    queue = sheets.list_queue()
    reviews = sheets.list_reviews()
    skills = sheets.list_skills()

    probe_result: Optional[Dict[str, Any]] = None
    if upload_probe:
        probe_bytes = make_minimal_rgba_png(64, 64, (45, 110, 220, 255))
        rel = "2_Review_Images/_phase3_api_probe.png"
        uploaded_rel = sheets.upload_image(rel, probe_bytes)
        downloaded = sheets.download_image(uploaded_rel)
        if downloaded != probe_bytes:
            raise RuntimeError("Drive upload/download roundtrip byte mismatch")
        probe_result = {
            "uploaded_rel": uploaded_rel,
            "bytes": len(downloaded),
            "roundtrip_match": True,
        }

    return {
        "spreadsheet_id": spreadsheet_id,
        "drive_parent_folder_id": parent_folder_id,
        "tabs": {
            TAB_QUEUE: len(queue),
            TAB_REVIEW: len(reviews),
            "3_Skill_Gemma4": len(skills),
            TAB_CONTROL: control,
        },
        "drive_probe": probe_result,
    }


def run_roundtrip_once(
    *,
    spreadsheet_id: str,
    sandbox_dir: Path = DEFAULT_SANDBOX_DIR,
    client_path: Path = DEFAULT_CLIENT_PATH,
    token_path: Path = DEFAULT_TOKEN_PATH,
) -> Dict[str, Any]:
    """Run one worker cycle against real Google Sheets/Drive + isolated sandbox Studio."""
    sb = prepare_sandbox(sandbox_dir)
    auth = GoogleOAuthProvider(client_path=client_path, token_path=token_path)
    sheets = GoogleSheetsDriveClient(spreadsheet_id=spreadsheet_id, drive_auth=auth)
    proc, base_url = start_isolated_studio(sb)
    try:
        mgf = MgfBridge(base_url)
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=sb, sheets=sheets, mgf=mgf, external_api=ext)
        result = runner.run_once()
        state = mgf.get_state()
        return {
            "sandbox_dir": str(sb),
            "worker_result": result,
            "sandbox_head": state.get("head"),
            "control": sheets.get_control(),
            "queue": sheets.list_queue(),
            "reviews": sheets.list_reviews(),
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 3 isolated real Google Sheets/Drive verifier")
    parser.add_argument("command", choices=["smoke", "roundtrip"])
    parser.add_argument("--spreadsheet-id", required=True)
    parser.add_argument("--client", default=str(DEFAULT_CLIENT_PATH))
    parser.add_argument("--token", default=str(DEFAULT_TOKEN_PATH))
    parser.add_argument("--sandbox-dir", default=str(DEFAULT_SANDBOX_DIR))
    args = parser.parse_args(argv)

    if args.command == "smoke":
        out = run_smoke_test(
            spreadsheet_id=args.spreadsheet_id,
            client_path=Path(args.client),
            token_path=Path(args.token),
        )
    else:
        out = run_roundtrip_once(
            spreadsheet_id=args.spreadsheet_id,
            sandbox_dir=Path(args.sandbox_dir),
            client_path=Path(args.client),
            token_path=Path(args.token),
        )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
