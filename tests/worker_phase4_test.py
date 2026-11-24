"""Unit & integration tests for Phase 4 (Runpod -> Serial SAM -> Page Compose -> Drive).

All tests run 100% offline with zero GPU, zero real API billing, and zero network access.
"""
from __future__ import annotations

import base64
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from worker_sheets_job_test import FakeMgfServer, sample_master
from worker.external_api import (
    ExternalApiDefiniteError,
    ExternalApiUncertainError,
    ExternalDispatchResponse,
    MockExternalApiClient,
    make_minimal_rgba_png,
)
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import MockPageRenderer
from worker.runpod_client import RunpodQwenEditClient, build_panel_generation_payload, build_runpod_request_body, enforce_grayscale_png
from worker.sam_segmenter import (
    BasePanelSegmenter,
    LocalSamSegmenter,
    MockSamSegmenter,
    SegmentationError,
    inspect_png_header,
)
from worker.sheets_client import (
    DECISION_LAYOUT_ONLY,
    DECISION_REGEN,
    ERR_SAM_SEGMENTATION_ERROR,
    ERR_VALIDATION_ERROR,
    MockSheetsClient,
    QUEUE_DONE,
    QUEUE_READY,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_IDLE,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_REBUILD,
)


def _make_colored_png(width: int = 32, height: int = 32, rgb=(220, 40, 60)) -> bytes:
    im = Image.new("RGB", (width, height), rgb)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def json(self):
        return self._payload


class _FakeHttpSession:
    def __init__(self, handler):
        self._handler = handler
        self.requests = []

    def request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        return self._handler(method, url, kwargs)


def _two_page_master() -> dict:
    m = sample_master()
    # Add a second panel on page_001 and a second page_002
    p2 = copy.deepcopy(m["pages"][0]["panels"][0])
    p2["id"] = "p001_02"
    p2["layout"]["slot"] = 2
    p2["visual"]["character"] = "ren"
    p2["dialogue"][0]["id"] = "d001_02"
    p2["dialogue"][0]["speaker"] = "ren"

    p3 = copy.deepcopy(m["pages"][0]["panels"][0])
    p3["id"] = "p001_03"
    p3["layout"]["slot"] = 3
    p3["dialogue"][0]["id"] = "d001_03"
    m["pages"][0]["panels"] = [m["pages"][0]["panels"][0], p2, p3]

    page2 = copy.deepcopy(m["pages"][0])
    page2["id"] = "page_002"
    for idx, pnl in enumerate(page2["panels"], start=1):
        pnl["id"] = f"p002_0{idx}"
        pnl["dialogue"][0]["id"] = f"d002_0{idx}"
    m["pages"].append(page2)
    return m


