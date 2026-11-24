"""Tests for RUN_GEMMA4_REVISION: Gemma 4 revision prompting, Vision re-review,
and Human-Why-gated dual-track Skill JSONL generation.

Verifies all core guardrails offline (zero GPU, zero network, zero API billing):
1. Human `reason_why` is strictly mandatory for Skill candidates (no invented reasons).
2. Vision re-review PASS never auto-promotes Skills (requires multi-case reuse + human approval).
3. Shared Skill JSONL (`learning/shared_skills.jsonl`) deterministically blocks and
   quarantines any policy-sensitive / explicit expressions to `gemma4_only_skills.jsonl`.
4. `RUN_GEMMA4_REVISION` is cleanly isolated from initial `RUN_GEMMA4` script generation.
5. Regeneration preserves existing previs references and varies seed deterministically.
6. `LiveGemma4RevisionClient` enforces OpenRouter dual-gate + Crusoe BF16 + ZDR policy.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from gemma4_module.scripts.openrouter_client import GuardedOpenRouterClient, LiveApiNotAuthorizedError, load_policy
from worker_sheets_job_test import FakeMgfServer, sample_master
from worker.external_api import MockExternalApiClient, make_minimal_rgba_png
from worker.gemma4_revision import (
    LiveGemma4RevisionClient,
    MockGemma4RevisionClient,
    detect_policy_sensitive_terms,
)
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import MockPageRenderer
from worker.sam_segmenter import MockSamSegmenter
from worker.sheets_client import (
    DECISION_LAYOUT_ONLY,
    DECISION_REGEN,
    MockSheetsClient,
    SKILL_APPROVED,
    SKILL_CANDIDATE,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_EXTRACT_SKILLS,
    TRIGGER_IDLE,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_GEMMA4_REVISION,
)


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class Gemma4RevisionWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project_dir = Path(self.tmp.name)
        self.fake_server = FakeMgfServer()
        self.fake_server.master = sample_master()
        self.base_url = self.fake_server.start()
        self.mgf = MgfBridge(self.base_url)

    def tearDown(self):
        self.fake_server.stop()
        self.tmp.cleanup()

    def _approve_pending(self, sheets: MockSheetsClient, runner: JobRunner, req_id: str) -> dict:
        sheets.update_control(
            {
                "request_id": req_id,
                "action_trigger": TRIGGER_APPROVE_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["approved"])
        return res

    def _extract_skills(self, sheets: MockSheetsClient, runner: JobRunner, req_id: str) -> dict:
        sheets.update_control(
            {
                "request_id": req_id,
                "action_trigger": TRIGGER_EXTRACT_SKILLS,
                "job_status": STATUS_QUEUED,
            }
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        return res

    def test_human_why_is_mandatory_for_skill_candidates(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_no_why.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "少し視線を逸らして困った表情にする",
                        "reason_why": "",  # Missing human Why!
                        "target_skill": "Gemma4_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_no_why_001",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        rev_client = MockGemma4RevisionClient(forced_verdict="PASS")
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=rev_client,
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertEqual(res["detail"]["re_reviews"]["p001_01"]["verdict"], "PASS")
        # Even though Vision re-review passed, missing human Why MUST block Skill generation completely
        self.assertEqual(len(rev_client.split_calls), 0)
        self.assertEqual(res["detail"]["skill_jsonl"]["gemma4_only_written"], 0)
        self.assertEqual(res["detail"]["skill_jsonl"]["shared_written"], 0)
        self.assertEqual(res["detail"]["skill_jsonl"]["skipped_missing_human_why"], ["p001_01"])
        self.assertEqual(sheets.list_skills(), [])
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "gemma4_only_skills.jsonl"), [])
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])

    def test_re_review_pass_never_auto_promotes_skill_and_tracks_multi_case_reuse(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_reuse.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "視線を斜め下に逸らす",
                        "reason_why": "視線を外すことでためらいと緊張の間を作る",
                        "target_skill": "Shared_Neon_Gemma4",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_reuse_case1",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        rev_client = MockGemma4RevisionClient(forced_verdict="PASS")
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=rev_client,
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        res1 = runner.run_once()
        self.assertEqual(res1["action"], "completed", res1)
        self.assertTrue(res1["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        self.assertEqual(res1["detail"]["re_reviews"]["p001_01"]["verdict"], "PASS")
        # Before human approval: HEAD and Skill JSONL must remain untouched
        self.assertEqual(len(self.fake_server.commits), 0)
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])

        self._approve_pending(sheets, runner, "rev_reuse_case1_approve")
        self.assertEqual(len(self.fake_server.commits), 1)
        # P1-02: decoupled Skill extraction stays empty until EXTRACT_SKILLS runs
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])
        self._extract_skills(sheets, runner, "rev_reuse_case1_extract")

        shared_rows_1 = _read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl")
        self.assertEqual(len(shared_rows_1), 1)
        row1 = shared_rows_1[0]
        self.assertEqual(row1["approval_status"], SKILL_CANDIDATE)
        self.assertFalse(row1["enabled"])
        self.assertFalse(row1["promotion_eligible"])
        self.assertEqual(row1["reuse_verified_count"], 1)
        self.assertEqual(row1["min_cases_for_promotion"], 2)
        self.assertTrue(row1["re_review_auto_promotion_blocked"])
        self.assertEqual(row1["human_why"], "[REDACTED_USE_SHA256_FOR_TRACE]")
        self.assertEqual(len(row1["human_why_sha256"]), 64)

        # Sheets 3_Skill_Gemma4 must remain Candidate + disabled
        skills1 = sheets.list_skills()
        self.assertEqual(len(skills1), 1)
        self.assertEqual(skills1[0]["approval_status"], SKILL_CANDIDATE)
        self.assertFalse(skills1[0]["enabled"])

        # Case 2: Second independent revision citing the same principle -> reuse_verified_count reaches 2
        sheets.upsert_review_row(
            "p001_01",
            {
                "decision": DECISION_REGEN,
                "revision_instruction": "別カットでも視線を外す",
                "reason_why": "視線を外すことでためらいと緊張の間を作る",
                "target_skill": "Shared_Neon_Gemma4",
                "applied_revision": "",
                "applied_job_id": "",
            },
        )
        sheets.update_control(
            {
                "request_id": "rev_reuse_case2",
                "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                "job_status": STATUS_QUEUED,
            }
        )
        res2 = runner.run_once()
        self.assertEqual(res2["action"], "completed", res2)
        self.assertTrue(res2["detail"]["awaiting_approval"])
        self._approve_pending(sheets, runner, "rev_reuse_case2_approve")
        self._extract_skills(sheets, runner, "rev_reuse_case2_extract")
        shared_rows_2 = _read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl")
        self.assertEqual(len(shared_rows_2), 2)
        row2 = shared_rows_2[1]
        self.assertEqual(row2["reuse_verified_count"], 2)
        self.assertTrue(row2["promotion_eligible"])
        self.assertEqual(row2["promotion_status"], "ready_for_human_and_opencode_audit")
        # Still NOT auto-approved or enabled — awaits human + OpenCode audit!
        self.assertEqual(row2["approval_status"], SKILL_CANDIDATE)
        self.assertFalse(row2["enabled"])

    def test_shared_skill_leak_is_blocked_and_quarantined_to_gemma4_only(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_leak.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "表情と姿勢を調整",
                        "reason_why": "カメラを寄せて緊張感を高める",
                        "target_skill": "Neon_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_leak_test_01",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        # Simulate LLM leaking sensitive text into shared_candidates
        rev_client = MockGemma4RevisionClient(inject_shared_leak=True)
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=rev_client,
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        res_app = self._approve_pending(sheets, runner, "rev_leak_test_01_approve")
        self.assertEqual(res_app["detail"]["skill_jsonl"]["shared_written"], 0)
        res_ext = self._extract_skills(sheets, runner, "rev_leak_test_01_extract")
        self.assertEqual(res_ext["detail"]["shared_written"], 0)
        self.assertEqual(res_ext["detail"]["quarantined_count"], 1)
        self.assertEqual(res_ext["detail"]["gemma4_only_written"], 1)

        # Shared JSONL MUST remain completely clean (empty)
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])
        g4_rows = _read_jsonl(self.project_dir / "learning" / "gemma4_only_skills.jsonl")
        self.assertEqual(len(g4_rows), 1)
        self.assertTrue(g4_rows[0]["quarantined_from_shared"])
        self.assertIn("ERR_SHARED_SKILL_LEAK_BLOCKED", g4_rows[0]["quarantine_reason"])

    def test_sensitive_human_why_splits_into_gemma4_only_and_sanitized_shared_jsonl(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_split.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "官能的な視線と乱れた姿勢に調整",
                        "reason_why": "官能演出として肌を露出させつつ視線と距離感を詰める",
                        "target_skill": "Gemma4_Skill",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_split_01",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=MockGemma4RevisionClient(),
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        self._approve_pending(sheets, runner, "rev_split_01_approve")
        self._extract_skills(sheets, runner, "rev_split_01_extract")
        g4_rows = _read_jsonl(self.project_dir / "learning" / "gemma4_only_skills.jsonl")
        sh_rows = _read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl")
        self.assertEqual(len(g4_rows), 1)
        self.assertEqual(len(sh_rows), 1)
        # Gemma4-only keeps full detail; shared track has ZERO sensitive terms
        self.assertEqual(detect_policy_sensitive_terms(json.dumps(sh_rows[0], ensure_ascii=False)), [])
        self.assertIn("官能", g4_rows[0]["rule_body"])

    def test_revision_isolated_from_initial_gemma4_preserves_previs_and_varies_seed(self):
        drive_dir = self.project_dir / "drive_previs"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p001_01.charA.png").write_bytes(make_minimal_rgba_png(32, 32, (90, 90, 95, 255)))

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_iso.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "needs_previs": True,
                        "charA_id": "mio",
                        "previs_charA": "1_Queue_Images/p001_01.charA.png",
                        "status": "Done",
                    }
                ],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "眉を下げてためらいの表情にする",
                        "reason_why": "告白直前の迷いを表情で出す",
                        "target_skill": "今回のみ",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [
                    {
                        "rule_id": "rule_ok_01",
                        "enabled": True,
                        "approval_status": SKILL_APPROVED,
                        "category": "acting",
                        "rule_body": "表情修正時は眉と目線の方向を連動させる",
                    },
                    {
                        "rule_id": "rule_unapproved_02",
                        "enabled": True,
                        "approval_status": SKILL_CANDIDATE,
                        "category": "acting",
                        "rule_body": "未承認ルール（渡してはいけない）",
                    },
                ],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_iso_001",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )

        class _ForbiddenInitialGemma4:
            def generate_chunk(self, *args, **kwargs):
                raise AssertionError("Initial RUN_GEMMA4 director client must NOT be called by RUN_GEMMA4_REVISION")

        ext = MockExternalApiClient()
        rev_client = MockGemma4RevisionClient()
        orig_seed = self.fake_server.master["pages"][0]["panels"][0]["visual"]["seed"]
        self.fake_server.master["pages"][0]["panels"][0]["direction_note"] = "元の正本演出メモ"

        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            gemma4_client=_ForbiddenInitialGemma4(),
            gemma4_revision_client=rev_client,
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        self.assertEqual(len(self.fake_server.commits), 0)

        # Only approved rule passed to Gemma 4 revision planner
        self.assertEqual(rev_client.plan_calls[0]["approved_rule_ids"], ["rule_ok_01"])
        # Existing previs preserved even on DECISION_REGEN
        self.assertEqual(rev_client.plan_calls[0]["previs_count"], 1)
        self.assertEqual(len(ext.submit_calls), 1)
        sent_payload = ext.submit_calls[0]["payload"]
        self.assertNotEqual(sent_payload["seed"], orig_seed)
        self.assertEqual(len(sent_payload["input_images_b64"]), 1)

        # Approve Draft -> writes audit log, commits image/layer without overwriting direction_note
        self._approve_pending(sheets, runner, "rev_iso_001_approve")
        audit_rows = _read_jsonl(self.project_dir / ".manga" / "gemma4_revision_logs.jsonl")
        self.assertEqual(len(audit_rows), 1)
        self.assertEqual(audit_rows[0]["re_review_verdict"], "PASS")
        self.assertEqual(self.fake_server.master["pages"][0]["panels"][0]["direction_note"], "元の正本演出メモ")
        self.assertEqual(sheets.get_control()["action_trigger"], TRIGGER_IDLE)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)

    def test_layout_only_skips_runpod_and_sam_but_runs_vision_review_and_skill_jsonl(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_lo.json",
            drive_dir=self.project_dir / "drive_lo",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_LAYOUT_ONLY,
                        "revision_instruction": "……今、言っていい？",
                        "reason_why": "冒頭の三点リーダーで呼吸の間を作る",
                        "target_skill": "Shared_Neon_Gemma4",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_lo_001",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        ext = MockExternalApiClient()
        sam = MockSamSegmenter()
        rev_client = MockGemma4RevisionClient()
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=ext,
            gemma4_revision_client=rev_client,
            segmenter=sam,
            page_renderer=MockPageRenderer(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertTrue(res["detail"]["awaiting_approval"])
        self.assertEqual(len(ext.submit_calls), 0)
        self.assertEqual(len(sam.calls), 0)
        self.assertEqual(len(rev_client.plan_calls), 0)
        self.assertEqual(len(rev_client.review_calls), 1)
        self.assertEqual(len(self.fake_server.commits), 0)

        res_app = self._approve_pending(sheets, runner, "rev_lo_001_approve")
        self.assertEqual(res_app["detail"]["skill_jsonl"]["shared_written"], 0)
        res_ext = self._extract_skills(sheets, runner, "rev_lo_001_extract")
        self.assertEqual(res_ext["detail"]["shared_written"], 1)
        self.assertEqual(self.fake_server.master["pages"][0]["panels"][0]["dialogue"][0]["text"], "……今、言っていい？")

    def test_run_gemma4_revision_reject_draft_leaves_master_and_skill_jsonl_clean(self):
        before_head = self.fake_server.head["id"]
        self.fake_server.master["pages"][0]["panels"][0]["direction_note"] = "不変の正本メモ"
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_rev_reject.json",
            drive_dir=self.project_dir / "drive_rev_reject",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "preview_image": "2_Review_Images/orig_preview.png",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "却下される修正絵",
                        "reason_why": "却下時はSkillに記録してはいけない理由",
                        "target_skill": "Shared_Neon_Gemma4",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
                TAB_CONTROL: {
                    "control_id": "MAIN",
                    "request_id": "rev_rej_case_1",
                    "action_trigger": TRIGGER_RUN_GEMMA4_REVISION,
                    "job_status": STATUS_QUEUED,
                },
            },
        )
        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=MockGemma4RevisionClient(),
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )
        r1 = runner.run_once()
        self.assertTrue(r1["detail"]["awaiting_approval"])
        self.assertIsNotNone(self.fake_server.working_draft)

        sheets.update_control(
            {
                "request_id": "rev_rej_case_1_reject",
                "action_trigger": TRIGGER_REJECT_DRAFT,
                "job_status": STATUS_QUEUED,
            }
        )
        r_rej = runner.run_once()
        self.assertEqual(r_rej["action"], "completed")
        self.assertTrue(r_rej["detail"]["rejected"])
        self.assertIsNone(self.fake_server.working_draft)
        self.assertEqual(self.fake_server.head["id"], before_head)
        self.assertEqual(self.fake_server.master["pages"][0]["panels"][0]["direction_note"], "不変の正本メモ")
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "gemma4_only_skills.jsonl"), [])
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])
        self.assertEqual(_read_jsonl(self.project_dir / ".manga" / "gemma4_revision_logs.jsonl"), [])
        self.assertEqual(sheets.list_skills(), [])
        self.assertEqual(sheets.list_reviews()[0]["preview_image"], "2_Review_Images/orig_preview.png")
        self.assertEqual(sheets.list_reviews()[0]["applied_revision"], "")

    def test_live_gemma4_revision_client_enforces_openrouter_dual_gate_and_crusoe_bf16_zdr(self):
        # 1. Dual gate blocks when allow_live_api=False
        blocked = LiveGemma4RevisionClient(allow_live_api=False, env={"OPENROUTER_API_KEY": "sk-test"})
        with self.assertRaises(LiveApiNotAuthorizedError):
            blocked.split_skill_candidates(
                panel_id="p001_01",
                decision=DECISION_REGEN,
                revision_instruction="視線変更",
                human_why="視線誘導を明確にする",
                target_skill_hint="Shared_Neon_Gemma4",
            )

        # 2. Mock transport verifies Crusoe + bf16 + zdr=True + allow_fallbacks=False + data_collection='deny'
        captured = []

        def _fake_transport(url, headers, payload, timeout):
            captured.append(payload)
            return 200, {
                "model": "google/gemma-4-31b-it",
                "provider": "Crusoe",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "gemma4_only_candidates": [],
                                    "shared_candidates": [
                                        {
                                            "category": "camera",
                                            "rule_body": "視線を画面中央へ誘導するカメラ角度を優先する",
                                            "applicability_note": "汎用構図原則",
                                        }
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
            }

        policy = load_policy()
        guarded = GuardedOpenRouterClient(
            policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-fake"},
            transport=_fake_transport,
        )
        live = LiveGemma4RevisionClient(client_override=guarded)
        out = live.split_skill_candidates(
            panel_id="p001_01",
            decision=DECISION_REGEN,
            revision_instruction="視線調整",
            human_why="視線誘導を明確にする",
            target_skill_hint="Shared_Neon_Gemma4",
        )
        self.assertEqual(len(out["shared_candidates"]), 1)
        provider_cfg = captured[0]["provider"]
        self.assertEqual(provider_cfg["order"], ["Crusoe"])
        self.assertFalse(provider_cfg["allow_fallbacks"])
        self.assertEqual(provider_cfg["data_collection"], "deny")
        self.assertTrue(provider_cfg["zdr"])
        self.assertEqual(provider_cfg["quantizations"], ["bf16"])


if __name__ == "__main__":
    unittest.main()
