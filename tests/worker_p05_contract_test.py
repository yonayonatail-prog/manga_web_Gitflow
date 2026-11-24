"""P0.5 contract & fault-injection tests (Python Worker side):
1. Lock responsibility separation (`layer.locked` vs `layer.asset_locked`) + safe legacy migration fallback.
2. Zero-fabrication Gemma 4 `next_state` reconstruction after PC human edits (layout-only, v1.0, v1.2).
3. Real Studio server + Worker E2E: PC Studio approval -> Phase 2 Sheets sync failure -> retryable outbox completion.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from worker.external_api import MockExternalApiClient
from worker.gemma4_bridge import (
    Gemma4StateStore,
    MockGemma4DirectorClient,
    extract_narrative_panel_snapshot,
    reconcile_gemma4_state_after_human_edit,
    run_gemma4_chunk_pipeline,
)
from worker.gemma4_compiler import is_layer_asset_locked, migrate_master_layer_locks
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import MockPageRenderer
from worker.sam_segmenter import MockSamSegmenter
from worker.sheets_client import (
    MockSheetsClient,
    QUEUE_READY,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_GEMMA4,
    TRIGGER_RUN_REBUILD,
    SheetsApiError,
)
from worker.state_store import WorkerStateStore

from worker_sheets_job_test import FakeMgfServer, sample_master


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_real_studio(project_dir: Path) -> tuple[subprocess.Popen, str]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env["MANGA_PROJECT_DIR"] = str(project_dir)
    env["HOST"] = "127.0.0.1"
    env["PORT"] = str(port)
    proc = subprocess.Popen(
        ["node", str(ROOT / "server" / "index.mjs")],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.time() + 25.0
    while time.time() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=5)
            raise RuntimeError(f"Studio exited early ({proc.returncode}): {out.decode(errors='replace')}\n{err.decode(errors='replace')}")
        try:
            with urllib.request.urlopen(base + "/api/state", timeout=1.0) as resp:
                if resp.status == 200:
                    return proc, base
        except Exception:
            time.sleep(0.15)
    proc.terminate()
    raise TimeoutError("Studio failed to boot within 25s")


class TestP05Contracts(unittest.TestCase):
    def test_lock_separation_and_legacy_migration_contract(self) -> None:
        master = sample_master()
        panel = master["pages"][0]["panels"][0]
        panel["asset"] = {"source": "manual", "locked": False, "file": None}
        panel["layers"] = [
            {"id": "bg", "type": "background", "transform": {"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}, "clip": "panel"},
            # UI locked=True, AI asset_locked=False -> MUST NOT be AI-protected
            {"id": "char_yui", "type": "character", "character_id": "yui", "source": "manual", "asset": "/assets/yui_old.png", "transform": {"x": 0.3, "y": 0.0, "scale": 1.0, "flip": False, "z": 1}, "clip": "panel", "locked": True, "asset_locked": False},
            # UI locked=False, AI asset_locked=True -> MUST be AI-protected while movable in UI
            {"id": "char_ren", "type": "character", "character_id": "ren", "source": "manual", "asset": "/assets/ren_keep.png", "transform": {"x": 0.6, "y": 0.0, "scale": 1.0, "flip": False, "z": 2}, "clip": "panel", "locked": False, "asset_locked": True},
            # Legacy layer (asset_locked absent, locked=True + asset) -> MUST stay safely protected
            {"id": "char_legacy", "type": "character", "character_id": "yui", "source": "manual", "asset": "/assets/legacy.png", "transform": {"x": 0.8, "y": 0.0, "scale": 1.0, "flip": False, "z": 3}, "clip": "panel", "locked": True},
        ]

        self.assertFalse(is_layer_asset_locked(panel, panel["layers"][1]))
        self.assertTrue(is_layer_asset_locked(panel, panel["layers"][2]))
        self.assertTrue(is_layer_asset_locked(panel, panel["layers"][3]))

        migrated = migrate_master_layer_locks(master)
        self.assertEqual(migrated, 1)
        self.assertTrue(panel["layers"][3]["asset_locked"])
        self.assertTrue(panel["layers"][3]["locked"])
        # Unlocking UI position after migration must keep AI protection intact
        panel["layers"][3]["locked"] = False
        self.assertTrue(is_layer_asset_locked(panel, panel["layers"][3]))

    def test_worker_regenerates_ui_locked_unprotected_char_while_preserving_asset_locked_char(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            server = FakeMgfServer()
            panel = server.master["pages"][0]["panels"][0]
            panel["coupling_mode"] = "separated"
            panel["character_ids"] = ["mio", "ren"]
            panel["asset"] = {"source": "generated", "locked": False, "file": None}
            panel["layers"] = [
                {"id": "bg", "type": "background", "transform": {"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}, "clip": "panel"},
                # mio: UI locked=True, asset_locked=False -> should regenerate & keep UI locked=True
                {"id": "char_mio", "type": "character", "character_id": "mio", "source": "manual", "asset": "/assets/mio_old.png", "transform": {"x": 0.3, "y": 0.0, "scale": 1.0, "flip": False, "z": 1}, "clip": "panel", "locked": True, "asset_locked": False},
                # ren: UI locked=False, asset_locked=True -> should stay protected & keep UI locked=False
                {"id": "char_ren", "type": "character", "character_id": "ren", "source": "manual", "asset": "/assets/ren_keep.png", "transform": {"x": 0.7, "y": 0.0, "scale": 1.0, "flip": False, "z": 2}, "clip": "panel", "locked": False, "asset_locked": True},
            ]
            url = server.start()
            try:
                sheets_path = proj / "sheets.json"
                sheets_path.write_text(
                    json.dumps(
                        {
                            TAB_QUEUE: [
                                {
                                    "panel_id": "p001_01",
                                    "page_id": "page_001",
                                    "character_ids": "mio,ren",
                                    "coupling_mode": "separated",
                                    "requires_previs": False,
                                    "status": QUEUE_READY,
                                }
                            ],
                            TAB_QUEUE_CHARACTERS: [],
                            TAB_REVIEW: [],
                            TAB_SKILL_GEMMA4: [],
                            TAB_CONTROL: {
                                "control_id": "MAIN",
                                "request_id": "req_p05_sep_locks",
                                "action_trigger": TRIGGER_RUN_ENDPOINT,
                                "job_status": STATUS_QUEUED,
                            },
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                sheets = MockSheetsClient(state_path=sheets_path, drive_dir=proj / "drive")
                runner = JobRunner(
                    project_dir=proj,
                    sheets=sheets,
                    mgf=MgfBridge(url),
                    external_api=MockExternalApiClient(),
                    segmenter=MockSamSegmenter(),
                    page_renderer=MockPageRenderer(),
                )
                res = runner.run_once()
                self.assertEqual(res["action"], "completed", res)
                layers_by_cid = {
                    l["character_id"]: l
                    for l in server.master["pages"][0]["panels"][0]["layers"]
                    if l.get("type") == "character"
                }
                # mio regenerated, now asset_locked=True, original UI locked=True preserved
                self.assertNotEqual(layers_by_cid["mio"]["asset"], "/assets/mio_old.png")
                self.assertTrue(layers_by_cid["mio"]["asset_locked"])
                self.assertTrue(layers_by_cid["mio"]["locked"])
                # ren completely untouched, asset_locked=True, UI locked=False preserved
                self.assertEqual(layers_by_cid["ren"]["asset"], "/assets/ren_keep.png")
                self.assertTrue(layers_by_cid["ren"]["asset_locked"])
                self.assertFalse(layers_by_cid["ren"]["locked"])
            finally:
                server.stop()

    def test_gemma4_next_state_reconciliation_never_fabricates(self) -> None:
        staged_master = sample_master()
        scene_id = staged_master["scenes"][0]["id"]
        panel_ids = ["p001_01"]
        staged_snap = extract_narrative_panel_snapshot(staged_master, scene_id=scene_id, panel_ids=panel_ids)
        staged_v10_state = {
            "from_chunk_id": "chunk_01",
            "last_panel_id": "p001_01",
            "scene_time_marker": "放課後・夕暮れ",
            "spatial_layout": "屋上フェンス前",
            "characters": [
                {
                    "character_id": "yui",
                    "position": "foreground_center",
                    "posture": "立ち姿",
                    "outfit_state": "制服",
                    "emotion": "ためらい",
                    "gaze_target": "ren",
                    "props_held": [],
                }
            ],
            "open_tensions": ["告白前の沈黙"],
            "state_transitions": [],
        }

        # 1. Layout-only PC edit -> preserves staged_next_state as-is
        layout_master = copy.deepcopy(staged_master)
        layout_master["pages"][0]["panels"][0]["layout"]["x"] = 0.22
        layout_master["pages"][0]["panels"][0]["dialogue"][0]["balloon"]["x"] = 0.77
        r_layout = reconcile_gemma4_state_after_human_edit(
            staged_narrative_snapshot=staged_snap,
            approved_master=layout_master,
            staged_next_state=staged_v10_state,
            edited_after_stage=True,
            scene_id=scene_id,
            panel_ids=panel_ids,
            revision_id="rev_layout01",
        )
        self.assertEqual(r_layout["state_source"], "preserved_layout_only_edit")
        self.assertEqual(r_layout["next_state"], staged_v10_state)

        # 2. Narrative PC edit (v1.0 structured dict) -> resets next_state to None (ZERO fabrication!) + factual canonical excerpt
        narr_master = copy.deepcopy(staged_master)
        narr_master["pages"][0]["panels"][0]["direction"] = "人間がPCで書き換えた新演出"
        narr_master["pages"][0]["panels"][0]["dialogue"][0]["text"] = "やっぱり今すぐ伝えたい。"
        r_v10 = reconcile_gemma4_state_after_human_edit(
            staged_narrative_snapshot=staged_snap,
            approved_master=narr_master,
            staged_next_state=staged_v10_state,
            edited_after_stage=True,
            scene_id=scene_id,
            panel_ids=panel_ids,
            revision_id="rev_narr0001",
        )
        self.assertEqual(r_v10["state_source"], "canonical_master_only")
        self.assertIsNone(r_v10["next_state"], "must NOT fabricate spatial_slot/outfit/props for v1.0")
        self.assertEqual(r_v10["canonical_excerpt"]["panels"][0]["direction"], "人間がPCで書き換えた新演出")

        # Next v1.0 Gemma 4 chunk uses previous_state=None + verbatim canonical excerpt and passes Layer 1 contract!
        with tempfile.TemporaryDirectory() as td:
            store = Gemma4StateStore(Path(td) / "gemma4_state.json")
            store.save_scene_state(
                scene_id,
                chunk_id="chunk_01",
                next_state=r_v10["next_state"],
                last_panel_id="p001_01",
                revision_id="rev_narr0001",
                state_source=r_v10["state_source"],
                canonical_excerpt=r_v10["canonical_excerpt"],
            )
            next_run = run_gemma4_chunk_pipeline(
                master=narr_master,
                request_id="req_next_chunk",
                chunk_id="chunk_02",
                scene_id=scene_id,
                panel_ids=[narr_master["pages"][0]["panels"][-1]["id"]],
                gemma4_state_store=store,
                director_client=MockGemma4DirectorClient(),
            )
            self.assertIsNone(next_run["input_payload"]["previous_state"])
            self.assertIn("人間がPCで書き換えた新演出", next_run["input_payload"]["scene_skeleton"]["beat_summary"])
            self.assertIn("やっぱり今すぐ伝えたい。", next_run["input_payload"]["scene_skeleton"]["beat_summary"])

        # 3. Narrative PC edit (v1.2 string summary) -> <=3 lines strictly verbatim from canonical master
        r_v12 = reconcile_gemma4_state_after_human_edit(
            staged_narrative_snapshot=staged_snap,
            approved_master=narr_master,
            staged_next_state="旧要約テキスト",
            edited_after_stage=True,
            scene_id=scene_id,
            panel_ids=panel_ids,
            revision_id="rev_narr0002",
        )
        self.assertEqual(r_v12["state_source"], "rebuilt_from_master")
        self.assertIsInstance(r_v12["next_state"], str)
        self.assertLessEqual(len(r_v12["next_state"].splitlines()), 3)
        self.assertIn("人間がPCで書き換えた新演出", r_v12["next_state"])
        self.assertNotIn("旧要約テキスト", r_v12["next_state"])

    def test_real_studio_pc_approval_outbox_sync_failure_and_retry_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "master").mkdir(parents=True, exist_ok=True)
            (proj / "config").mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "examples" / "master.json", proj / "master" / "script.json")
            shutil.copy(ROOT / "config" / "builder.json", proj / "config" / "builder.json")

            proc, base = _start_real_studio(proj)
            try:
                mgf = MgfBridge(base)
                sheets_path = proj / "sheets.json"
                sheets_path.write_text(
                    json.dumps(
                        {
                            TAB_QUEUE: [
                                {
                                    "panel_id": "p001_01",
                                    "page_id": "page_001",
                                    "character_ids": "yui",
                                    "requires_previs": False,
                                    "status": QUEUE_READY,
                                }
                            ],
                            TAB_QUEUE_CHARACTERS: [],
                            TAB_REVIEW: [
                                {
                                    "panel_id": "p001_01",
                                    "page_id": "page_001",
                                    "target_character_id": "yui",
                                    "decision": "組版のみ",
                                    "revision_instruction": "スマホ初回修正案",
                                    "reason_why": "間合いを詰めたい",
                                    "target_skill": "Gemma4_Skill",
                                    "applied_revision": "",
                                }
                            ],
                            TAB_SKILL_GEMMA4: [],
                            TAB_CONTROL: {
                                "control_id": "MAIN",
                                "request_id": "req_e2e_stage",
                                "action_trigger": TRIGGER_RUN_REBUILD,
                                "job_status": STATUS_QUEUED,
                            },
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                sheets = MockSheetsClient(state_path=sheets_path, drive_dir=proj / "drive")
                runner = JobRunner(
                    project_dir=proj,
                    sheets=sheets,
                    mgf=mgf,
                    external_api=MockExternalApiClient(),
                    segmenter=MockSamSegmenter(),
                    page_renderer=MockPageRenderer(),
                )

                # 1. Worker stages draft -> AWAITING_APPROVAL
                r_stage = runner.run_once()
                self.assertEqual(r_stage["action"], "completed", r_stage)
                self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
                st_wait = mgf.get_state()
                self.assertIsNotNone(st_wait["pending_approval"])
                approval_id = st_wait["pending_approval"]["approval_id"]

                # 2. PC Studio edits draft (v1 -> v2) and approves via unified gate (/api/approval/approve)
                draft_v1 = mgf.get_draft()
                edited_master = copy.deepcopy(draft_v1["master"])
                edited_master["pages"][0]["panels"][0]["dialogue"][0]["text"] = "PCで最終調整した台詞"
                v2 = mgf.save_draft(
                    {
                        "base_revision": draft_v1["base_revision"],
                        "base_source_hash": draft_v1["base_source_hash"],
                        "expected_version": draft_v1["version"],
                        "master": edited_master,
                        "panel_reasons": {},
                        "overall_reason": "PC final polish",
                    }
                )
                app_res = mgf.approve_pending(
                    approval_id=approval_id,
                    expected_version=v2["version"],
                    actor="studio",
                    allow_edited_draft=True,
                    message="PC Studioから承認確定",
                )
                self.assertTrue(app_res["approved"])
                self.assertEqual(app_res["sync_status"], "PENDING")
                committed_rev = app_res["revision_id"]
                head_num_after_commit = app_res["head"]["number"]

                # 3. Inject transient Sheets failure on first sync attempt -> outbox persists FAILED without rolling back master
                orig_upsert = sheets.upsert_review_row
                fail_once = {"flag": True}

                def flaky_upsert(pid: str, updates: dict):
                    if fail_once["flag"]:
                        fail_once["flag"] = False
                        raise SheetsApiError("simulated transient Sheets 503", retryable=True)
                    return orig_upsert(pid, updates)

                sheets.upsert_review_row = flaky_upsert  # type: ignore[method-assign]
                sync_run_1 = runner.run_once()
                self.assertEqual(len(sync_run_1["sync"]["failed"]), 1)
                st_failed = mgf.get_state()
                self.assertEqual(st_failed["approval_sync"]["failed_count"], 1)
                self.assertEqual(st_failed["head"]["id"], committed_rev, "canonical master stays committed")

                # New generation trigger is blocked while FAILED sync remains unresolved
                sheets.update_control(
                    {"request_id": "req_blocked_during_sync", "action_trigger": TRIGGER_RUN_ENDPOINT, "job_status": STATUS_QUEUED}
                )
                # Keep failing on retry once more? No, let next run_once retry & succeed!
                # First test explicit preflight guard while sync is FAILED:
                with self.assertRaises(Exception):
                    runner._preflight_draft_free()

                # 4. Next poll retries ONLY unfinished steps -> sync transitions to DONE, 4_Control -> COMPLETED, ZERO double commit!
                sheets.update_control({"request_id": "req_e2e_stage", "action_trigger": "IDLE", "job_status": STATUS_AWAITING_APPROVAL})
                sync_run_2 = runner.run_once()
                self.assertIn(approval_id, sync_run_2["sync"]["synced"])
                st_done = mgf.get_state()
                self.assertEqual(st_done["approval_sync"]["pending_count"], 0)
                self.assertEqual(st_done["approval_sync"]["failed_count"], 0)
                self.assertEqual(st_done["head"]["number"], head_num_after_commit, "no double commit on sync retry")
                self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)
                self.assertEqual(sheets.list_reviews()[0]["applied_revision"], committed_rev)
                # P1-02: work approval records learning_sources.jsonl once without auto-populating 3_Skill_Gemma4
                from worker.gemma4_revision import read_learning_sources
                from worker.sheets_client import TRIGGER_EXTRACT_SKILLS

                self.assertEqual(sheets.list_skills(), [])
                self.assertEqual(len(read_learning_sources(proj)), 1, "learning source recorded exactly once without duplication")
                sheets.update_control(
                    {"request_id": "req_e2e_extract", "action_trigger": TRIGGER_EXTRACT_SKILLS, "job_status": STATUS_QUEUED}
                )
                ext_run = runner.run_once()
                self.assertEqual(ext_run["action"], "completed", ext_run)
                self.assertGreaterEqual(len(sheets.list_skills()), 1)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
