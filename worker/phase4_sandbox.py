"""Isolated Phase 4 verifier: Runpod -> Local SAM -> MangaGitFlow Compose -> Drive.

NEVER touches canonical master/script.json. Runs inside .manga/phase4_sandbox/
seeded from examples/master.json with an ephemeral MangaGitFlow Studio instance.

Commands:
- local-e2e: Runs real local SAM (strict serial) + real MangaGitFlow Studio +
  real Headless Chrome page composition (shared/renderer.mjs) against a deterministic
  local mock Runpod image (zero billing) and local MockSheets (or real Google
  Sheets/Drive when --spreadsheet-id is supplied).
- live-roundtrip: Same full pipeline with real Runpod Serverless enabled
  (requires --runpod-live and RUNPOD_ALLOW_LIVE_API=1).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any, Dict, Optional

from worker.external_api import ExternalDispatchResponse, MockExternalApiClient
from worker.google_auth import DEFAULT_CLIENT_PATH, DEFAULT_TOKEN_PATH, GoogleOAuthProvider
from worker.google_sheets_client import GoogleSheetsDriveClient
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import BasePageRenderer, HeadlessChromePageRenderer, MockPageRenderer
from worker.phase3_sandbox import prepare_sandbox, start_isolated_studio
from worker.runpod_client import RunpodQwenEditClient, load_character_sheets_map
from worker.sam_segmenter import BasePanelSegmenter, LocalSamSegmenter, MockSamSegmenter
from worker.sheets_client import (
    MockSheetsClient,
    QUEUE_READY,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    TRIGGER_RUN_ENDPOINT,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PHASE4_SANDBOX_DIR = ROOT / ".manga" / "phase4_sandbox"


def _make_demo_manga_character_png() -> bytes:
    """Create a realistic-contrast monochrome manga figure PNG for zero-cost local SAM verification."""
    from PIL import Image, ImageDraw

    w, h = 512, 640
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Head & hair silhouette
    draw.ellipse([180, 75, 332, 235], fill=(32, 32, 34), outline=(15, 15, 18), width=4)
    draw.ellipse([198, 120, 314, 248], fill=(246, 246, 244), outline=(25, 25, 28), width=3)
    # Eyes & mouth
    draw.ellipse([222, 168, 240, 188], fill=(22, 22, 24))
    draw.ellipse([272, 168, 290, 188], fill=(22, 22, 24))
    draw.line([244, 214, 268, 214], fill=(25, 25, 28), width=3)
    # Neck & school blazer torso
    draw.rectangle([238, 242, 274, 288], fill=(245, 245, 243), outline=(25, 25, 28), width=3)
    draw.polygon([(145, 620), (165, 295), (235, 275), (277, 275), (347, 295), (367, 620)], fill=(58, 58, 62), outline=(20, 20, 22))
    draw.polygon([(228, 278), (284, 278), (270, 420), (242, 420)], fill=(248, 248, 246), outline=(25, 25, 28))
    draw.polygon([(250, 300), (262, 300), (266, 395), (246, 395)], fill=(25, 25, 28))

    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def run_phase4_verification(
    *,
    sandbox_dir: Path = DEFAULT_PHASE4_SANDBOX_DIR,
    spreadsheet_id: Optional[str] = None,
    sam_mode: str = "local",
    sam_device: str = "cpu",
    sam_python: Optional[Path] = None,
    render_mode: str = "headless",
    render_scale: float = 1.5,
    runpod_live: bool = False,
    gemma4_live: bool = False,
    character_sheets_path: Optional[Path] = None,
    client_path: Path = DEFAULT_CLIENT_PATH,
    token_path: Path = DEFAULT_TOKEN_PATH,
    clean_sandbox: bool = False,
) -> Dict[str, Any]:
    sb = Path(sandbox_dir).resolve()
    if clean_sandbox and sb.exists():
        shutil.rmtree(sb, ignore_errors=True)
    sb = prepare_sandbox(sb)

    proc, base_url = start_isolated_studio(sb)
    try:
        mgf = MgfBridge(base_url)
        demo_png = _make_demo_manga_character_png()

        if spreadsheet_id:
            auth = GoogleOAuthProvider(client_path=client_path, token_path=token_path)
            sheets = GoogleSheetsDriveClient(spreadsheet_id=spreadsheet_id, drive_auth=auth)
        else:
            mock_root = sb / "_phase4_mock_sheets"
            mock_drive = mock_root / "drive"
            mock_sheets_path = mock_root / "sheets.json"
            (mock_drive / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
            previs_rel = "1_Queue_Images/p001_01.yui.png"
            (mock_drive / previs_rel).write_bytes(demo_png)
            sheets = MockSheetsClient(
                state_path=mock_sheets_path,
                drive_dir=mock_drive,
                initial_data={
                    TAB_QUEUE: [
                        {
                            "panel_id": "p001_01",
                            "page_id": "page_001",
                            "character_ids": "yui",
                            "character_names": "結衣",
                            "direction_note": "",
                            "direction_request": "",
                            "preview_image": previs_rel,
                            "requires_previs": True,
                            "previs_mode": "single",
                            "previs_all": "",
                            "status": QUEUE_READY,
                            "active_job_id": "",
                        }
                    ],
                    TAB_QUEUE_CHARACTERS: [
                        {
                            "entry_id": "p001_01__yui",
                            "panel_id": "p001_01",
                            "character_id": "yui",
                            "character_name": "結衣",
                            "previs_image": previs_rel,
                        }
                    ],
                    TAB_REVIEW: [],
                    TAB_SKILL_GEMMA4: [],
                    TAB_CONTROL: {
                        "control_id": "MAIN",
                        "request_id": f"phase4_verify_{int(time.time())}",
                        "action_trigger": TRIGGER_RUN_ENDPOINT,
                        "job_status": STATUS_QUEUED,
                    },
                },
            )

        if runpod_live:
            ext_client = RunpodQwenEditClient(allow_live_api=True, require_env_opt_in=True)
            poll_interval, max_polls = 2.5, 180
        else:
            demo_b64 = base64.b64encode(demo_png).decode("ascii")
            ext_client = MockExternalApiClient(
                submit_behavior=lambda panel_id, payload, idempotency_key: ExternalDispatchResponse(
                    request_id=f"mock_rp_{panel_id}",
                    status="COMPLETED",
                    output={
                        "panel_id": panel_id,
                        "request_id": f"mock_rp_{panel_id}",
                        "image_b64": demo_b64,
                        "adapter": "mock_phase4_demo",
                    },
                )
            )
            poll_interval, max_polls = 0.05, 20

        segmenter: BasePanelSegmenter = (
            LocalSamSegmenter(python_executable=sam_python, device=sam_device)
            if sam_mode == "local"
            else MockSamSegmenter()
        )
        page_renderer: BasePageRenderer = (
            HeadlessChromePageRenderer() if render_mode == "headless" else MockPageRenderer()
        )
        char_sheets = load_character_sheets_map(character_sheets_path) if character_sheets_path else {}

        gemma4_client: Optional[Any] = None
        gemma4_revision_client: Optional[Any] = None
        if gemma4_live:
            from worker.gemma4_bridge import LiveGemma4DirectorClient
            from worker.gemma4_revision import LiveGemma4RevisionClient

            gemma4_client = LiveGemma4DirectorClient(allow_live_api=True)
            gemma4_revision_client = LiveGemma4RevisionClient(allow_live_api=True)

        runner = JobRunner(
            project_dir=sb,
            sheets=sheets,
            mgf=mgf,
            external_api=ext_client,
            gemma4_client=gemma4_client,
            gemma4_revision_client=gemma4_revision_client,
            segmenter=segmenter,
            page_renderer=page_renderer,
            character_sheets=char_sheets,
            external_poll_interval=poll_interval,
            external_max_polls=max_polls,
            render_scale=render_scale,
        )
        result = runner.run_once()
        state = mgf.get_state()
        return {
            "sandbox_dir": str(sb),
            "sam_mode": sam_mode,
            "sam_device": sam_device,
            "render_mode": render_mode,
            "runpod_live": runpod_live,
            "worker_result": result,
            "sandbox_head": state.get("head"),
            "control": sheets.get_control(),
            "reviews": sheets.list_reviews(),
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 4 isolated end-to-end verifier")
    parser.add_argument("command", choices=["local-e2e", "live-roundtrip"])
    parser.add_argument("--spreadsheet-id", default=None)
    parser.add_argument("--sandbox-dir", default=str(DEFAULT_PHASE4_SANDBOX_DIR))
    parser.add_argument("--sam-mode", choices=["local", "mock"], default="local")
    parser.add_argument("--sam-device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--sam-python", default=None)
    parser.add_argument("--render-mode", choices=["headless", "mock"], default="headless")
    parser.add_argument("--render-scale", type=float, default=1.5)
    parser.add_argument("--character-sheets", default=None)
    parser.add_argument("--gemma4-live", action="store_true")
    parser.add_argument("--clean", action="store_true")
    args = parser.parse_args(argv)

    out = run_phase4_verification(
        sandbox_dir=Path(args.sandbox_dir),
        spreadsheet_id=args.spreadsheet_id,
        sam_mode=args.sam_mode,
        sam_device=args.sam_device,
        sam_python=Path(args.sam_python) if args.sam_python else None,
        render_mode=args.render_mode,
        render_scale=args.render_scale,
        runpod_live=(args.command == "live-roundtrip"),
        gemma4_live=args.gemma4_live,
        character_sheets_path=Path(args.character_sheets) if args.character_sheets else None,
        clean_sandbox=args.clean,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if (out.get("worker_result") or {}).get("action") != "failed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
