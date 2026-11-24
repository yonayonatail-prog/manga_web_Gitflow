"""Unit and failure-mode tests for Sheets-polling Python worker & Mock Sheets.

Covers:
- Cross-process WorkerLock double-start prevention and stale/dead-PID recovery
- job_id idempotency (no duplicate commits or external API calls)
- Working Draft conflict (preflight & mid-flight): safe stop with FAILED + error_code=DRAFT_CONFLICT,
  no overwrite of existing draft, no auto-retry
- External API outbox durability:
  * uncertain dispatch timeout (request_id unknown) -> EXTERNAL_API_UNCERTAIN, no resend across restart
  * crash while DISPATCHING (request_id unknown) -> restart recovery marks EXTERNAL_API_UNCERTAIN, no resend
  * crash while SUBMITTED (request_id known) -> restart resumes via poll_request without resubmitting
- Transient/permanent API failures and retry limit handling
- RUN_REBUILD (layout-only) without external image generation + Skill Candidate registration
"""
from __future__ import annotations

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from worker.external_api import (
    ExternalApiDefiniteError,
    ExternalApiUncertainError,
    ExternalDispatchResponse,
    MockExternalApiClient,
    make_minimal_rgba_png,
)
from worker.google_auth import GoogleOAuthProvider, GoogleServiceAccountProvider
from worker.google_sheets_client import GoogleSheetsDriveClient
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.sheets_client import (
    AuthExpiredError,
    DECISION_LAYOUT_ONLY,
    ERR_AUTH_EXPIRED,
    ERR_DRAFT_CONFLICT,
    ERR_EXTERNAL_API_FAILED,
    ERR_EXTERNAL_API_UNCERTAIN,
    ERR_MGF_API_ERROR,
    ERR_MGF_BUSY,
    ERR_MISSING_REQUEST_ID,
    ERR_VALIDATION_ERROR,
    MockSheetsClient,
    QUEUE_DONE,
    QUEUE_PROCESSING,
    QUEUE_READY,
    SKILL_CANDIDATE,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_IDLE,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_GEMMA4,
    TRIGGER_RUN_REBUILD,
)
from worker.state_store import (
    WorkerAlreadyRunningError,
    WorkerLock,
    WorkerStateStore,
    stable_digest,
)


def sample_master() -> dict:
    return {
        "schema_version": "1.1",
        "title": "テスト作品",
        "page_size": {"width": 800, "height": 1120},
        "style": {
            "visual": "monochrome manga",
            "text": {"font_size": 20, "line_height": 1.35, "font_family": "sans-serif"},
        },
        "characters": [
            {"id": "mio", "name": "美緒", "prompt": "short bob hair"},
            {"id": "ren", "name": "蓮", "prompt": "short dark hair"},
        ],
        "scenes": [
            {"id": "sc1", "name": "Scene 1", "direction": "classroom"},
        ],
        "pages": [
            {
                "id": "page_001",
                "scene_id": "sc1",
                "layout_id": "3step_emphasis",
                "panels": [
                    {
                        "id": "p001_01",
                        "direction": "導入コマ",
                        "layout": {"slot": 1, "x": 0.5, "y": 0.0, "scale": 1.0, "flip": False},
                        "background": {"type": "white"},
                        "dialogue": [
                            {
                                "id": "d001_01",
                                "speaker": "mio",
                                "text": "元のセリフ",
                                "direction": "vertical",
                                "type": "speech",
                                "balloon": {"x": 0.7, "y": 0.1, "w": 0.2, "h": 0.4, "shape": "ellipse"},
                            }
                        ],
                        "visual": {
                            "character": "mio",
                            "shot": "medium",
                            "pose": "standing",
                            "expression": "calm",
                            "prompt": "standing",
                            "seed": 1001,
                            "model": "workflow_default",
                            "width": 768,
                            "height": 1024,
                        },
                        "line": {"width": 1.0},
                        "segment": {"target": "person", "invert": False, "feather": 1.0},
                        "asset": {"source": "generated", "locked": False, "file": None},
                    }
                ],
            }
        ],
    }