class Phase4RunpodAndSamTests(unittest.TestCase):
    def test_runpod_client_opt_in_guard_prevents_accidental_billing(self):
        called = []
        sess = _FakeHttpSession(lambda *a: called.append(a))

        client_disabled = RunpodQwenEditClient(
            api_key="test_key",
            endpoint_id="ep_123",
            allow_live_api=False,
            require_env_opt_in=True,
            http_session=sess,
        )
        with self.assertRaises(ExternalApiDefiniteError):
            client_disabled.submit_panel_job("p001_01", {"prompt": "x", "input_images_b64": ["abc"]}, idempotency_key="k1")
        self.assertEqual(called, [])

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RUNPOD_ALLOW_LIVE_API", None)
            client_no_env = RunpodQwenEditClient(
                api_key="test_key",
                endpoint_id="ep_123",
                allow_live_api=True,
                require_env_opt_in=True,
                http_session=sess,
            )
            with self.assertRaises(ExternalApiDefiniteError):
                client_no_env.submit_panel_job("p001_01", {"prompt": "x", "input_images_b64": ["abc"]}, idempotency_key="k2")
        self.assertEqual(called, [])

    def test_runpod_client_single_and_multi_image_and_grayscale_guard(self):
        colored_png = _make_colored_png(48, 64, (230, 30, 50))
        colored_b64 = base64.b64encode(colored_png).decode("ascii")
        seen_bodies = []

        def _handler(method, url, kwargs):
            if method == "POST" and url.endswith("/run"):
                seen_bodies.append(kwargs["json"])
                return _FakeHttpResponse(200, {"id": f"rp_{len(seen_bodies)}", "status": "IN_QUEUE"})
            if method == "GET" and "/status/" in url:
                return _FakeHttpResponse(
                    200,
                    {
                        "id": url.rsplit("/", 1)[-1],
                        "status": "COMPLETED",
                        "workerId": "w_test",
                        "executionTime": 1234,
                        "output": {"data": [{"b64_json": colored_b64}]},
                    },
                )
            raise AssertionError(f"Unexpected request: {method} {url}")

        sess = _FakeHttpSession(_handler)
        client = RunpodQwenEditClient(
            api_key="rk_test",
            endpoint_id="ep_test",
            allow_live_api=True,
            require_env_opt_in=False,
            apply_grayscale_guard=True,
            http_session=sess,
        )

        # Single image -> /v1/images/edits
        r1 = client.submit_panel_job(
            "p001_01",
            {"panel_id": "p001_01", "prompt": "manga girl", "input_images_b64": [colored_b64]},
            idempotency_key="job:1",
        )
        self.assertEqual(r1.status, "SUBMITTED")
        self.assertEqual(r1.request_id, "rp_1")
        self.assertEqual(seen_bodies[0]["input"]["openai_route"], "/v1/images/edits")

        # Multi image -> /v1/chat/completions
        r2 = client.submit_panel_job(
            "p001_02",
            {"panel_id": "p001_02", "prompt": "two chars", "input_images_b64": [colored_b64, colored_b64]},
            idempotency_key="job:2",
        )
        self.assertEqual(r2.status, "SUBMITTED")
        self.assertEqual(seen_bodies[1]["input"]["openai_route"], "/v1/chat/completions")

        # Poll returns strictly grayscale PNG (max chroma == 0)
        polled = client.poll_request("rp_1")
        self.assertEqual(polled.status, "COMPLETED")
        self.assertGreater(polled.output["raw_max_rgb_chroma_before_grayscale_guard"], 0)
        out_bytes = base64.b64decode(polled.output["image_b64"])
        _, chroma_after, size_after = enforce_grayscale_png(out_bytes, apply_guard=False)
        self.assertEqual(chroma_after, 0)
        self.assertEqual(size_after, (48, 64))

    def test_runpod_client_error_classification_definite_vs_uncertain(self):
        img_b64 = base64.b64encode(_make_colored_png()).decode("ascii")
        payload = {"panel_id": "p001_01", "prompt": "test", "input_images_b64": [img_b64]}

        # 0 images -> definite non-retryable before network
        with self.assertRaises(ExternalApiDefiniteError) as ctx0:
            build_runpod_request_body({"panel_id": "p001_01", "prompt": "test", "input_images_b64": []})
        self.assertFalse(ctx0.exception.retryable)

        # HTTP 400 -> definite non-retryable
        c400 = RunpodQwenEditClient(
            api_key="k",
            endpoint_id="e",
            allow_live_api=True,
            require_env_opt_in=False,
            http_session=_FakeHttpSession(lambda *a: _FakeHttpResponse(400, text="bad payload")),
        )
        with self.assertRaises(ExternalApiDefiniteError) as ctx400:
            c400.submit_panel_job("p001_01", payload, idempotency_key="k400")
        self.assertFalse(ctx400.exception.retryable)

        # HTTP 429 -> definite retryable
        c429 = RunpodQwenEditClient(
            api_key="k",
            endpoint_id="e",
            allow_live_api=True,
            require_env_opt_in=False,
            http_session=_FakeHttpSession(lambda *a: _FakeHttpResponse(429, text="rate limit")),
        )
        with self.assertRaises(ExternalApiDefiniteError) as ctx429:
            c429.submit_panel_job("p001_01", payload, idempotency_key="k429")
        self.assertTrue(ctx429.exception.retryable)

        # HTTP 502 / Timeout -> UNCERTAIN (forbid resend!)
        c502 = RunpodQwenEditClient(
            api_key="k",
            endpoint_id="e",
            allow_live_api=True,
            require_env_opt_in=False,
            http_session=_FakeHttpSession(lambda *a: _FakeHttpResponse(502, text="bad gateway")),
        )
        with self.assertRaises(ExternalApiUncertainError):
            c502.submit_panel_job("p001_01", payload, idempotency_key="k502")

        def _raise_timeout(*a):
            raise TimeoutError("read timed out")

        cto = RunpodQwenEditClient(
            api_key="k",
            endpoint_id="e",
            allow_live_api=True,
            require_env_opt_in=False,
            http_session=_FakeHttpSession(_raise_timeout),
        )
        with self.assertRaises(ExternalApiUncertainError):
            cto.submit_panel_job("p001_01", payload, idempotency_key="kto")

    def test_local_sam_strict_validation_forbids_silent_mock_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_model = Path(tmp) / "does_not_exist.onnx"
            seg = LocalSamSegmenter(
                python_executable=Path(sys.executable),
                anime_seg_path=missing_model,
                yolo_path=missing_model,
            )
            with self.assertRaises(SegmentationError) as ctx:
                seg.segment_panel(make_minimal_rgba_png(32, 32), panel_id="p001_01", character_ids=["mio"])
            self.assertEqual(ctx.exception.error_code, ERR_SAM_SEGMENTATION_ERROR)
            self.assertFalse(ctx.exception.retryable)


