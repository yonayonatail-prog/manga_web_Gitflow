"""Unit and contract tests for Antigravity integration (worker/gemma4_bridge.py + JobRunner RUN_GEMMA4)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(TESTS_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from gemma4_module.scripts.openrouter_client import GuardedOpenRouterClient, load_policy
from gemma4_module.scripts.validate_gemma4 import validate_qa_log_entry
from worker_sheets_job_test import FakeMgfServer, sample_master
from worker.external_api import make_minimal_rgba_png
from worker.gemma4_bridge import (
    Gemma4ContractError,
    Gemma4StateStore,
    LiveGemma4DirectorClient,
    MockGemma4DirectorClient,
    apply_gemma4_output_to_master,
    build_gemma4_input_from_master,
    extract_skill_context,
    run_gemma4_chunk_pipeline,
)
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.sheets_client import (
    ERR_DRAFT_CONFLICT,
    ERR_VALIDATION_ERROR,
    MockSheetsClient,
    QUEUE_DONE,
    QUEUE_READY,
    SKILL_APPROVED,
    SKILL_CANDIDATE,
    SKILL_REJECTED,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_FAILED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_SKILL_GEMMA4,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_IDLE,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_GEMMA4,
)


class TestGemma4AntigravityBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project_dir = Path(self._tmp.name)
        self.master = sample_master()
        # Ensure second character and 3 panels exist
        existing_cids = {c["id"] for c in self.master["characters"]}
        if "ren" not in existing_cids:
            self.master["characters"].append({"id": "ren", "name": "蓮", "prompt": "tall male student"})
        p1 = copy.deepcopy(self.master["pages"][0]["panels"][0])
        p2 = copy.deepcopy(p1)
        p2["id"] = "p001_02"
        p2["layout"]["slot"] = 2
        p2["dialogue"] = [
            {
                "id": "d001_02",
                "speaker": "ren",
                "text": "元台詞2",
                "direction": "vertical",
                "type": "speech",
                "balloon": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.3, "shape": "ellipse"},
            }
        ]
        p3 = copy.deepcopy(p1)
        p3["id"] = "p001_03"
        p3["layout"]["slot"] = 3
        p3["dialogue"] = []
        self.master["pages"][0]["panels"] = [p1, p2, p3]

        self.server = FakeMgfServer()
        self.server.master = self.master
        base_url = self.server.start()
        self.mgf = MgfBridge(base_url)

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def test_extract_skill_context_filters_only_approved_enabled_rules(self) -> None:
        rows = [
            {"rule_id": "r_ok", "enabled": True, "approval_status": SKILL_APPROVED, "category": "dialogue", "rule_body": "短く切る", "target_skill": "Gemma4_Skill", "added_date": "2026-11-20"},
            {"rule_id": "r_disabled", "enabled": False, "approval_status": SKILL_APPROVED, "category": "dialogue", "rule_body": "無効ルール", "target_skill": "Gemma4_Skill"},
            {"rule_id": "r_cand", "enabled": True, "approval_status": SKILL_CANDIDATE, "category": "camera", "rule_body": "未承認候補", "target_skill": "Gemma4_Skill"},
            {"rule_id": "r_rej", "enabled": True, "approval_status": SKILL_REJECTED, "category": "acting", "rule_body": "却下済み", "target_skill": "Gemma4_Skill"},
            {"rule_id": "r_other", "enabled": True, "approval_status": SKILL_APPROVED, "category": "general", "rule_body": "別スキル", "target_skill": "Neon_Skill"},
        ]
        ctx = extract_skill_context(rows)
        self.assertEqual([r["rule_id"] for r in ctx["approved_rules"]], ["r_ok"])
        self.assertEqual(set(ctx["blocked_rule_ids"]), {"r_disabled", "r_cand", "r_rej"})

    def test_locked_asset_survives_apply_gemma4_output_to_master(self) -> None:
        locked_master = copy.deepcopy(self.master)
        locked_master["pages"][0]["panels"][0]["asset"] = {
            "source": "manual",
            "locked": True,
            "file": "/assets/manual_locked_p001_01.png",
        }
        res = run_gemma4_chunk_pipeline(
            master=locked_master,
            request_id="req_locked_001",
            chunk_id="chunk_01",
            panel_ids=["p001_01"],
            skill_rows=[{"rule_id": "skill_0001", "enabled": True, "approval_status": SKILL_APPROVED, "category": "dialogue", "rule_body": "説明台詞を削る", "target_skill": "Gemma4_Skill"}],
        )
        updated = apply_gemma4_output_to_master(locked_master, res["gemma4_output"])
        p1 = updated["pages"][0]["panels"][0]
        self.assertEqual(p1["asset"], {"source": "manual", "locked": True, "file": "/assets/manual_locked_p001_01.png"})
        self.assertIn("[Gemma4]", p1.get("direction_note", ""))
        self.assertTrue(len(p1["layers"]) >= 2)

    def test_invalid_gemma4_output_stops_before_working_draft_and_writes_fail_log(self) -> None:
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets.json",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_SKILL_GEMMA4: [
                    {"rule_id": "cand_999", "enabled": True, "approval_status": SKILL_CANDIDATE, "category": "acting", "rule_body": "未採用", "target_skill": "Gemma4_Skill"},
                ],
                TAB_CONTROL: {"request_id": "req_bad_gemma4", "action_trigger": TRIGGER_RUN_GEMMA4, "chunk_id": "chunk_01"},
            },
        )

        # Return unapproved candidate rule injection from Gemma 4
        def bad_output(inp):
            valid = json.loads(MockGemma4DirectorClient().generate_chunk(inp)["raw_text"])
            valid["applied_rule_ids"] = ["cand_999"]
            return json.dumps(valid, ensure_ascii=False)

        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            gemma4_client=MockGemma4DirectorClient(response_override=bad_output),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(self.server.commits), 0)
        self.assertIsNone(self.server.working_draft)
        self.assertIsNone(Gemma4StateStore(self.project_dir / ".manga" / "gemma4_state.json").get_previous_state("sc1"))

        log_file = self.project_dir / ".manga" / "gemma4_qa_logs.jsonl"
        self.assertTrue(log_file.exists())
        entry = json.loads(log_file.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["pass_fail"], "FAIL")
        self.assertEqual(entry["error_code"], "ERR_UNAPPROVED_RULE_INJECTION")
        self.assertEqual(validate_qa_log_entry(entry), [])

    def test_draft_conflict_stops_before_calling_gemma4(self) -> None:
        self.server.inject_draft("human edit")
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets.json",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {"request_id": "req_draft_conflict", "action_trigger": TRIGGER_RUN_GEMMA4},
            },
        )
        gemma_mock = MockGemma4DirectorClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, gemma4_client=gemma_mock)
        res = runner.run_once()

        self.assertEqual(res["action"], "failed")
        self.assertEqual(res["error_code"], ERR_DRAFT_CONFLICT)
        self.assertEqual(len(gemma_mock.calls), 0)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_FAILED)
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)

    def test_multi_chunk_next_state_persistence_and_live_client_vision_routing(self) -> None:
        drive_dir = self.project_dir / "drive"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.previs_all.png").write_bytes(make_minimal_rgba_png(16, 16))
        (drive_dir / "1_Queue_Images" / "p001_01.previs_charA.png").write_bytes(make_minimal_rgba_png(16, 16))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "charA_id": "mio",
                        "previs_all": "1_Queue_Images/p001_01.previs_all.png",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "status": QUEUE_READY,
                    },
                    {"panel_id": "p001_02", "status": "Pending"},
                ],
                TAB_SKILL_GEMMA4: [
                    {"rule_id": "skill_ok_1", "enabled": True, "approval_status": SKILL_APPROVED, "category": "dialogue", "rule_body": "台詞を短く保つ", "target_skill": "Gemma4_Skill"},
                ],
                TAB_CONTROL: {
                    "request_id": "req_chunk_1",
                    "action_trigger": TRIGGER_RUN_GEMMA4,
                    "chunk_id": "chunk_01",
                },
            },
        )
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf)
        r1 = runner.run_once()
        self.assertEqual(r1["action"], "completed")
        self.assertEqual(r1["detail"]["processed_panels"], ["p001_01"])
        self.assertTrue(r1["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        self.assertEqual(len(self.server.commits), 0)
        self.assertIsNotNone(self.server.working_draft)

        # next_state MUST NOT be persisted before human approval!
        st_store = Gemma4StateStore(self.project_dir / ".manga" / "gemma4_state.json")
        self.assertIsNone(st_store.get_scene_record("sc1"))

        # Approve chunk 1 -> commits Working Draft, persists next_state, and marks queue Done
        sheets.update_control({"request_id": "req_chunk_1_approve", "action_trigger": TRIGGER_APPROVE_DRAFT})
        r1_app = runner.run_once()
        self.assertEqual(r1_app["action"], "completed")
        self.assertEqual(sheets.list_queue()[0]["status"], QUEUE_DONE)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)
        self.assertEqual(len(self.server.commits), 1)
        self.assertIsNone(self.server.working_draft)

        saved_c1 = st_store.get_scene_record("sc1")
        self.assertIsNotNone(saved_c1)
        self.assertEqual(saved_c1["last_chunk_id"], "chunk_01")
        self.assertEqual(saved_c1["last_panel_id"], "p001_01")

        # Run chunk 2 with LiveGemma4DirectorClient backed by mocked OpenRouter transport
        def fake_openrouter_transport(_url, _headers, payload, _timeout):
            self.assertEqual(payload["model"], "google/gemma-4-31b-it")
            self.assertEqual(payload["provider"]["order"], ["Crusoe"])
            self.assertEqual(payload["provider"]["quantizations"], ["bf16"])
            self.assertFalse(payload["provider"]["allow_fallbacks"])
            self.assertTrue(payload["provider"]["zdr"])
            # Verify previous_state was carried into chunk 2 input
            user_content = payload["messages"][1]["content"]
            user_text = user_content if isinstance(user_content, str) else user_content[0]["text"]
            parsed_in = json.loads(user_text.split("\n\n", 1)[1])
            self.assertEqual(parsed_in["previous_state"]["from_chunk_id"], "chunk_01")
            out_json = MockGemma4DirectorClient().generate_chunk(parsed_in)["raw_text"]
            return (
                200,
                {
                    "model": payload["model"],
                    "provider": "Crusoe",
                    "choices": [{"message": {"content": out_json}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 400, "total_tokens": 900},
                },
            )

        policy = load_policy()
        guarded = GuardedOpenRouterClient(
            policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=fake_openrouter_transport,
        )
        live_gemma = LiveGemma4DirectorClient(allow_live_api=True, client_override=guarded)
        sheets.update_queue_row("p001_02", {"status": QUEUE_READY})
        sheets.update_control({"request_id": "req_chunk_2", "action_trigger": TRIGGER_RUN_GEMMA4, "chunk_id": "chunk_02"})

        runner2 = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, gemma4_client=live_gemma)
        r2 = runner2.run_once()
        self.assertEqual(r2["action"], "completed")
        self.assertEqual(r2["detail"]["processed_panels"], ["p001_02"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        self.assertEqual(len(self.server.commits), 1)

        sheets.update_control({"request_id": "req_chunk_2_approve", "action_trigger": TRIGGER_APPROVE_DRAFT})
        r2_app = runner2.run_once()
        self.assertEqual(r2_app["action"], "completed")
        self.assertEqual(st_store.get_scene_record("sc1")["last_chunk_id"], "chunk_02")
        self.assertEqual(st_store.get_scene_record("sc1")["last_panel_id"], "p001_02")
        self.assertEqual(len(self.server.commits), 2)

    def test_group_previs_requires_previs_all_prioritizes_previs_all_and_preserves_direction_note(self):
        drive_dir = self.project_dir / "drive_group"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.previs_all.png").write_bytes(make_minimal_rgba_png(16, 16, (10, 200, 40, 255)))
        (drive_dir / "1_Queue_Images" / "p001_01.previs_charA.png").write_bytes(make_minimal_rgba_png(16, 16, (200, 40, 40, 255)))

        # Seed canonical human direction_note on p001_01
        self.server.master["pages"][0]["panels"][0]["direction"] = "大ゴマ・煽り・緊張"
        self.server.master["pages"][0]["panels"][0]["direction_note"] = "主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。"

        # 1. group mode WITHOUT previs_all MUST fail upfront before calling Gemma 4
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_group.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                        "charB_id": "ren",
                        "previs_all": "",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_CONTROL: {
                    "request_id": "req_gemma_group_missing_all",
                    "action_trigger": TRIGGER_RUN_GEMMA4,
                    "chunk_id": "chunk_01",
                },
            },
        )
        gemma_mock = MockGemma4DirectorClient()
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, gemma4_client=gemma_mock)
        r_fail = runner.run_once()
        self.assertEqual(r_fail["action"], "failed")
        self.assertEqual(r_fail["error_code"], ERR_VALIDATION_ERROR)
        self.assertEqual(len(gemma_mock.calls), 0)

        # 2. With previs_all + direction_request -> LiveGemma4DirectorClient attaches previs_3d_all FIRST
        #    and preserves existing human direction_note while committing direction_request
        sheets.set_queue(
            [
                {
                    "panel_id": "p001_01",
                    "requires_previs": True,
                    "previs_mode": "group",
                    "charA_id": "mio",
                    "previs_charA": "1_Queue_Images/p001_01.previs_charA.png",
                    "charB_id": "ren",
                    "previs_all": "1_Queue_Images/p001_01.previs_all.png",
                    "direction_request": "相手を少し見下ろす構図で威圧感を強調",
                    "status": QUEUE_READY,
                }
            ]
        )
        sheets.update_control(
            {
                "request_id": "req_gemma_group_ok",
                "action_trigger": TRIGGER_RUN_GEMMA4,
                "chunk_id": "chunk_01",
            }
        )

        captured_blocks = []

        def fake_openrouter_transport(_url, _headers, payload, _timeout):
            content = payload["messages"][1]["content"]
            captured_blocks.append(content)
            user_text = content[0]["text"]
            parsed_in = json.loads(user_text.split("\n\n", 1)[1])
            self.assertEqual(parsed_in["scene_skeleton"]["expected_panels"][0]["direction_request"], "相手を少し見下ろす構図で威圧感を強調")
            self.assertEqual(parsed_in["previs_assets"][0]["previs_mode"], "group")
            out_json = MockGemma4DirectorClient().generate_chunk(parsed_in)["raw_text"]
            return (
                200,
                {
                    "model": payload["model"],
                    "provider": "Crusoe",
                    "choices": [{"message": {"content": out_json}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 400, "total_tokens": 900},
                },
            )

        policy = load_policy()
        guarded = GuardedOpenRouterClient(
            policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=fake_openrouter_transport,
        )
        live_gemma = LiveGemma4DirectorClient(allow_live_api=True, client_override=guarded)
        runner_ok = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, gemma4_client=live_gemma)
        r_ok = runner_ok.run_once()
        self.assertEqual(r_ok["action"], "completed", r_ok)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)

        sheets.update_control({"request_id": "req_gemma_group_approve", "action_trigger": TRIGGER_APPROVE_DRAFT})
        r_app = runner_ok.run_once()
        self.assertEqual(r_app["action"], "completed", r_app)

        # Verify previs_3d_all was attached BEFORE previs_3d_char with PRIMARY_COMPOSITION_AUTHORITY tag
        text_labels = [b["text"] for b in captured_blocks[0] if b.get("type") == "text"]
        previs_labels = [t for t in text_labels if t.startswith("[Previs Attachment")]
        self.assertEqual(len(previs_labels), 2)
        self.assertIn("kind=previs_3d_all", previs_labels[0])
        self.assertIn("PRIMARY_COMPOSITION_AUTHORITY", previs_labels[0])
        self.assertIn("kind=previs_3d_char", previs_labels[1])
        self.assertIn("AUXILIARY_CHARACTER_INFO", previs_labels[1])

        # Verify human direction_note survived while direction_request was committed separately
        p1_after = self.server.master["pages"][0]["panels"][0]
        self.assertEqual(p1_after["direction_note"], "主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。")
        self.assertEqual(p1_after["direction_request"], "相手を少し見下ろす構図で威圧感を強調")
        self.assertEqual(sheets.list_queue()[0]["direction_request"], "相手を少し見下ろす構図で威圧感を強調")
        self.assertEqual(sheets.list_queue()[0]["preview_image"], "1_Queue_Images/p001_01.previs_all.png")

    def test_three_characters_queue_characters_previs_and_previs_all_priority(self):
        self.server.master["characters"] = [
            {"id": "emi", "name": "エミ", "prompt": "long hair"},
            {"id": "nagi", "name": "凪", "prompt": "silver short hair"},
            {"id": "mio", "name": "澪", "prompt": "short bob hair"},
        ]
        p1 = self.server.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "emi"
        p1["dialogue"][0]["speaker"] = "emi"
        p1["character_ids"] = ["emi", "nagi", "mio"]

        drive_dir = self.project_dir / "drive_g4_3char"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.all.png").write_bytes(make_minimal_rgba_png(16, 16, (10, 200, 40, 255)))
        for name, rgba in (("emi", (200, 40, 40, 255)), ("nagi", (40, 200, 40, 255)), ("mio", (40, 40, 200, 255))):
            (drive_dir / "1_Queue_Images" / f"p001_01.{name}.png").write_bytes(make_minimal_rgba_png(16, 16, rgba))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_g4_3char.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "character_ids": "emi,nagi,mio",
                        "character_names": "エミ・凪・澪",
                        "previs_all": "1_Queue_Images/p001_01.all.png",
                        "status": QUEUE_READY,
                    }
                ],
                TAB_QUEUE_CHARACTERS: [
                    {"entry_id": "p001_01__emi", "panel_id": "p001_01", "character_id": "emi", "character_name": "エミ", "previs_image": "1_Queue_Images/p001_01.emi.png"},
                    {"entry_id": "p001_01__nagi", "panel_id": "p001_01", "character_id": "nagi", "character_name": "凪", "previs_image": "1_Queue_Images/p001_01.nagi.png"},
                    {"entry_id": "p001_01__mio", "panel_id": "p001_01", "character_id": "mio", "character_name": "澪", "previs_image": "1_Queue_Images/p001_01.mio.png"},
                ],
                TAB_CONTROL: {
                    "request_id": "req_g4_3char_01",
                    "action_trigger": "RUN_GEMMA4",
                    "chunk_id": "chunk_01",
                },
            },
        )
        captured_blocks = []

        def fake_transport(_url, _headers, payload, _timeout):
            content = payload["messages"][1]["content"]
            captured_blocks.append(content)
            user_text = content[0]["text"]
            parsed_in = json.loads(user_text.split("\n\n", 1)[1])
            self.assertEqual(parsed_in["scene_skeleton"]["expected_panels"][0]["required_character_ids"], ["emi", "nagi", "mio"])
            self.assertEqual(parsed_in["previs_assets"][0]["locked_character_ids"], ["emi", "nagi", "mio"])
            out_json = MockGemma4DirectorClient().generate_chunk(parsed_in)["raw_text"]
            return (
                200,
                {
                    "model": payload["model"],
                    "provider": "Crusoe",
                    "choices": [{"message": {"content": out_json}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 400, "total_tokens": 900},
                },
            )

        policy = load_policy()
        guarded = GuardedOpenRouterClient(
            policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=fake_transport,
        )
        live_gemma = LiveGemma4DirectorClient(allow_live_api=True, client_override=guarded)
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, gemma4_client=live_gemma)
        r_ok = runner.run_once()
        self.assertEqual(r_ok["action"], "completed", r_ok)

        previs_labels = [
            b["text"] for b in captured_blocks[0]
            if b.get("type") == "text" and b["text"].startswith("[Previs Attachment")
        ]
        self.assertEqual(len(previs_labels), 4)
        self.assertIn("kind=previs_3d_all", previs_labels[0])
        self.assertIn("char=emi", previs_labels[1])
        self.assertIn("char=nagi", previs_labels[2])
        self.assertIn("char=mio", previs_labels[3])

    def test_reject_draft_archives_working_draft_without_mutating_master_or_next_state(self) -> None:
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_reject.json",
            initial_data={
                TAB_QUEUE: [{"panel_id": "p001_01", "status": QUEUE_READY}],
                TAB_CONTROL: {
                    "request_id": "req_gemma_stage_01",
                    "action_trigger": TRIGGER_RUN_GEMMA4,
                    "chunk_id": "chunk_01",
                },
            },
        )
        runner = JobRunner(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf)
        before_head = self.server.head["id"]
        before_master = copy.deepcopy(self.server.master)

        r1 = runner.run_once()
        self.assertEqual(r1["action"], "completed")
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        self.assertIsNotNone(self.server.working_draft)
        self.assertEqual(self.server.head["id"], before_head)
        self.assertEqual(self.server.master, before_master)
        self.assertEqual(sheets.list_queue()[0]["status"], QUEUE_READY)

        # Calling RUN_ENDPOINT while Working Draft awaits approval MUST stop with DRAFT_CONFLICT
        sheets.update_control({"request_id": "req_blocked_by_pending", "action_trigger": TRIGGER_RUN_ENDPOINT})
        r_block = runner.run_once()
        self.assertEqual(r_block["action"], "failed")
        self.assertEqual(r_block["error_code"], ERR_DRAFT_CONFLICT)

        # Rejecting the pending Working Draft archives it cleanly and keeps master & state untouched
        sheets.update_control({"request_id": "req_reject_01", "action_trigger": TRIGGER_REJECT_DRAFT})
        r_rej = runner.run_once()
        self.assertEqual(r_rej["action"], "completed")
        self.assertTrue(r_rej["detail"]["rejected"])
        self.assertTrue(r_rej["detail"]["archived"])
        self.assertIsNone(self.server.working_draft)
        self.assertEqual(self.server.head["id"], before_head)
        self.assertEqual(self.server.master, before_master)
        self.assertIsNone(Gemma4StateStore(self.project_dir / ".manga" / "gemma4_state.json").get_scene_record("sc1"))
        self.assertFalse((self.project_dir / ".manga" / "pending_gemma4_approval.json").exists())
        self.assertEqual(sheets.list_queue()[0]["status"], QUEUE_READY)


if __name__ == "__main__":
    unittest.main()