class FakeMgfServer:
    """In-memory HTTP fake of server/index.mjs implementing exact Working Draft & Commit contracts."""

    def __init__(self):
        self.master = sample_master()
        self.head = {
            "id": "aaaaaaaaaaaa",
            "number": 1,
            "parent": None,
            "message": "init",
            "source_hash": stable_digest(self.master),
        }
        self.working_draft = None
        self.busy = False
        self.commits = []
        self.builds = []
        self.ref_uploads = []
        self.asset_uploads = []
        self.next_error = {}  # endpoint_key -> (status_code, payload_dict)
        self.lock = threading.Lock()
        self._server = None
        self._thread = None

    def source_base(self) -> dict:
        return {
            "base_revision": self.head["id"],
            "base_source_hash": stable_digest(self.master),
        }

    def inject_draft(self, reason: str = "ブラウザ作業中") -> dict:
        with self.lock:
            self.working_draft = {
                "schema_version": 1,
                "version": str(uuid.uuid4()),
                "saved_at": "2026-11-23T00:00:00Z",
                **self.source_base(),
                "master": copy.deepcopy(self.master),
                "panel_reasons": {},
                "overall_reason": reason,
            }
            return copy.deepcopy(self.working_draft)

    def start(self) -> str:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code: int, payload: dict):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _check_injected_error(self, key: str) -> bool:
                with fake.lock:
                    err = fake.next_error.pop(key, None)
                if err is not None:
                    self._send(err[0], err[1])
                    return True
                return False

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if self._check_injected_error(f"GET {parsed.path}"):
                    return
                with fake.lock:
                    if parsed.path == "/api/state":
                        self._send(
                            200,
                            {
                                "master": fake.master,
                                "head": fake.head,
                                "source_base": fake.source_base(),
                                "plan": {"dirty_count": 0, "panels": {}},
                                "job": {"running": fake.busy, "outcome": "success"},
                            },
                        )
                        return
                    if parsed.path == "/api/draft":
                        self._send(200, {"working_draft": fake.working_draft})
                        return
                self._send(404, {"error": "Not found"})

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if self._check_injected_error(f"POST {parsed.path}"):
                    return
                with fake.lock:
                    if parsed.path == "/api/reference-asset":
                        qs = urllib.parse.parse_qs(parsed.query)
                        pid = (qs.get("panel") or ["p"])[0]
                        ref_id = (qs.get("ref_id") or [f"ref_{uuid.uuid4().hex[:8]}"])[0]
                        sha = stable_digest(raw.hex())
                        rel = f"master/references/{pid}/{ref_id}_{sha[:8]}.png"
                        fake.ref_uploads.append({"panel": pid, "ref_id": ref_id, "path": rel, "size": len(raw)})
                        self._send(200, {"id": ref_id, "path": rel, "sha256": sha, "mime": "image/png"})
                        return

                    if parsed.path == "/api/asset":
                        qs = urllib.parse.parse_qs(parsed.query)
                        name = (qs.get("name") or [f"asset_{uuid.uuid4().hex[:8]}.png"])[0]
                        fake.asset_uploads.append({"name": name, "size": len(raw)})
                        self._send(200, {"file": f"/assets/{name}", "width": 16, "height": 16, "color": 6})
                        return

                    data = json.loads(raw.decode("utf-8")) if raw else {}

                    if parsed.path == "/api/draft":
                        base = fake.source_base()
                        existing_ver = fake.working_draft["version"] if fake.working_draft else None
                        if (
                            data.get("base_revision") != base["base_revision"]
                            or data.get("base_source_hash") != base["base_source_hash"]
                            or data.get("expected_version") != existing_ver
                        ):
                            self._send(409, {"error": "Draft conflict", "code": "DRAFT_CONFLICT"})
                            return
                        ver = str(uuid.uuid4())
                        fake.working_draft = {
                            "schema_version": 1,
                            "version": ver,
                            "saved_at": "2026-11-23T00:00:01Z",
                            "base_revision": data["base_revision"],
                            "base_source_hash": data["base_source_hash"],
                            "master": data["master"],
                            "panel_reasons": data.get("panel_reasons", {}),
                            "overall_reason": data.get("overall_reason", ""),
                        }
                        self._send(200, {"version": ver, "saved_at": fake.working_draft["saved_at"]})
                        return

                    if parsed.path == "/api/draft/archive":
                        if (
                            fake.working_draft is None
                            or data.get("version") != fake.working_draft["version"]
                            or (not data.get("allow_active") and fake.working_draft["base_revision"] == fake.head["id"])
                        ):
                            self._send(409, {"error": "Draft conflict on archive", "code": "DRAFT_CONFLICT"})
                            return
                        archived_ver = fake.working_draft["version"]
                        fake.working_draft = None
                        self._send(200, {"archive": f".manga/working-drafts/{archived_ver}.json"})
                        return

                    if parsed.path == "/api/commit":
                        if fake.busy:
                            self._send(409, {"error": "ビルド中です。完了してから操作してください"})
                            return
                        wd = data.get("working_draft")
                        base = fake.source_base()
                        if wd is not None:
                            if (
                                fake.working_draft is None
                                or wd.get("version") != fake.working_draft["version"]
                                or wd.get("base_revision") != base["base_revision"]
                                or wd.get("base_source_hash") != base["base_source_hash"]
                                or stable_digest(fake.working_draft["master"]) != stable_digest(data["master"])
                            ):
                                self._send(409, {"error": "Draft conflict on commit", "code": "DRAFT_CONFLICT"})
                                return
                        fake.master = copy.deepcopy(data["master"])
                        new_id = stable_digest({"m": fake.master, "n": fake.head["number"] + 1})[:12]
                        fake.head = {
                            "id": new_id,
                            "number": fake.head["number"] + 1,
                            "parent": fake.head["id"],
                            "message": data.get("message", ""),
                            "source_hash": stable_digest(fake.master),
                        }
                        fake.commits.append({"head": copy.deepcopy(fake.head), "edits": data.get("edits", [])})
                        fake.working_draft = None
                        self._send(
                            200,
                            {
                                "master": fake.master,
                                "head": fake.head,
                                "source_base": fake.source_base(),
                                "draft_cleared": True,
                                "plan": {"dirty_count": 0},
                            },
                        )
                        return

                    if parsed.path == "/api/build":
                        if fake.busy:
                            self._send(409, {"error": "ビルド中です。完了してから操作してください"})
                            return
                        fake.builds.append(data)
                        self._send(202, {"started": True, "operation": data.get("operation", "rebuild")})
                        return

                self._send(404, {"error": "Not found"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()


class WorkerSheetsJobTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.project_dir = Path(self.tmpdir.name) / "project"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.sheets_path = Path(self.tmpdir.name) / "mock_sheets.json"
        self.drive_dir = Path(self.tmpdir.name) / "mock_drive"
        self.drive_dir.mkdir(parents=True, exist_ok=True)
        self.server = FakeMgfServer()
        self.base_url = self.server.start()
        self.mgf = MgfBridge(self.base_url)

        # Put mock previs images in mock Drive
        previs_file = self.drive_dir / "1_Queue_Images" / "p001_01.previs_charA.png"
        previs_file.parent.mkdir(parents=True, exist_ok=True)
        previs_file.write_bytes(make_minimal_rgba_png(16, 16, (0, 80, 220, 255)))
        previs_b = self.drive_dir / "1_Queue_Images" / "p001_01.previs_charB.png"
        previs_b.write_bytes(make_minimal_rgba_png(16, 16, (220, 40, 40, 255)))

    def tearDown(self):
        self.server.stop()
        self.tmpdir.cleanup()

    def _make_sheets(self, *, initial_data=None, fault_injector=None) -> MockSheetsClient:
        return MockSheetsClient(
            state_path=self.sheets_path,
            drive_dir=self.drive_dir,
            initial_data=initial_data,
            fault_injector=fault_injector,
        )

    def test_worker_lock_blocks_double_start_and_recovers_dead_pid(self):
        lock_path = self.project_dir / ".manga" / "worker.lock"
        lock1 = WorkerLock(lock_path, stale_timeout_seconds=60.0)
        lock2 = WorkerLock(lock_path, stale_timeout_seconds=60.0)

        with lock1:
            with self.assertRaises(WorkerAlreadyRunningError):
                lock2.acquire()

        # Simulate crashed worker holding a dead PID
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.write_text(
            json.dumps(
                {
                    "worker_id": "dead_worker",
                    "pid": 999999,
                    "started_at": "2026-11-23T00:00:00Z",
                    "heartbeat_at": "2026-11-23T00:00:00Z",
                    "heartbeat_ts": time.time(),
                }
            ),
            encoding="utf-8",
        )
        lock3 = WorkerLock(lock_path, stale_timeout_seconds=60.0, pid_checker=lambda pid: False)
        with lock3:
            holder = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(holder["worker_id"], lock3.worker_id)
        self.assertFalse(lock_path.exists())

    def test_job_id_idempotency_prevents_duplicate_execution(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "needs_previs": True,
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "job_idem_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)

        res1 = runner.run_once()
        self.assertEqual(res1["action"], "completed")
        self.assertEqual(len(ext.submit_calls), 1)
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)
        self.assertEqual(sheets.list_queue()[0]["status"], QUEUE_DONE)

        # Re-trigger with the SAME job_id (e.g., duplicate tap or Sheets stale write)
        sheets.update_control({"job_id": "job_idem_001", "action_trigger": TRIGGER_RUN_ENDPOINT})
        res2 = runner.run_once()
        self.assertEqual(res2["action"], "idempotent_skip")
        self.assertEqual(len(ext.submit_calls), 1)
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_draft_conflict_preserves_existing_draft_and_does_not_retry(self):
        existing_draft = self.server.inject_draft(reason="PCブラウザ側で調整中")
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "job_id": "job_conflict_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext, max_retries=3)

        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_DRAFT_CONFLICT)

        # External API must NOT have been called when Draft conflict was already present
        self.assertEqual(len(ext.submit_calls), 0)
        # Existing Working Draft must remain 100% untouched
        self.assertEqual(self.server.working_draft, existing_draft)
        self.assertEqual(len(self.server.commits), 0)

        ctrl = sheets.get_control()
        self.assertEqual(ctrl["job_status"], STATUS_FAILED)
        self.assertEqual(ctrl["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(ctrl["retry_count"], 0)
        self.assertEqual(ctrl["action_trigger"], TRIGGER_IDLE)

        # Even if re-triggered with the same job_id, MUST NOT auto-retry
        sheets.update_control({"job_id": "job_conflict_001", "action_trigger": TRIGGER_RUN_ENDPOINT})
        res2 = runner.run_once()
        self.assertEqual(res2["action"], "idempotent_skip_failed")
        self.assertEqual(res2["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(self.server.working_draft, existing_draft)

    def test_mid_flight_draft_conflict_during_commit_preserves_draft(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "job_id": "job_mid_conflict",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        injected_draft_holder = {}

        def submit_and_race(panel_id, payload, idempotency_key):
            # Another user saves a Working Draft while the external API call is running
            injected_draft_holder["draft"] = self.server.inject_draft(reason="途中でPCから保存")
            req_id = "req_raced_001"
            return ExternalDispatchResponse(
                request_id=req_id,
                status="COMPLETED",
                output={"panel_id": panel_id, "request_id": req_id},
            )

        ext = MockExternalApiClient(submit_behavior=submit_and_race)
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)

        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(self.server.working_draft, injected_draft_holder["draft"])
        self.assertEqual(len(self.server.commits), 0)
        ctrl = sheets.get_control()
        self.assertEqual(ctrl["job_status"], STATUS_FAILED)
        self.assertEqual(ctrl["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(ctrl["retry_count"], 0)

    def test_external_api_uncertain_forbids_unconditional_resend_across_restart(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "job_id": "job_uncertain_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )

        def timeout_submit(panel_id, payload, idempotency_key):
            raise TimeoutError("Read timed out after sending request")

        ext1 = MockExternalApiClient(submit_behavior=timeout_submit)
        runner1 = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext1)
        res1 = runner1.run_once()

        self.assertEqual(res1["action"], "failed")
        self.assertEqual(res1["error_code"], ERR_EXTERNAL_API_UNCERTAIN)
        self.assertEqual(len(ext1.submit_calls), 1)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_FAILED)
        self.assertEqual(sheets.get_control()["error_code"], ERR_EXTERNAL_API_UNCERTAIN)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

        # Inspect persisted outbox
        store = WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        call_rec = store.get_external_call("job_uncertain_001", "endpoint:p001_01")
        self.assertEqual(call_rec["state"], "UNCERTAIN")
        self.assertIsNone(call_rec["request_id"])

        # Simulate worker restart with a fresh runner instance and accidental re-trigger of same job_id
        sheets_restarted = self._make_sheets()
        sheets_restarted.update_control({"job_id": "job_uncertain_001", "action_trigger": TRIGGER_RUN_ENDPOINT})
        ext2 = MockExternalApiClient()
        runner2 = JobRunner(project_dir=self.project_dir, sheets=sheets_restarted, mgf=self.mgf, external_api=ext2)
        res2 = runner2.run_once()

        self.assertEqual(res2["action"], "idempotent_skip_failed")
        self.assertEqual(res2["error_code"], ERR_EXTERNAL_API_UNCERTAIN)
        self.assertEqual(len(ext2.submit_calls), 0)

    def test_restart_recovery_blocks_crashed_dispatching_job_without_resend(self):
        # Simulate a process crash right after persisting DISPATCHING (before request_id returned)
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_PROCESSING, "active_job_id": "job_crash_disp"}],
                TAB_CONTROL: {
                    "job_id": "job_crash_disp",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_PROCESSING,
                },
            }
        )
        store = WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        store.upsert_job("job_crash_disp", {"action_trigger": TRIGGER_RUN_ENDPOINT, "status": STATUS_PROCESSING})
        store.record_external_call(
            "job_crash_disp",
            "endpoint:p001_01",
            {"provider": "runpod_qwen_edit", "panel_id": "p001_01", "state": "DISPATCHING", "request_id": None},
        )

        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        # Recovery immediately marks job FAILED + EXTERNAL_API_UNCERTAIN and resets trigger to IDLE
        self.assertEqual(res["action"], "idle")
        self.assertEqual(len(ext.submit_calls), 0)
        ctrl = sheets.get_control()
        self.assertEqual(ctrl["job_status"], STATUS_FAILED)
        self.assertEqual(ctrl["error_code"], ERR_EXTERNAL_API_UNCERTAIN)
        self.assertEqual(ctrl["action_trigger"], TRIGGER_IDLE)

    def test_restart_recovery_resumes_submitted_request_id_by_poll_only(self):
        # Simulate crash AFTER request_id was persisted in SUBMITTED state
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_PROCESSING, "active_job_id": "job_resume_poll"}],
                TAB_CONTROL: {
                    "job_id": "job_resume_poll",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_PROCESSING,
                },
            }
        )
        store = WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        store.upsert_job("job_resume_poll", {"action_trigger": TRIGGER_RUN_ENDPOINT, "status": STATUS_PROCESSING})
        store.record_external_call(
            "job_resume_poll",
            "endpoint:p001_01",
            {
                "provider": "runpod_qwen_edit",
                "panel_id": "p001_01",
                "state": "SUBMITTED",
                "request_id": "req_persisted_777",
                "attempt_count": 1,
            },
        )

        ext = MockExternalApiClient(polls_until_complete=1)
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "completed")
        # Crucial assertion: ZERO new submit calls; recovered purely via poll_request("req_persisted_777")
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(ext.poll_calls, ["req_persisted_777"])
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(sheets.list_queue()[0]["status"], QUEUE_DONE)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)

    def test_retryable_api_failure_retries_and_exhausts_safely(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "job_id": "job_retry_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext, max_retries=2)

        # First attempt: MGF server returns 503
        self.server.next_error["GET /api/state"] = (503, {"error": "Service temporarily unavailable"})
        r1 = runner.run_once()
        self.assertEqual(r1["action"], "retry_scheduled")
        self.assertEqual(r1["error_code"], ERR_MGF_API_ERROR)
        self.assertEqual(sheets.get_control()["retry_count"], 1)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_QUEUED)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_RUN_ENDPOINT)

        # Second attempt: MGF server busy
        self.server.busy = True
        r2 = runner.run_once()
        self.assertEqual(r2["action"], "retry_scheduled")
        self.assertEqual(r2["error_code"], ERR_MGF_BUSY)
        self.assertEqual(sheets.get_control()["retry_count"], 2)

        # Third attempt: still busy -> exhausts max_retries=2 -> FAILED & IDLE
        r3 = runner.run_once()
        self.assertEqual(r3["action"], "failed")
        self.assertEqual(r3["error_code"], ERR_MGF_BUSY)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_FAILED)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_definite_external_api_failure_stops_immediately(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "job_id": "job_ext_fail",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )

        def fail_submit(panel_id, payload, idempotency_key):
            raise ExternalApiDefiniteError("400 Invalid model input", retryable=False)

        ext = MockExternalApiClient(submit_behavior=fail_submit)
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_EXTERNAL_API_FAILED)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_FAILED)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_run_rebuild_layout_only_skips_external_api_and_records_skill_candidate(self):
        self.server.master["pages"][0]["panels"][0]["direction_note"] = "元の演出メモ"
        sheets = self._make_sheets(
            initial_data={
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_LAYOUT_ONLY,
                        "revision_instruction": "……やっぱり、なんでもない。",
                        "reason_why": "間を作ってためらいを強調するため語頭に三点リーダーを追加",
                        "target_skill": "Gemma4_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_CONTROL: {
                    "job_id": "job_rebuild_001",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "completed")
        self.assertTrue(res["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        # Layout/dialogue-only edit MUST NOT call external image generation API or auto-commit HEAD
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(len(self.server.commits), 0)
        self.assertEqual(self.server.master["pages"][0]["panels"][0]["dialogue"][0]["text"], "元のセリフ")
        self.assertEqual(sheets.list_skills(), [])

        # Human approves the staged RUN_REBUILD Draft -> commits, keeps direction_note, records Skill Candidate
        sheets.update_control(
            {
                "request_id": "job_rebuild_001_approve",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        res_app = runner.run_once()
        self.assertEqual(res_app["action"], "completed")
        self.assertTrue(res_app["detail"]["approved"])
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(self.server.master["pages"][0]["panels"][0]["dialogue"][0]["text"], "……やっぱり、なんでもない。")
        self.assertEqual(self.server.master["pages"][0]["panels"][0]["direction_note"], "元の演出メモ")
        # P1-02: RUN_REBUILD approval records learning source but defers 3_Skill_Gemma4 to EXTRACT_SKILLS
        self.assertEqual(sheets.list_skills(), [])

        from worker.sheets_client import TRIGGER_EXTRACT_SKILLS

        sheets.update_control(
            {
                "request_id": "job_rebuild_001_extract",
                "action_trigger": TRIGGER_EXTRACT_SKILLS,
                "job_status": STATUS_QUEUED,
            }
        )
        res_ext = runner.run_once()
        self.assertEqual(res_ext["action"], "completed", res_ext)

        skills = sheets.list_skills()
        self.assertGreaterEqual(len(skills), 1)
        self.assertTrue(all(s["approval_status"] == SKILL_CANDIDATE and not s["enabled"] for s in skills))
        self.assertTrue(any(s["target_skill"] == "Gemma4_Skill" for s in skills))

    def test_previs_char_without_explicit_char_id_fails_validation(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "needs_previs": True,
                        "charA_id": "",  # Missing explicit charA_id
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_missing_char_id",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(len(self.server.commits), 0)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_FAILED)
        self.assertEqual(sheets.get_control()["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_previs_char_unknown_or_duplicate_char_id_fails_validation(self):
        # 1. Unknown character_id
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "charA_id": "unknown_char",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_unknown_char",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

        # 2. Duplicate charA_id == charB_id
        sheets.set_queue(
            [
                {
                    "panel_id": "p001_01",
                    "charA_id": "mio",
                    "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                    "charB_id": "mio",
                    "previs_charB": "1_Queue_Images/p001_01.previs_charB.png",
                    "status": QUEUE_READY,
                }
            ]
        )
        sheets.update_control({"request_id": "req_dup_char", "action_trigger": TRIGGER_RUN_ENDPOINT})
        res2 = runner.run_once()
        self.assertEqual(res2["action"], "failed")
        self.assertEqual(res2["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

    def test_previs_charA_and_charB_explicit_ids_and_review_preview_upload(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "requires_previs": True,
                        "previs_mode": "single",
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "charB_id": "ren",
                        "previs_charB": "1_Queue_Images/p001_01.previs_charB.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_two_chars_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "completed")
        panel = self.server.master["pages"][0]["panels"][0]
        refs = panel.get("reference_assets") or []
        by_id = {r["id"]: r for r in refs}
        self.assertEqual(by_id["sheets_previs_charA_p001_01"]["character_id"], "mio")
        self.assertEqual(by_id["sheets_previs_charB_p001_01"]["character_id"], "ren")
        self.assertEqual(sheets.list_queue()[0]["preview_image"], "1_Queue_Images/p001_01.previs_charA.png")

        # Verify review preview image was uploaded to mock Drive and written to 2_Review
        reviews = sheets.list_reviews()
        self.assertEqual(len(reviews), 1)
        preview_rel = reviews[0]["preview_image"]
        self.assertTrue(preview_rel.startswith("2_Review_Images/p001_01_"))
        downloaded = sheets.download_image(preview_rel)
        self.assertTrue(downloaded.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_queue_ready_validation_group_requires_previs_all_and_requires_previs_false_passes(self):
        previs_all_file = self.drive_dir / "1_Queue_Images" / "p001_01.previs_all.png"
        previs_all_file.write_bytes(make_minimal_rgba_png(16, 16, (10, 180, 90, 255)))

        # 1. group mode with charA + charB ONLY (no previs_all) -> MUST FAIL before calling external API
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "charB_id": "ren",
                        "previs_charB": "1_Queue_Images/p001_01.previs_charB.png",
                        "previs_all": "",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_group_missing_all",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        r_fail = runner.run_once()
        self.assertEqual(r_fail["action"], "failed")
        self.assertEqual(r_fail["error_code"], ERR_VALIDATION_ERROR)
        self.assertIn("previs_all", r_fail["error"])
        self.assertEqual(len(ext.submit_calls), 0)

        # 2. single mode with requires_previs=True and no previs -> MUST FAIL
        sheets.set_queue(
            [
                {
                    "panel_id": "p001_01",
                    "page_id": "page_001",
                    "requires_previs": True,
                    "previs_mode": "single",
                    "charA_id": "mio",
                    "previs_charA": "",
                    "status": QUEUE_READY,
                }
            ]
        )
        sheets.update_control({"request_id": "req_single_missing_previs", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r_single_fail = runner.run_once()
        self.assertEqual(r_single_fail["action"], "failed")
        self.assertEqual(r_single_fail["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

        # 3. requires_previs=False -> Ready allowed even with no previs images
        sheets.set_queue(
            [
                {
                    "panel_id": "p001_01",
                    "page_id": "page_001",
                    "requires_previs": False,
                    "previs_mode": "none",
                    "status": QUEUE_READY,
                }
            ]
        )
        sheets.update_control({"request_id": "req_no_previs_ok", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r_no_previs = runner.run_once()
        self.assertEqual(r_no_previs["action"], "completed")
        self.assertEqual(len(ext.submit_calls), 1)

        # 4. group mode with previs_all present (and charA/B optional) -> Ready allowed
        sheets.set_queue(
            [
                {
                    "panel_id": "p001_01",
                    "page_id": "page_001",
                    "requires_previs": True,
                    "previs_mode": "group",
                    "charA_id": "mio",
                    "charB_id": "ren",
                    "previs_all": "1_Queue_Images/p001_01.previs_all.png",
                    "status": QUEUE_READY,
                }
            ]
        )
        sheets.update_control({"request_id": "req_group_with_all_ok", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r_group_ok = runner.run_once()
        self.assertEqual(r_group_ok["action"], "completed")
        self.assertEqual(sheets.list_queue()[0]["preview_image"], "1_Queue_Images/p001_01.previs_all.png")

    def test_sync_queue_and_direction_request_via_working_draft_preserves_direction_note(self):
        self.server.master["pages"][0]["panels"][0]["direction"] = "大ゴマ・煽り・緊張"
        self.server.master["pages"][0]["panels"][0]["direction_note"] = (
            "主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。"
        )
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "needs_previs": True,
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "direction_request": "距離感をさらに広げて煽り角度を強調",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_dir_req_001",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)

        sync_res = runner.sync_queue()
        self.assertEqual(sync_res["action"], "synced_queue")
        synced_row = sheets.list_queue()[0]
        self.assertIn("大ゴマ・煽り・緊張", synced_row["direction_note"])
        self.assertIn("主人公が相手を見上げる", synced_row["direction_note"])
        self.assertEqual(synced_row["direction_request"], "距離感をさらに広げて煽り角度を強調")
        self.assertEqual(synced_row["preview_image"], "1_Queue_Images/p001_01.previs_charA.png")
        self.assertTrue(synced_row["requires_previs"])

        res = runner.run_once()
        self.assertEqual(res["action"], "completed")

        # Existing direction_note in master is preserved; direction_request is committed separately
        panel = self.server.master["pages"][0]["panels"][0]
        self.assertEqual(
            panel["direction_note"],
            "主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。",
        )
        self.assertEqual(panel["direction_request"], "距離感をさらに広げて煽り角度を強調")

        # Edit log preserves direction_request for learning without overwriting direction_note
        last_edit = self.server.commits[-1]["edits"][0]
        self.assertEqual(last_edit["reason"], "距離感をさらに広げて煽り角度を強調")
        self.assertTrue(last_edit["include_in_learning"])
        self.assertEqual(
            last_edit["direction_intent"],
            "主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。",
        )

        # Prompt sent to external generation includes direction_request
        submitted_payload = ext.submit_calls[0]["payload"]
        self.assertIn("距離感をさらに広げて煽り角度を強調", submitted_payload["prompt"])

        # 1_Queue keeps direction_request and direction_note after completion
        q_after = sheets.list_queue()[0]
        self.assertEqual(q_after["status"], QUEUE_DONE)
        self.assertEqual(q_after["direction_request"], "距離感をさらに広げて煽り角度を強調")
        self.assertIn("主人公が相手を見上げる", q_after["direction_note"])

    def test_three_characters_sync_queue_and_panel_id_character_id_previs_binding(self):
        # Register 4 characters in master, but ONLY emi/nagi/mio appear in p001_01 (ren does not!)
        self.server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "long dark hair"},
            {"id": "nagi", "name": "凪", "prompt": "short silver hair"},
            {"id": "mio", "name": "澪", "prompt": "short bob hair"},
            {"id": "ren", "name": "蓮", "prompt": "unused in p001_01"},
        ]
        p1 = self.server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["dialogue"][0]["speaker"] = "emi"
        p1["layers"] = [
            {"id": "background", "type": "background", "transform": {"x": 0, "y": 0, "scale": 1, "flip": False, "z": 0}, "clip": "panel"},
            {"id": "char_emi", "type": "character", "character_id": "emi", "source": "primary", "asset": None, "transform": {"x": 0.2, "y": 0, "scale": 1, "flip": False, "z": 1}},
            {"id": "char_nagi", "type": "character", "character_id": "nagi", "source": "manual", "asset": None, "transform": {"x": 0.5, "y": 0, "scale": 1, "flip": False, "z": 2}},
            {"id": "char_mio", "type": "character", "character_id": "mio", "source": "manual", "asset": None, "transform": {"x": 0.8, "y": 0, "scale": 1, "flip": False, "z": 3}},
        ]

        for fname, color in (
            ("p001_01.all.png", (15, 190, 90, 255)),
            ("p001_01.emi.png", (200, 30, 30, 255)),
            ("p001_01.nagi.png", (30, 30, 200, 255)),
            ("p001_01.mio.png", (200, 200, 30, 255)),
        ):
            (self.drive_dir / "1_Queue_Images" / fname).write_bytes(make_minimal_rgba_png(16, 16, color))

        sheets = self._make_sheets(initial_data={TAB_QUEUE: [], TAB_QUEUE_CHARACTERS: [], TAB_CONTROL: {}})
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)

        # sync_queue builds 1_Queue (resolved character_names='エミ・凪・澪') + 3 rows in 1_Queue_Characters
        sync_res = runner.sync_queue()
        self.assertEqual(sync_res["count"], 1)
        self.assertEqual(sync_res["character_rows_count"], 3)

        q_row = sheets.list_queue()[0]
        self.assertEqual(q_row["character_ids"], "emi,nagi,mio")
        self.assertEqual(q_row["character_names"], "エミ・凪・澪")
        self.assertNotIn("蓮", q_row["character_names"])
        self.assertEqual(q_row["previs_mode"], "group")
        self.assertNotIn("charA_id", q_row)
        self.assertNotIn("charB_id", q_row)

        char_rows = sheets.list_queue_characters("p001_01")
        self.assertEqual(
            [(r["entry_id"], r["character_id"], r["character_name"]) for r in char_rows],
            [
                ("p001_01__emi", "emi", "エミ"),
                ("p001_01__nagi", "nagi", "凪"),
                ("p001_01__mio", "mio", "澪"),
            ],
        )

        # Upload all 3 character previs images into 1_Queue_Characters WITHOUT previs_all -> group blocks Ready
        sheets.upsert_queue_character("p001_01", "emi", {"previs_image": "1_Queue_Images/p001_01.emi.png"})
        sheets.upsert_queue_character("p001_01", "nagi", {"previs_image": "1_Queue_Images/p001_01.nagi.png"})
        sheets.upsert_queue_character("p001_01", "mio", {"previs_image": "1_Queue_Images/p001_01.mio.png"})
        sheets.update_queue_row("p001_01", {"status": QUEUE_READY})
        sheets.update_control({"request_id": "req_3char_no_all", "action_trigger": TRIGGER_RUN_ENDPOINT})

        r_fail = runner.run_once()
        self.assertEqual(r_fail["action"], "failed")
        self.assertEqual(r_fail["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

        # Attach previs_all on 1_Queue (bound to panel_id) -> RUN_ENDPOINT succeeds with all 3 character previs!
        sheets.update_queue_row("p001_01", {"previs_all": "1_Queue_Images/p001_01.all.png", "status": QUEUE_READY})
        sheets.update_control({"request_id": "req_3char_ok", "action_trigger": TRIGGER_RUN_ENDPOINT})

        r_ok = runner.run_once()
        self.assertEqual(r_ok["action"], "completed", r_ok)
        self.assertEqual(len(ext.submit_calls), 1)
        payload = ext.submit_calls[0]["payload"]
        self.assertEqual(payload["character_ids"], ["emi", "nagi", "mio"])
        roles = payload["input_image_roles"]
        self.assertEqual(roles[0]["role"], "previs_all")
        self.assertEqual([r["character_id"] for r in roles[1:]], ["emi", "nagi", "mio"])

        # Canonical panel receives previs_all + all 3 character reference_assets keyed by character_id
        refs = self.server.master["pages"][0]["panels"][0]["reference_assets"]
        by_id = {r["id"]: r for r in refs}
        self.assertEqual(by_id["sheets_previs_all_p001_01"]["role"], "previs_all")
        self.assertEqual(by_id["sheets_previs_p001_01_emi"]["character_id"], "emi")
        self.assertEqual(by_id["sheets_previs_p001_01_nagi"]["character_id"], "nagi")
        self.assertEqual(by_id["sheets_previs_p001_01_mio"]["character_id"], "mio")

    def test_queue_characters_validation_blocks_missing_or_duplicate_or_unknown_character_id(self):
        # 1. previs_image in 1_Queue_Characters without character_id
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "requires_previs": True, "previs_mode": "single", "status": QUEUE_READY}],
                TAB_QUEUE_CHARACTERS: [{"entry_id": "p001_01__empty", "panel_id": "p001_01", "character_id": "", "previs_image": "1_Queue_Images/p001_01.previs_charA.png"}],
                TAB_CONTROL: {"request_id": "req_qc_missing", "action_trigger": TRIGGER_RUN_ENDPOINT},
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        r1 = runner.run_once()
        self.assertEqual(r1["action"], "failed")
        self.assertEqual(r1["error_code"], ERR_VALIDATION_ERROR)

        # 2. Duplicate character_id rows in 1_Queue_Characters
        sheets.set_queue_characters([
            {"entry_id": "e1", "panel_id": "p001_01", "character_id": "mio", "previs_image": "1_Queue_Images/p001_01.previs_charA.png"},
            {"entry_id": "e2", "panel_id": "p001_01", "character_id": "mio", "previs_image": "1_Queue_Images/p001_01.previs_charB.png"},
        ])
        sheets.update_control({"request_id": "req_qc_dup", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r2 = runner.run_once()
        self.assertEqual(r2["action"], "failed")
        self.assertEqual(r2["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

        # 3. Unknown character_id in 1_Queue_Characters
        sheets.set_queue_characters([
            {"entry_id": "e3", "panel_id": "p001_01", "character_id": "ghost_char", "previs_image": "1_Queue_Images/p001_01.previs_charA.png"},
        ])
        sheets.update_control({"request_id": "req_qc_unknown", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r3 = runner.run_once()
        self.assertEqual(r3["action"], "failed")
        self.assertEqual(r3["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

    def test_missing_request_id_rejected_without_execution(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "request_id": "",
                    "job_id": "",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                },
            }
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext)
        res = runner.run_once()

        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_MISSING_REQUEST_ID)
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(sheets.get_control()["error_code"], ERR_MISSING_REQUEST_ID)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_run_rebuild_reject_draft_preserves_canonical_master_and_skills(self):
        before_master = copy.deepcopy(self.server.master)
        before_head = self.server.head["id"]
        sheets = self._make_sheets(
            initial_data={
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "preview_image": "2_Review_Images/old.png",
                        "decision": DECISION_LAYOUT_ONLY,
                        "revision_instruction": "却下される変更セリフ",
                        "reason_why": "テスト却下理由",
                        "target_skill": "Gemma4_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_rebuild_rej_1",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=MockExternalApiClient())
        r1 = runner.run_once()
        self.assertEqual(r1["action"], "completed")
        self.assertTrue(r1["detail"]["awaiting_approval"])
        self.assertEqual(len(self.server.commits), 0)
        self.assertIsNotNone(self.server.working_draft)

        sheets.update_control(
            {
                "request_id": "req_rebuild_rej_cancel",
                "action_trigger": TRIGGER_REJECT_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        r_rej = runner.run_once()
        self.assertEqual(r_rej["action"], "completed")
        self.assertTrue(r_rej["detail"]["rejected"])
        self.assertIsNone(self.server.working_draft)
        self.assertEqual(self.server.head["id"], before_head)
        self.assertEqual(self.server.master, before_master)
        self.assertEqual(sheets.list_skills(), [])
        self.assertEqual(sheets.list_reviews()[0]["preview_image"], "2_Review_Images/old.png")
        self.assertEqual(sheets.list_reviews()[0]["applied_revision"], "")

    def test_pending_approval_conflict_pc_restart_and_double_approve_idempotency(self):
        sheets = self._make_sheets(
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "request_id": "req_g4_restart",
                    "action_trigger": TRIGGER_RUN_GEMMA4,
                    "chunk_id": "chunk_01",
                    "job_status": STATUS_QUEUED,
                },
            }
        )
        runner1 = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf)
        r1 = runner1.run_once()
        self.assertEqual(r1["action"], "completed")
        self.assertTrue(r1["detail"]["awaiting_approval"])
        draft_v1 = r1["detail"]["draft_version"]
        draft_snapshot = copy.deepcopy(self.server.working_draft)
        pending_snapshot = (self.project_dir / ".manga" / "pending_approval.json").read_text(encoding="utf-8")

        # 1. Competing RUN_ENDPOINT while awaiting approval -> DRAFT_CONFLICT without overwriting Draft or pending metadata
        sheets.update_control(
            {
                "request_id": "req_compete_ep",
                "action_trigger": TRIGGER_RUN_ENDPOINT,
                "job_status": STATUS_QUEUED,
            }
        )
        r_comp = runner1.run_once()
        self.assertEqual(r_comp["action"], "failed")
        self.assertEqual(r_comp["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(self.server.working_draft, draft_snapshot)
        self.assertEqual((self.project_dir / ".manga" / "pending_approval.json").read_text(encoding="utf-8"), pending_snapshot)
        self.assertEqual(len(self.server.commits), 0)

        # 2. Simulate abrupt crash before state_store marked AWAITING_APPROVAL, followed by PC restart (new JobRunner)
        store = WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        store.upsert_job("req_g4_restart", {"status": STATUS_PROCESSING})
        sheets.update_control({"request_id": "req_g4_restart", "action_trigger": TRIGGER_IDLE, "job_status": STATUS_PROCESSING})

        runner_restarted = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf)
        idle_res = runner_restarted.run_once()
        self.assertEqual(idle_res["action"], "idle")
        self.assertEqual(store.get_job("req_g4_restart")["status"], STATUS_AWAITING_APPROVAL)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)

        # 3. Approve via new runner -> commits once
        sheets.update_control(
            {
                "request_id": "req_app_1",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        r_app1 = runner_restarted.run_once()
        self.assertEqual(r_app1["action"], "completed")
        self.assertTrue(r_app1["detail"]["approved"])
        self.assertEqual(len(self.server.commits), 1)
        head_after_app1 = self.server.head["id"]

        # 4a. Resend APPROVE_DRAFT with identical request_id -> idempotent_skip, zero extra commit
        sheets.update_control(
            {
                "request_id": "req_app_1",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        r_dup_same_id = runner_restarted.run_once()
        self.assertEqual(r_dup_same_id["action"], "idempotent_skip")
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(self.server.head["id"], head_after_app1)

        # 4b. Resend APPROVE_DRAFT with DIFFERENT request_id (mobile double-tap after completion) -> no error, zero extra commit
        sheets.update_control(
            {
                "request_id": "req_app_2_double_tap",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "expected_draft_version": draft_v1,
                "job_status": STATUS_QUEUED,
            }
        )
        r_dup_new_id = runner_restarted.run_once()
        self.assertEqual(r_dup_new_id["action"], "completed", r_dup_new_id)
        self.assertTrue(r_dup_new_id["detail"].get("already_approved"))
        self.assertTrue(r_dup_new_id["detail"].get("idempotent"))
        self.assertEqual(len(self.server.commits), 1)
        self.assertEqual(self.server.head["id"], head_after_app1)

        # 5. Reject a fresh draft and verify late APPROVE_DRAFT for that rejected version is blocked
        self.server.inject_draft("却下テスト用")
        rej_ver = self.server.working_draft["version"]
        sheets.update_control(
            {
                "request_id": "req_rej_2",
                "action_trigger": TRIGGER_REJECT_DRAFT,
                "expected_draft_version": rej_ver,
                "job_status": STATUS_QUEUED,
            }
        )
        r_rej2 = runner_restarted.run_once()
        self.assertEqual(r_rej2["action"], "completed")

        sheets.update_control(
            {
                "request_id": "req_late_app_on_rej",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "expected_draft_version": rej_ver,
                "job_status": STATUS_QUEUED,
            }
        )
        r_late = runner_restarted.run_once()
        self.assertEqual(r_late["action"], "failed")
        self.assertEqual(r_late["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(len(self.server.commits), 1)

    def test_run_endpoint_contract_blocks_dialogue_or_direction_note_tampering(self):
        runner = JobRunner(project_dir=self.project_dir, sheets=self._make_sheets(), mgf=self.mgf)
        before = sample_master()
        after_bad_dialogue = copy.deepcopy(before)
        after_bad_dialogue["pages"][0]["panels"][0]["dialogue"][0]["text"] = "勝手に改変"
        with self.assertRaises(Exception):
            runner._assert_endpoint_commit_contract(before, after_bad_dialogue, allowed_panel_ids=["p001_01"])

        after_bad_note = copy.deepcopy(before)
        after_bad_note["pages"][0]["panels"][0]["direction_note"] = "勝手に演出上書き"
        with self.assertRaises(Exception):
            runner._assert_endpoint_commit_contract(before, after_bad_note, allowed_panel_ids=["p001_01"])

        after_valid = copy.deepcopy(before)
        after_valid["pages"][0]["panels"][0]["asset"] = {"source": "manual", "locked": True, "file": "/assets/ok.png"}
        after_valid["pages"][0]["panels"][0]["direction_request"] = "視線を少し上げる"
        runner._assert_endpoint_commit_contract(before, after_valid, allowed_panel_ids=["p001_01"])

    def test_google_sheets_client_rejects_service_account_for_personal_drive(self):
        sa = GoogleServiceAccountProvider(sa_json_path=self.project_dir / "sa.json")
        with self.assertRaises(ValueError):
            GoogleSheetsDriveClient(spreadsheet_id="sheet123", drive_auth=sa)

    def test_google_oauth_refresh_and_expired_error_mock_http(self):
        client_file = self.project_dir / ".manga" / "credentials" / "client.json"
        token_file = self.project_dir / ".manga" / "credentials" / "token.json"
        client_file.parent.mkdir(parents=True, exist_ok=True)
        client_file.write_text(
            json.dumps(
                {
                    "installed": {
                        "client_id": "test-client-id",
                        "client_secret": "test-client-secret",
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                }
            ),
            encoding="utf-8",
        )
        token_file.write_text(
            json.dumps(
                {
                    "access_token": "expired_tok",
                    "refresh_token": "refresh_tok_1",
                    "expires_at": time.time() - 100,
                }
            ),
            encoding="utf-8",
        )

        class FakeResp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload

            def json(self):
                return self._payload

        class FakeSession:
            def __init__(self, responses):
                self.responses = list(responses)
                self.calls = []

            def post(self, url, data=None, timeout=None):
                self.calls.append((url, data))
                return self.responses.pop(0)

        # 1. Refresh succeeds
        sess = FakeSession([FakeResp(200, {"access_token": "fresh_tok_2", "expires_in": 3600})])
        provider = GoogleOAuthProvider(client_path=client_file, token_path=token_file, http_session=sess)
        tok = provider.get_access_token()
        self.assertEqual(tok, "fresh_tok_2")
        saved = json.loads(token_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["access_token"], "fresh_tok_2")

        # 2. Refresh fails with invalid_grant -> AuthExpiredError (non-retryable)
        sess2 = FakeSession([FakeResp(400, {"error": "invalid_grant"})])
        provider2 = GoogleOAuthProvider(client_path=client_file, token_path=token_file, http_session=sess2)
        with self.assertRaises(AuthExpiredError) as ctx:
            provider2.get_access_token(force_refresh=True)
        self.assertEqual(ctx.exception.error_code, ERR_AUTH_EXPIRED)
        self.assertFalse(ctx.exception.retryable)

    def test_google_sheets_drive_client_mock_http_roundtrip(self):
        class FakeAuth:
            supports_personal_drive_write = True

            def get_access_token(self, *, force_refresh=False):
                return "tok_mock"

        class FakeResp:
            def __init__(self, status_code, payload=None, content=b""):
                self.status_code = status_code
                self._payload = payload
                self.content = content if content else (json.dumps(payload).encode("utf-8") if payload is not None else b"")
                self.text = self.content.decode("utf-8", errors="replace")

            def json(self):
                return self._payload

        png_in = make_minimal_rgba_png(10, 10, (10, 20, 200, 255))
        png_out = make_minimal_rgba_png(10, 10, (200, 20, 20, 255))

        class MockGoogleHttp:
            def __init__(self):
                self.calls = []
                self.drive_folders = {("root_parent", "1_Queue_Images"): "dir_queue_img"}
                self.drive_files = {("dir_queue_img", "p001_01.previs_charA.png"): ("file_previs_1", png_in)}
                self.next_id = 100
                self.control_row = ["MAIN", "req_mock_1", "RUN_ENDPOINT", "QUEUED", "", "0", "", "", ""]

            def request(self, method, url, params=None, json=None, data=None, headers=None, timeout=None):
                self.calls.append((method, url, params))
                if "/v4/spreadsheets/sheet_abc/values/" in url:
                    if method == "GET" and "4_Control" in url:
                        return FakeResp(
                            200,
                            {
                                "values": [
                                    ["control_id", "request_id", "action_trigger", "job_status", "error_code", "retry_count", "error_log", "progress_message", "last_updated_at"],
                                    self.control_row,
                                ]
                            },
                        )
                    if method == "PUT" and "4_Control" in url:
                        self.control_row = json["values"][0]
                        return FakeResp(200, {"updatedCells": len(self.control_row)})
                if url == "https://www.googleapis.com/drive/v3/files/sheet_abc":
                    return FakeResp(200, {"id": "sheet_abc", "name": "TestSheet", "parents": ["root_parent"]})
                if url == "https://www.googleapis.com/drive/v3/files" and method == "GET":
                    q = (params or {}).get("q", "")
                    for (parent, name), fid in self.drive_folders.items():
                        if f"'{parent}' in parents" in q and f"name = '{name}'" in q and "mimeType = 'application/vnd.google-apps.folder'" in q:
                            return FakeResp(200, {"files": [{"id": fid, "name": name}]})
                    for (parent, name), (fid, _) in self.drive_files.items():
                        if f"'{parent}' in parents" in q and f"name = '{name}'" in q and "mimeType != 'application/vnd.google-apps.folder'" in q:
                            return FakeResp(200, {"files": [{"id": fid, "name": name}]})
                    return FakeResp(200, {"files": []})
                if url == "https://www.googleapis.com/drive/v3/files" and method == "POST":
                    self.next_id += 1
                    fid = f"dir_{self.next_id}"
                    self.drive_folders[(json["parents"][0], json["name"])] = fid
                    return FakeResp(200, {"id": fid, "name": json["name"]})
                if url.startswith("https://www.googleapis.com/drive/v3/files/") and (params or {}).get("alt") == "media":
                    target_fid = url.rsplit("/", 1)[-1]
                    for _, (fid, content) in self.drive_files.items():
                        if fid == target_fid:
                            return FakeResp(200, content=content)
                    return FakeResp(404, {"error": {"message": "Not found"}})
                if url == "https://www.googleapis.com/upload/drive/v3/files" and method == "POST":
                    self.next_id += 1
                    fid = f"file_{self.next_id}"
                    # Parse multipart metadata + binary payload minimally
                    parts = data.split(b"\r\n\r\n")
                    meta = __import__("json").loads(parts[1].split(b"\r\n--")[0].decode("utf-8"))
                    payload_bytes = parts[2].rsplit(b"\r\n--", 1)[0]
                    self.drive_files[(meta["parents"][0], meta["name"])] = (fid, payload_bytes)
                    return FakeResp(200, {"id": fid, "name": meta["name"]})
                if url.startswith("https://www.googleapis.com/upload/drive/v3/files/") and method == "PATCH":
                    target_fid = url.rsplit("/", 1)[-1]
                    for k, (fid, _) in list(self.drive_files.items()):
                        if fid == target_fid:
                            self.drive_files[k] = (fid, data)
                            return FakeResp(200, {"id": fid, "name": k[1]})
                return FakeResp(404, {"error": {"message": f"Unhandled {method} {url}"}})

        mock_http = MockGoogleHttp()
        client = GoogleSheetsDriveClient(spreadsheet_id="sheet_abc", drive_auth=FakeAuth(), http_session=mock_http)

        ctrl = client.get_control()
        self.assertEqual(ctrl["request_id"], "req_mock_1")
        client.update_control({"job_status": STATUS_COMPLETED, "action_trigger": TRIGGER_IDLE})
        self.assertEqual(client.get_control()["job_status"], STATUS_COMPLETED)

        # Download previs via AppSheet relative path
        got = client.download_image("1_Queue_Images/p001_01.previs_charA.png")
        self.assertEqual(got, png_in)

        # Upload review preview (auto-creates 2_Review_Images folder) and re-download
        rel = client.upload_image("2_Review_Images/p001_01_rev1.png", png_out)
        self.assertEqual(rel, "2_Review_Images/p001_01_rev1.png")
        self.assertEqual(client.download_image(rel), png_out)

        # Updating same file uses PATCH without duplicating
        png_out2 = make_minimal_rgba_png(10, 10, (20, 200, 20, 255))
        client.upload_image("2_Review_Images/p001_01_rev1.png", png_out2)
        self.assertEqual(client.download_image(rel), png_out2)


if __name__ == "__main__":
    unittest.main()