class Phase4PipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project_dir = Path(self.tmp.name)
        self.fake_server = FakeMgfServer()
        self.fake_server.master = _two_page_master()
        self.base_url = self.fake_server.start()
        self.mgf = MgfBridge(self.base_url)

    def tearDown(self):
        self.fake_server.stop()
        self.tmp.cleanup()

    def test_multi_panel_parallel_runpod_serial_sam_layers_and_affected_pages_only(self):
        drive_dir = self.project_dir / "mock_drive"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.all.png").write_bytes(_make_colored_png(48, 56, (20, 150, 200)))
        for name in ("p001_01.a.png", "p001_01.b.png", "p001_02.a.png"):
            (drive_dir / "1_Queue_Images" / name).write_bytes(_make_colored_png(40, 48, (100, 110, 120)))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "previs_all": "1_Queue_Images/p001_01.all.png",
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.a.png",
                        "charB_id": "ren",
                        "previs_charB": "1_Queue_Images/p001_01.b.png",
                        "status": QUEUE_READY,
                    },
                    {
                        "panel_id": "p001_02",
                        "page_id": "page_001",
                        "requires_previs": True,
                        "previs_mode": "single",
                        "charA_id": "ren",
                        "previs_charA": "1_Queue_Images/p001_02.a.png",
                        "status": QUEUE_READY,
                    },
                ],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_phase4_batch_01",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            },
        )

        # Track parallel Runpod execution
        rp_lock = threading.Lock()
        rp_active = 0
        rp_max_concurrent = 0

        def _slow_submit(panel_id, payload, idempotency_key):
            nonlocal rp_active, rp_max_concurrent
            with rp_lock:
                rp_active += 1
                rp_max_concurrent = max(rp_max_concurrent, rp_active)
            time.sleep(0.08)
            with rp_lock:
                rp_active -= 1
            png = _make_colored_png(48, 64, (80, 80, 85))
            return ExternalDispatchResponse(
                request_id=f"rp_{panel_id}",
                status="COMPLETED",
                output={"panel_id": panel_id, "image_b64": base64.b64encode(png).decode("ascii")},
            )

        ext = MockExternalApiClient(submit_behavior=_slow_submit)
        sam = MockSamSegmenter()
        renderer = MockPageRenderer()

        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=renderer,
            runpod_max_workers=2,
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertEqual(set(res["detail"]["processed_panels"]), {"p001_01", "p001_02"})

        # Runpod ran in parallel, SAM ran strictly serially (concurrency == 1)
        self.assertGreaterEqual(rp_max_concurrent, 2)
        self.assertEqual(sam.max_observed_concurrency, 1)
        self.assertEqual(len(sam.calls), 2)

        # p001_01 has 2 characters -> 2 character layers + 1 background layer
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        self.assertTrue(p1["asset"]["locked"])
        self.assertTrue(p1["asset"]["file"].startswith("/assets/worker_p001_01_mio_"))
        char_layers = [l for l in p1["layers"] if l["type"] == "character"]
        self.assertEqual([l["character_id"] for l in char_layers], ["mio", "ren"])
        self.assertTrue(all(l["asset_locked"] and not l["locked"] and l["frame_aligned"] for l in char_layers))

        # Provenance saved under .manga/sam_provenance/
        prov_path = Path(res["detail"]["sam_provenance"]["p001_01"])
        self.assertTrue(prov_path.exists())
        prov_doc = json.loads(prov_path.read_text(encoding="utf-8"))
        self.assertEqual(len(prov_doc["layers"]), 2)
        self.assertTrue(prov_doc["layers"][0]["mask_file"].endswith("_mask.png"))

        # Only page_001 was rendered (page_002 was NOT touched!)
        self.assertEqual(len(renderer.calls), 1)
        self.assertEqual(renderer.calls[0]["page_ids"], ["page_001"])
        self.assertIn("page_001", res["detail"]["uploaded_page_files"])
        self.assertNotIn("page_002", res["detail"]["uploaded_page_files"])

        # Both review rows point to valid PNGs in 2_Review_Images/
        reviews = {r["panel_id"]: r for r in sheets.list_reviews()}
        for pid in ("p001_01", "p001_02"):
            self.assertTrue(reviews[pid]["preview_image"].startswith(f"2_Review_Images/{pid}_"))
            png_bytes = sheets.download_image(reviews[pid]["preview_image"])
            inspect_png_header(png_bytes, require_alpha=False)

        # Queue rows marked Done; group row prioritizes previs_all as preview_image
        q_by_id = {r["panel_id"]: r for r in sheets.list_queue()}
        self.assertEqual(q_by_id["p001_01"]["status"], QUEUE_DONE)
        self.assertEqual(q_by_id["p001_01"]["preview_image"], "1_Queue_Images/p001_01.all.png")
        self.assertEqual(q_by_id["p001_02"]["status"], QUEUE_DONE)
        self.assertEqual(q_by_id["p001_02"]["preview_image"], "1_Queue_Images/p001_02.a.png")

    def test_group_panel_generation_payload_prioritizes_previs_all_first_before_sheets_and_previs_char(self):
        m = _two_page_master()
        panel = m["pages"][0]["panels"][0]
        sheet_mio = self.project_dir / "mio_sheet.png"
        sheet_ren = self.project_dir / "ren_sheet.png"
        sheet_mio.write_bytes(_make_colored_png(32, 32, (200, 10, 10)))
        sheet_ren.write_bytes(_make_colored_png(32, 32, (10, 10, 200)))

        previs_all_bytes = _make_colored_png(48, 48, (10, 200, 50))
        previs_a_bytes = _make_colored_png(48, 48, (150, 150, 10))
        previs_b_bytes = _make_colored_png(48, 48, (150, 10, 150))

        # Deliberately pass previs_charA before previs_all to verify ordering still puts previs_all FIRST
        uploaded_refs = [
            {"path": "master/references/p001_01/a.png", "role": "previs_char", "character_id": "mio"},
            {"path": "master/references/p001_01/all.png", "role": "previs_all", "character_id": None},
            {"path": "master/references/p001_01/b.png", "role": "previs_char", "character_id": "ren"},
        ]
        payload = build_panel_generation_payload(
            master=m,
            panel=panel,
            panel_id="p001_01",
            character_ids=["mio", "ren"],
            uploaded_refs=uploaded_refs,
            ref_image_bytes=[previs_a_bytes, previs_all_bytes, previs_b_bytes],
            character_sheets={"mio": sheet_mio, "ren": sheet_ren},
            direction_request="二人の視線距離を強調",
            previs_mode="group",
        )
        roles = payload["input_image_roles"]
        self.assertEqual(roles[0]["role"], "previs_all")
        self.assertEqual(roles[0]["priority"], "primary_composition")
        self.assertEqual(roles[1]["role"], "character_sheet")
        self.assertEqual(roles[2]["role"], "character_sheet")
        self.assertEqual(roles[3]["role"], "previs_char")
        self.assertEqual(roles[3]["priority"], "auxiliary_pose")
        self.assertIn("Image 1 is PRIMARY COMPOSITION AUTHORITY (previs_all)", payload["prompt"])
        self.assertIn("AUXILIARY pose hint", payload["prompt"])
        self.assertIn("二人の視線距離を強調", payload["prompt"])

    def test_run_rebuild_layout_only_skips_runpod_and_sam_and_recomposes_only_affected_page(self):
        drive_dir = self.project_dir / "mock_drive_layout"
        drive_dir.mkdir(parents=True, exist_ok=True)
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_layout.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_LAYOUT_ONLY,
                        "revision_instruction": "……今だけは、聞いてほしい。",
                        "reason_why": "間を強調して視線誘導を改善",
                        "target_skill": "Gemma4_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_layout_only_p4",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        ext = MockExternalApiClient()
        sam = MockSamSegmenter()
        renderer = MockPageRenderer()

        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=renderer,
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)

        # Zero external API calls and zero SAM calls for layout-only edit!
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(len(sam.calls), 0)

        # Draft page_001 was already recomposed and uploaded to Drive for smartphone inspection, before HEAD commits
        self.assertEqual(len(renderer.calls), 1)
        self.assertEqual(renderer.calls[0]["page_ids"], ["page_001"])
        reviews = sheets.list_reviews()
        self.assertTrue(reviews[0]["preview_image"].startswith("2_Review_Images/p001_01_"))
        self.assertEqual(reviews[0]["applied_revision"], "")
        self.assertEqual(len(self.fake_server.commits), 0)

        sheets.update_control(
            {
                "request_id": "req_layout_only_p4_approve",
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        res_app = runner.run_once()
        self.assertEqual(res_app["action"], "completed", res_app)
        self.assertTrue(res_app["detail"]["approved"])
        self.assertEqual(len(self.fake_server.commits), 1)
        self.assertEqual(
            self.fake_server.master["pages"][0]["panels"][0]["dialogue"][0]["text"],
            "……今だけは、聞いてほしい。",
        )
        reviews_after = sheets.list_reviews()
        self.assertTrue(reviews_after[0]["applied_revision"])

    def test_sam_failure_stops_safely_with_error_code_and_no_commit(self):
        class _FailingSam(BasePanelSegmenter):
            def segment_panel(self, image_bytes, *, panel_id, character_ids):
                raise SegmentationError(f"Simulated SAM weight missing for {panel_id}")

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_sam_fail.json",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "page_id": "page_001", "status": QUEUE_READY}],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_sam_fail_01",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        before_head = self.fake_server.head["id"]
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            segmenter=_FailingSam(),
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_SAM_SEGMENTATION_ERROR)
        self.assertEqual(self.fake_server.head["id"], before_head)
        ctrl = sheets.get_control()
        self.assertEqual(ctrl["job_status"], STATUS_FAILED)
        self.assertEqual(ctrl["error_code"], ERR_SAM_SEGMENTATION_ERROR)
        self.assertEqual(ctrl["action_trigger"], TRIGGER_IDLE)

    def test_three_characters_pipeline_previs_all_first_then_sheets_and_all_three_sam_layers(self):
        self.fake_server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "long hair"},
            {"id": "nagi", "name": "凪", "prompt": "silver short hair"},
            {"id": "mio", "name": "澪", "prompt": "short bob hair"},
        ]
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["dialogue"][0]["speaker"] = "emi"
        p1["character_ids"] = ["emi", "nagi", "mio"]

        drive_dir = self.project_dir / "drive_3char"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.all.png").write_bytes(_make_colored_png(48, 56, (10, 210, 80)))
        for name, rgb in (("emi", (200, 30, 30)), ("nagi", (30, 200, 30)), ("mio", (30, 30, 200))):
            (drive_dir / "1_Queue_Images" / f"p001_01.{name}.png").write_bytes(_make_colored_png(40, 48, rgb))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_3char.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "character_ids": "emi,nagi,mio",
                        "character_names": "エミ・凪・澪",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "previs_all": "1_Queue_Images/p001_01.all.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_QUEUE_CHARACTERS: [
                    {"entry_id": "p001_01__emi", "panel_id": "p001_01", "character_id": "emi", "character_name": "エミ", "previs_image": "1_Queue_Images/p001_01.emi.png"},
                    {"entry_id": "p001_01__nagi", "panel_id": "p001_01", "character_id": "nagi", "character_name": "凪", "previs_image": "1_Queue_Images/p001_01.nagi.png"},
                    {"entry_id": "p001_01__mio", "panel_id": "p001_01", "character_id": "mio", "character_name": "澪", "previs_image": "1_Queue_Images/p001_01.mio.png"},
                ],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_phase4_3char_01",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        captured_payloads = []

        def _capture_submit(panel_id, payload, idempotency_key):
            captured_payloads.append(payload)
            png = _make_colored_png(48, 64, (85, 85, 90))
            return ExternalDispatchResponse(
                request_id=f"rp_{panel_id}_3c",
                status="COMPLETED",
                output={"panel_id": panel_id, "image_b64": base64.b64encode(png).decode("ascii")},
            )

        ext = MockExternalApiClient(submit_behavior=_capture_submit)
        sam = MockSamSegmenter()
        renderer = MockPageRenderer()
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=renderer,
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)

        roles = captured_payloads[0]["input_image_roles"]
        self.assertEqual(roles[0]["role"], "previs_all")
        self.assertEqual([r["character_id"] for r in roles[1:]], ["emi", "nagi", "mio"])
        self.assertEqual(sam.calls[0]["character_ids"], ["emi", "nagi", "mio"])

        char_layers = [l for l in self.fake_server.master["pages"][0]["panels"][0]["layers"] if l["type"] == "character"]
        self.assertEqual([l["character_id"] for l in char_layers], ["emi", "nagi", "mio"])
        self.assertEqual(sheets.list_queue()[0]["character_names"], "エミ・凪・澪")

    def test_separated_coupling_mode_dispatches_per_character_with_char_previs_and_single_sam(self):
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["coupling_mode"] = "separated"
        p1["character_ids"] = ["mio", "ren"]
        p1["layer_prompts"] = {
            "mio": "mio standing calmly on right side, isolated cutout",
            "ren": "ren looking surprised on left side, isolated cutout",
        }

        drive_dir = self.project_dir / "drive_sep"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        previs_mio = _make_colored_png(40, 48, (200, 30, 30))
        previs_ren = _make_colored_png(40, 48, (30, 30, 200))
        (drive_dir / "1_Queue_Images" / "p001_01.mio.png").write_bytes(previs_mio)
        (drive_dir / "1_Queue_Images" / "p001_01.ren.png").write_bytes(previs_ren)

        sheet_mio = self.project_dir / "sheet_mio.png"
        sheet_ren = self.project_dir / "sheet_ren.png"
        sheet_mio.write_bytes(_make_colored_png(32, 32, (220, 100, 100)))
        sheet_ren.write_bytes(_make_colored_png(32, 32, (100, 100, 220)))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_sep.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "character_ids": "mio,ren",
                        "requires_previs": True,
                        "previs_mode": "single",
                        "coupling_mode": "separated",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_QUEUE_CHARACTERS: [
                    {"entry_id": "p001_01__mio", "panel_id": "p001_01", "character_id": "mio", "character_name": "美緒", "previs_image": "1_Queue_Images/p001_01.mio.png"},
                    {"entry_id": "p001_01__ren", "panel_id": "p001_01", "character_id": "ren", "character_name": "蓮", "previs_image": "1_Queue_Images/p001_01.ren.png"},
                ],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_sep_multi_01",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            },
        )

        captured_payloads = []

        def _capture(panel_id, payload, idempotency_key):
            captured_payloads.append(payload)
            png = _make_colored_png(48, 64, (70, 70, 75))
            return ExternalDispatchResponse(
                request_id=f"rp_{panel_id}_{'_'.join(payload['character_ids'])}",
                status="COMPLETED",
                output={"panel_id": panel_id, "image_b64": base64.b64encode(png).decode("ascii")},
            )

        ext = MockExternalApiClient(submit_behavior=_capture)
        sam = MockSamSegmenter()
        renderer = MockPageRenderer()
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=renderer,
            character_sheets={"mio": sheet_mio, "ren": sheet_ren},
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)

        # Two separate per-character generation dispatches, each receiving ONLY its own sheet & previs_char
        self.assertEqual(len(captured_payloads), 2)
        by_cid = {p["character_ids"][0]: p for p in captured_payloads}
        self.assertEqual(set(by_cid.keys()), {"mio", "ren"})
        for cid in ("mio", "ren"):
            pl = by_cid[cid]
            self.assertEqual(pl["character_ids"], [cid])
            role_cids = [r["character_id"] for r in pl["input_image_roles"]]
            self.assertEqual(set(role_cids), {cid})
            self.assertIn(f"{cid} ", pl["prompt"])

        # SAM executed serially once per character with single character_id
        self.assertEqual([c["character_ids"] for c in sam.calls], [["mio"], ["ren"]])

        # Resulting character layers are independent (has_occlusion=False) and deterministically bound
        char_layers = [l for l in self.fake_server.master["pages"][0]["panels"][0]["layers"] if l["type"] == "character"]
        self.assertEqual([l["character_id"] for l in char_layers], ["mio", "ren"])
        self.assertTrue(all(not l.get("has_occlusion") for l in char_layers))

    def test_locked_character_layer_survives_run_endpoint_while_unlocked_character_regenerates(self):
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["coupling_mode"] = "separated"
        p1["character_ids"] = ["mio", "ren"]
        p1["layer_prompts"] = {"mio": "mio locked pose", "ren": "ren new pose"}
        p1["layers"] = [
            {"id": "background", "type": "background", "transform": {"x": 0, "y": 0, "scale": 1, "flip": False, "z": 0}, "clip": "panel"},
            {"id": "char_mio", "type": "character", "character_id": "mio", "source": "manual", "asset": "/assets/manual_mio_locked.png", "transform": {"x": 0.6, "y": 0.0, "scale": 1.2, "flip": False, "z": 1}, "clip": "panel", "locked": True},
            {"id": "char_ren", "type": "character", "character_id": "ren", "source": "generated", "asset": None, "transform": {"x": 0.2, "y": 0.0, "scale": 1.0, "flip": False, "z": 2}, "clip": "panel", "locked": False},
        ]

        drive_dir = self.project_dir / "drive_locked"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.mio.png").write_bytes(_make_colored_png(40, 48, (200, 30, 30)))
        (drive_dir / "1_Queue_Images" / "p001_01.ren.png").write_bytes(_make_colored_png(40, 48, (30, 30, 200)))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_locked.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "character_ids": "mio,ren",
                        "requires_previs": True,
                        "previs_mode": "single",
                        "coupling_mode": "separated",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_QUEUE_CHARACTERS: [
                    {"entry_id": "p001_01__mio", "panel_id": "p001_01", "character_id": "mio", "character_name": "美緒", "previs_image": "1_Queue_Images/p001_01.mio.png"},
                    {"entry_id": "p001_01__ren", "panel_id": "p001_01", "character_id": "ren", "character_name": "蓮", "previs_image": "1_Queue_Images/p001_01.ren.png"},
                ],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_locked_sep_01",
                    "action_trigger": TRIGGER_RUN_ENDPOINT,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        captured_cids = []

        def _capture_unlocked(panel_id, payload, idempotency_key):
            captured_cids.append(payload["character_ids"])
            png = _make_colored_png(48, 64, (90, 90, 95))
            return ExternalDispatchResponse(
                request_id=f"rp_{panel_id}_unlocked",
                status="COMPLETED",
                output={"panel_id": panel_id, "image_b64": base64.b64encode(png).decode("ascii")},
            )

        ext = MockExternalApiClient(submit_behavior=_capture_unlocked)
        sam = MockSamSegmenter()
        renderer = MockPageRenderer()
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=renderer,
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)

        # Only unlocked character `ren` was generated & segmented; locked `mio` was skipped
        self.assertEqual(captured_cids, [["ren"]])
        self.assertEqual([c["character_ids"] for c in sam.calls], [["ren"]])
        layers_by_cid = {
            l["character_id"]: l
            for l in self.fake_server.master["pages"][0]["panels"][0]["layers"]
            if l["type"] == "character"
        }
        self.assertEqual(layers_by_cid["mio"]["asset"], "/assets/manual_mio_locked.png")
        self.assertTrue(layers_by_cid["mio"]["locked"])
        self.assertTrue(layers_by_cid["ren"]["asset"].startswith("/assets/worker_p001_01_ren_"))

        # Subsequent RUN_ENDPOINT when ALL layers are locked makes 0 external API calls
        sheets.update_queue_row("p001_01", {"status": QUEUE_READY})
        sheets.update_control({"request_id": "req_locked_all_skip", "action_trigger": TRIGGER_RUN_ENDPOINT})
        res2 = runner.run_once()
        self.assertEqual(res2["action"], "completed", res2)
        self.assertEqual(len(captured_cids), 1)
        self.assertEqual(len(sam.calls), 1)

    def test_per_character_locked_protection_regenerates_only_target_character_and_protects_siblings(self):
        self.fake_server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "black hair"},
            {"id": "nagi", "name": "凪", "prompt": "silver short hair"},
            {"id": "mio", "name": "澪", "prompt": "brown bob"},
        ]
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["character_ids"] = ["emi", "nagi", "mio"]
        p1["coupling_mode"] = "separated"
        p1["asset"] = {"source": "manual", "locked": True, "file": "/assets/emi_panel_v1.png"}
        p1["layers"] = [
            {"id": "background", "type": "background", "transform": {"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}, "clip": "panel"},
            {"id": "char_emi", "type": "character", "character_id": "emi", "source": "manual", "asset": "/assets/emi_v1.png", "transform": {"x": 0.2, "y": 0.0, "scale": 1.0, "flip": False, "z": 1}, "clip": "panel", "locked": True},
            {"id": "char_nagi", "type": "character", "character_id": "nagi", "source": "manual", "asset": "/assets/nagi_v1.png", "transform": {"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": 2}, "clip": "panel", "locked": True},
            {"id": "char_mio", "type": "character", "character_id": "mio", "source": "manual", "asset": "/assets/mio_v1.png", "transform": {"x": 0.8, "y": 0.0, "scale": 1.0, "flip": False, "z": 3}, "clip": "panel", "locked": True},
        ]
        p1["layer_prompts"] = {
            "emi": "emi smiling calm",
            "nagi": "nagi tense gaze",
            "mio": "mio looking away",
        }
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_per_char_lock.json",
            drive_dir=self.project_dir / "drive_per_char",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "page_id": "page_001", "coupling_mode": "separated", "status": QUEUE_DONE}],
                TAB_QUEUE_CHARACTERS: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "target_character_id": "nagi",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "凪だけ視線を厳しく修正",
                        "reason_why": "",
                        "target_skill": "今回のみ",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_target_nagi_only",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        captured_cids = []

        def _capture(panel_id, payload, idempotency_key):
            captured_cids.append(list(payload["character_ids"]))
            png = _make_colored_png(48, 64, (40, 180, 90))
            return ExternalDispatchResponse(
                request_id=f"rp_{panel_id}_{payload['character_ids'][0]}",
                status="COMPLETED",
                output={"panel_id": panel_id, "image_b64": base64.b64encode(png).decode("ascii")},
            )

        ext = MockExternalApiClient(submit_behavior=_capture)
        sam = MockSamSegmenter()
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.fake_server_mgf if hasattr(self, "fake_server_mgf") else self.mgf,
            external_api=ext,
            segmenter=sam,
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        # External API and SAM MUST run ONLY for `nagi`, NEVER for locked siblings `emi` or `mio`!
        self.assertEqual(captured_cids, [["nagi"]])
        self.assertEqual([c["character_ids"] for c in sam.calls], [["nagi"]])
        # Canonical master stays completely untouched before APPROVE_DRAFT
        self.assertEqual(len(self.fake_server.commits), 0)

        # Reject once -> verify canonical master and locked nagi stay at v1
        sheets.update_control({"request_id": "req_target_nagi_rej", "action_trigger": TRIGGER_REJECT_DRAFT})
        r_rej = runner.run_once()
        self.assertTrue(r_rej["detail"]["rejected"])
        self.assertEqual(self.fake_server.master["pages"][0]["panels"][0]["layers"][2]["asset"], "/assets/nagi_v1.png")

        # Re-run targeting `nagi` and then approve
        sheets.update_control({"request_id": "req_target_nagi_retry", "action_trigger": TRIGGER_RUN_REBUILD})
        r2 = runner.run_once()
        self.assertTrue(r2["detail"]["awaiting_approval"])
        sheets.update_control({"request_id": "req_target_nagi_approve", "action_trigger": TRIGGER_APPROVE_DRAFT})
        r_app = runner.run_once()
        self.assertTrue(r_app["detail"]["approved"])

        final_p1 = self.fake_server.master["pages"][0]["panels"][0]
        # panel.asset belongs to `emi` (visual.character) -> MUST remain locked at `/assets/emi_panel_v1.png`!
        self.assertEqual(final_p1["asset"]["file"], "/assets/emi_panel_v1.png")
        layers_by_cid = {l["character_id"]: l for l in final_p1["layers"] if l["type"] == "character"}
        self.assertEqual([l["character_id"] for l in final_p1["layers"] if l["type"] == "character"], ["emi", "nagi", "mio"])
        self.assertEqual(layers_by_cid["emi"]["asset"], "/assets/emi_v1.png")
        self.assertEqual(layers_by_cid["emi"]["transform"]["z"], 1)
        self.assertTrue(layers_by_cid["nagi"]["asset"].startswith("/assets/worker_p001_01_nagi_"))
        self.assertEqual(layers_by_cid["nagi"]["transform"]["z"], 2)
        self.assertEqual(layers_by_cid["mio"]["asset"], "/assets/mio_v1.png")
        self.assertEqual(layers_by_cid["mio"]["transform"]["z"], 3)

    def test_multi_locked_panel_without_target_character_id_stops_safely(self):
        self.fake_server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "black hair"},
            {"id": "nagi", "name": "凪", "prompt": "silver short hair"},
        ]
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["character_ids"] = ["emi", "nagi"]
        p1["coupling_mode"] = "separated"
        p1["layers"] = [
            {"id": "char_emi", "type": "character", "character_id": "emi", "asset": "/assets/emi_v1.png", "locked": True},
            {"id": "char_nagi", "type": "character", "character_id": "nagi", "asset": "/assets/nagi_v1.png", "locked": True},
        ]
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_ambig_lock.json",
            drive_dir=self.project_dir / "drive_ambig",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "page_id": "page_001", "coupling_mode": "separated", "status": QUEUE_DONE}],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "target_character_id": "",  # Missing target character ID when 2 locked chars exist!
                        "decision": DECISION_REGEN,
                        "revision_instruction": "表情修正",
                        "applied_revision": "",
                    }
                ],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_ambig_locked_01",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        ext = MockExternalApiClient()
        sam = MockSamSegmenter()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext, segmenter=sam)
        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(len(sam.calls), 0)
        self.assertEqual(len(self.fake_server.commits), 0)

    def test_coupled_panel_blocks_partial_character_target_protecting_locked_siblings(self):
        self.fake_server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "black hair"},
            {"id": "nagi", "name": "凪", "prompt": "silver short hair"},
        ]
        p1 = self.fake_server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["character_ids"] = ["emi", "nagi"]
        p1["coupling_mode"] = "coupled"
        p1["asset"] = {"source": "manual", "locked": True, "file": "/assets/coupled_v1.png"}
        p1["layers"] = [
            {"id": "char_emi", "type": "character", "character_id": "emi", "asset": "/assets/emi_c1.png", "locked": True},
            {"id": "char_nagi", "type": "character", "character_id": "nagi", "asset": "/assets/nagi_c1.png", "locked": True},
        ]
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_coupled_protect.json",
            drive_dir=self.project_dir / "drive_coupled_protect",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "page_id": "page_001", "coupling_mode": "coupled", "status": QUEUE_DONE}],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "target_character_id": "emi",  # Coupled panel + locked nagi -> MUST block partial unlock!
                        "decision": DECISION_REGEN,
                        "revision_instruction": "エミだけ直す",
                        "applied_revision": "",
                    }
                ],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "req_coupled_partial_block",
                    "action_trigger": TRIGGER_RUN_REBUILD,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        ext = MockExternalApiClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, external_api=ext, page_renderer=MockPageRenderer())
        r_block = runner.run_once()
        self.assertEqual(r_block["action"], "failed")
        self.assertEqual(r_block["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(ext.submit_calls), 0)

        # Explicitly specifying ALL allows regenerating the coupled panel safely -> staged for approval
        sheets.upsert_review_row("p001_01", {"target_character_id": "ALL"})
        sheets.update_control({"request_id": "req_coupled_all_ok", "action_trigger": TRIGGER_RUN_REBUILD})
        r_all = runner.run_once()
        self.assertEqual(r_all["action"], "completed", r_all)
        self.assertTrue(r_all["detail"]["awaiting_approval"])
        self.assertEqual(len(ext.submit_calls), 1)


if __name__ == "__main__":
    unittest.main()
