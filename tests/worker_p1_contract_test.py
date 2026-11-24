"""P1 Contract & Regression Tests (offline, zero GPU, zero network):

- P1-01: Master -> Sheets one-way sync (SYNC_MASTER trigger + Studio durable request outbox),
         diff-preserving sync on same episode, auto-archive + clean replace on project/episode switch,
         zero mutation to canonical master or 3_Skill_Gemma4.
- P1-02: Decoupling work revision (RUN_REBUILD / RUN_GEMMA4_REVISION / APPROVE_DRAFT) from
         Skill extraction (EXTRACT_SKILLS); multi-source collection (.manga/learning_sources.jsonl +
         PC Studio history/edits.jsonl) with idempotent deduplication and rejection isolation.
- P1-03: Orthogonal classification axes: security track (gemma4_only vs shared_neon_gemma4),
         rule_scope (model_agnostic vs qwen_edit/comfy_sdxl/gemini), scene_tone (all/gag/battle/
         romance/serious/explicit), layout/sfx categories, explicit auto-quarantine, and
         extract_approved_skill_rules(target_model=..., scene_tone=...) filtering.
- P1-04: Pre-publish reflection notes (2_Review decision='OK' + human reason_why) collected cleanly
         by EXTRACT_SKILLS without requiring image regeneration or new AppSheet tabs.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from worker_sheets_job_test import FakeMgfServer, sample_master
from worker.external_api import MockExternalApiClient
from worker.gemma4_revision import (
    MockGemma4RevisionClient,
    extract_approved_skill_rules,
    read_learning_sources,
)
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import MockPageRenderer
from worker.sam_segmenter import MockSamSegmenter
from worker.sheets_client import (
    DECISION_LAYOUT_ONLY,
    DECISION_OK,
    DECISION_REGEN,
    MockSheetsClient,
    SKILL_APPROVED,
    SKILL_CANDIDATE,
    SKILL_SCOPE_AGNOSTIC,
    SKILL_SCOPE_COMFY_SDXL,
    SKILL_SCOPE_QWEN_EDIT,
    SKILL_TONE_ALL,
    SKILL_TONE_BATTLE,
    SKILL_TONE_EXPLICIT,
    SKILL_TONE_GAG,
    STATUS_COMPLETED,
    STATUS_QUEUED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_EXTRACT_SKILLS,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_GEMMA4_REVISION,
    TRIGGER_RUN_REBUILD,
    TRIGGER_SYNC_MASTER,
)
from worker.state_store import atomic_write_json


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class P1ContractTests(unittest.TestCase):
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

    def _make_runner(self, sheets: MockSheetsClient, rev_client: MockGemma4RevisionClient | None = None) -> JobRunner:
        return JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            external_api=MockExternalApiClient(),
            gemma4_revision_client=rev_client or MockGemma4RevisionClient(forced_verdict="PASS"),
            segmenter=MockSamSegmenter(),
            page_renderer=MockPageRenderer(),
        )

    def _trigger(self, sheets: MockSheetsClient, runner: JobRunner, trigger: str, req_id: str) -> dict:
        sheets.update_control(
            {
                "request_id": req_id,
                "action_trigger": trigger,
                "job_status": STATUS_QUEUED,
            }
        )
        return runner.run_once()

    # ---- P1-01: Master -> Sheets One-Way Sync ----

    def test_p1_01_sync_master_diff_preserves_mobile_inputs_and_seeds_missing_reviews(self):
        # Add a second canonical panel p001_02 so diff sync seeds its missing 2_Review row
        p2 = copy.deepcopy(self.fake_server.master["pages"][0]["panels"][0])
        p2["id"] = "p001_02"
        self.fake_server.master["pages"][0]["panels"].append(p2)
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_sync_same.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "direction_request": "スマホで入れた演出要望",
                        "previs_all": "1_Queue_Images/p001_01_all.png",
                        "status": "Ready",
                    }
                ],
                TAB_QUEUE_CHARACTERS: [
                    {
                        "entry_id": "p001_01__yui",
                        "panel_id": "p001_01",
                        "character_id": "yui",
                        "character_name": "結衣",
                        "previs_image": "1_Queue_Images/p001_01_yui.png",
                    }
                ],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_LAYOUT_ONLY,
                        "revision_instruction": "既存レビュー指示",
                        "reason_why": "既存レビュー理由",
                        "target_skill": "Shared_Neon_Gemma4",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
            },
        )
        master_before = copy.deepcopy(self.fake_server.master)
        runner = self._make_runner(sheets)

        res = self._trigger(sheets, runner, TRIGGER_SYNC_MASTER, "sync_same_001")
        self.assertEqual(res["action"], "completed", res)
        self.assertFalse(res["detail"]["switched"])
        self.assertIsNone(res["detail"]["archive_path"])
        # Canonical master must NEVER be mutated by SYNC_MASTER
        self.assertEqual(self.fake_server.master, master_before)
        self.assertEqual(len(self.fake_server.commits), 0)

        # Mobile inputs in 1_Queue & 1_Queue_Characters preserved
        q_by_id = {r["panel_id"]: r for r in sheets.list_queue()}
        self.assertEqual(q_by_id["p001_01"]["direction_request"], "スマホで入れた演出要望")
        self.assertEqual(q_by_id["p001_01"]["previs_all"], "1_Queue_Images/p001_01_all.png")
        c_by_id = {r["entry_id"]: r for r in sheets.list_queue_characters()}
        self.assertEqual(c_by_id["p001_01__yui"]["previs_image"], "1_Queue_Images/p001_01_yui.png")

        # Existing 2_Review row untouched while missing canonical panels are seeded
        rev_by_id = {r["panel_id"]: r for r in sheets.list_reviews()}
        self.assertEqual(rev_by_id["p001_01"]["revision_instruction"], "既存レビュー指示")
        self.assertIn("p001_02", rev_by_id)
        self.assertEqual(rev_by_id["p001_02"]["page_id"], "page_001")

    def test_p1_01_project_switch_archives_old_rows_and_replaces_without_touching_skills(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_sync_switch.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_QUEUE_CHARACTERS: [],
                TAB_REVIEW: [],
                TAB_SKILL_GEMMA4: [
                    {
                        "rule_id": "skill_0001",
                        "enabled": True,
                        "approval_status": SKILL_APPROVED,
                        "category": "layout",
                        "rule_body": "効果音はコマの余白を壊さないサイズに抑える",
                        "target_skill": "Shared_Neon_Gemma4",
                        "rule_scope": SKILL_SCOPE_AGNOSTIC,
                        "scene_tone": SKILL_TONE_ALL,
                    }
                ],
            },
        )
        runner = self._make_runner(sheets)

        # Initial sync of Episode 1
        res1 = self._trigger(sheets, runner, TRIGGER_SYNC_MASTER, "sync_ep1")
        self.assertEqual(res1["action"], "completed", res1)
        self.assertFalse(res1["detail"]["switched"])
        self.assertIn("p001_01", [r["panel_id"] for r in sheets.list_queue()])

        # Switch canonical master to Episode 2 (different title + new panel IDs)
        ep2 = copy.deepcopy(sample_master())
        ep2["project"] = {"id": "work_b", "title": "第2話 新しい朝", "subtitle": "ep02"}
        ep2["pages"][0]["id"] = "ep2_page_001"
        ep2["pages"][0]["panels"] = [
            {
                **copy.deepcopy(ep2["pages"][0]["panels"][0]),
                "id": "ep2_p001_01",
            }
        ]
        self.fake_server.master = ep2

        # Enqueue via Studio durable request file (.manga/sheets-sync-requests/)
        req_dir = self.project_dir / ".manga" / "sheets-sync-requests"
        req_dir.mkdir(parents=True, exist_ok=True)
        req_file = req_dir / "studio_sync_master_ep2.json"
        atomic_write_json(
            req_file,
            {
                "schema_version": 1,
                "request_id": "studio_sync_master_ep2",
                "action": TRIGGER_SYNC_MASTER,
                "actor": "studio",
                "status": "PENDING",
                "options": {},
                "created_at": "2026-11-24T07:00:00Z",
            },
        )

        # Worker poll drains Studio request even when 4_Control is IDLE
        poll_res = runner.run_once()
        self.assertEqual(poll_res["action"], "synced", poll_res)
        self.assertEqual(len(poll_res["studio_requests"]["completed"]), 1)

        req_after = json.loads(req_file.read_text(encoding="utf-8"))
        self.assertEqual(req_after["status"], "DONE")
        self.assertTrue(req_after["result"]["switched"])
        archive_rel = req_after["result"]["archive_path"]
        self.assertTrue(archive_rel)
        archive_full = self.project_dir / archive_rel
        self.assertTrue(archive_full.exists())
        archive_data = json.loads(archive_full.read_text(encoding="utf-8"))
        self.assertIn("p001_01", [r["panel_id"] for r in archive_data["1_Queue"]])

        # New Sheets rows cleanly replaced with Episode 2; 3_Skill_Gemma4 remains intact!
        self.assertEqual([r["panel_id"] for r in sheets.list_queue()], ["ep2_p001_01"])
        self.assertEqual([r["panel_id"] for r in sheets.list_reviews()], ["ep2_p001_01"])
        self.assertEqual(len(sheets.list_skills()), 1)
        self.assertEqual(sheets.list_skills()[0]["rule_id"], "skill_0001")

    # ---- P1-02 / P1-03 / P1-04: Decoupled Skill Extraction + Axes + Pre-publish OK Reflections ----

    def test_p1_02_work_revision_does_not_emit_skills_and_rejected_revisions_are_excluded(self):
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_decoupled.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_01",
                        "page_id": "page_001",
                        "decision": DECISION_REGEN,
                        "revision_instruction": "バトルシーンの打撃角度を強調",
                        "reason_why": "バトル場面では拳の軌跡を見せて迫力を高める",
                        "target_skill": "Shared_Neon_Gemma4",
                        "applied_revision": "",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
            },
        )
        rev_client = MockGemma4RevisionClient(forced_verdict="PASS")
        runner = self._make_runner(sheets, rev_client=rev_client)

        # 1. Run revision -> AWAITING_APPROVAL: zero Skill split calls, zero Skill rows
        res1 = self._trigger(sheets, runner, TRIGGER_RUN_GEMMA4_REVISION, "rev_reject_01")
        self.assertTrue(res1["detail"]["awaiting_approval"])
        self.assertEqual(len(rev_client.split_calls), 0)
        self.assertEqual(sheets.list_skills(), [])

        # 2. Reject draft -> MUST NOT record into learning_sources.jsonl
        rej = self._trigger(sheets, runner, TRIGGER_REJECT_DRAFT, "rev_reject_01_rej")
        self.assertTrue(rej["detail"]["rejected"])
        self.assertEqual(read_learning_sources(self.project_dir), [])

        # 3. Run revision again & APPROVE -> records learning source, STILL zero Skill rows until EXTRACT_SKILLS
        res2 = self._trigger(sheets, runner, TRIGGER_RUN_GEMMA4_REVISION, "rev_approve_02")
        self.assertTrue(res2["detail"]["awaiting_approval"])
        app = self._trigger(sheets, runner, TRIGGER_APPROVE_DRAFT, "rev_approve_02_ok")
        self.assertTrue(app["detail"]["approved"])
        self.assertEqual(len(rev_client.split_calls), 0)
        self.assertEqual(sheets.list_skills(), [])
        self.assertEqual(_read_jsonl(self.project_dir / "learning" / "shared_skills.jsonl"), [])
        self.assertEqual(len(read_learning_sources(self.project_dir)), 1)

        # 4. Run EXTRACT_SKILLS -> now extracts with battle tone + model_agnostic scope
        ext = self._trigger(sheets, runner, TRIGGER_EXTRACT_SKILLS, "extract_001")
        self.assertEqual(ext["action"], "completed", ext)
        self.assertEqual(ext["detail"]["extracted_sources_count"], 1)
        self.assertEqual(ext["detail"]["shared_written"], 1)
        skills = sheets.list_skills()
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["approval_status"], SKILL_CANDIDATE)
        self.assertFalse(skills[0]["enabled"])
        self.assertEqual(skills[0]["rule_scope"], SKILL_SCOPE_AGNOSTIC)
        self.assertEqual(skills[0]["scene_tone"], SKILL_TONE_BATTLE)

        # 5. Re-running EXTRACT_SKILLS is strictly idempotent (zero duplicate extraction)
        ext2 = self._trigger(sheets, runner, TRIGGER_EXTRACT_SKILLS, "extract_002")
        self.assertEqual(ext2["detail"]["extracted_sources_count"], 0)
        self.assertEqual(ext2["detail"]["skipped_already_extracted"], 1)
        self.assertEqual(len(sheets.list_skills()), 1)

    def test_p1_03_and_p1_04_multi_source_scope_tone_quarantine_and_filtering(self):
        # Seed PC Studio manual edit history (SFX layout rule + Qwen model-specific rule)
        history_dir = self.project_dir / "history"
        history_dir.mkdir(parents=True, exist_ok=True)
        studio_edits = [
            {
                "revision_id": "abc123def456",
                "revision_after": 2,
                "panel_id": "p001_01",
                "category": "効果音",
                "target_skill": "name_layout",
                "reason": "ギャグ場面でも効果音が大きすぎてキャラの顔に被らない配置にする",
                "reason_source": "manual",
                "include_in_learning": True,
                "backend": "mock",
            },
            {
                "revision_id": "abc123def789",
                "revision_after": 3,
                "panel_id": "p001_02",
                "category": "プロンプト",
                "target_skill": "prompt_generation",
                "reason": "Qwen-Image-Edit のプロンプトでは背景指定を短く保ち線画崩れを防ぐ",
                "reason_source": "manual",
                "include_in_learning": True,
                "backend": "qwen_edit",
            },
            {
                # Auto-inferred edit (not manual) MUST be ignored
                "revision_id": "auto99999999",
                "revision_after": 4,
                "panel_id": "p001_02",
                "category": "セリフ本文",
                "target_skill": "name_layout",
                "reason": "自動推定の差分メモ",
                "reason_source": "inferred",
                "include_in_learning": True,
            },
        ]
        (history_dir / "edits.jsonl").write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in studio_edits) + "\n",
            encoding="utf-8",
        )

        # Seed P1-04 pre-publish OK reflection (no image redraw, explicit tone -> auto-quarantined from shared)
        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_multi_source.json",
            drive_dir=self.project_dir / "drive",
            initial_data={
                TAB_QUEUE: [],
                TAB_REVIEW: [
                    {
                        "panel_id": "p001_02",
                        "page_id": "page_001",
                        "decision": DECISION_OK,
                        "revision_instruction": "",
                        "reason_why": "公開前確認メモ：余白のバランスが良くフキダシの視線誘導が自然だった",
                        "target_skill": "Shared_Neon_Gemma4",
                    }
                ],
                TAB_SKILL_GEMMA4: [],
            },
        )
        runner = self._make_runner(sheets)

        ext = self._trigger(sheets, runner, TRIGGER_EXTRACT_SKILLS, "extract_multi_001")
        self.assertEqual(ext["action"], "completed", ext)
        self.assertEqual(ext["detail"]["extracted_sources_count"], 3)
        self.assertEqual(ext["detail"]["sources_by_type"].get("studio_edit"), 2)
        self.assertEqual(ext["detail"]["sources_by_type"].get("pre_publish_reflection"), 1)

        skills = sheets.list_skills()
        sfx_rule = next(s for s in skills if "効果音" in s["rule_body"])
        self.assertEqual(sfx_rule["category"], "sfx")
        self.assertEqual(sfx_rule["rule_scope"], SKILL_SCOPE_AGNOSTIC)
        self.assertEqual(sfx_rule["scene_tone"], SKILL_TONE_GAG)

        qwen_rule = next(s for s in skills if "Qwen-Image-Edit" in s["rule_body"])
        self.assertEqual(qwen_rule["rule_scope"], SKILL_SCOPE_QWEN_EDIT)

        reflect_rule = next(s for s in skills if "公開前確認メモ" in s["rule_body"])
        self.assertEqual(reflect_rule["category"], "layout")
        self.assertEqual(reflect_rule["rule_scope"], SKILL_SCOPE_AGNOSTIC)

        # Verify extract_approved_skill_rules filters by target_model & scene_tone cleanly
        sample_approved = [
            {
                "rule_id": "r_universal",
                "enabled": True,
                "approval_status": SKILL_APPROVED,
                "category": "layout",
                "rule_body": "普遍レイアウト",
                "rule_scope": SKILL_SCOPE_AGNOSTIC,
                "scene_tone": SKILL_TONE_ALL,
            },
            {
                "rule_id": "r_qwen_only",
                "enabled": True,
                "approval_status": SKILL_APPROVED,
                "category": "prompt",
                "rule_body": "Qwen固有制約",
                "rule_scope": SKILL_SCOPE_QWEN_EDIT,
                "scene_tone": SKILL_TONE_ALL,
            },
            {
                "rule_id": "r_comfy_only",
                "enabled": True,
                "approval_status": SKILL_APPROVED,
                "category": "prompt",
                "rule_body": "Comfy SDXL固有制約",
                "rule_scope": SKILL_SCOPE_COMFY_SDXL,
                "scene_tone": SKILL_TONE_ALL,
            },
            {
                "rule_id": "r_gag_only",
                "enabled": True,
                "approval_status": SKILL_APPROVED,
                "category": "sfx",
                "rule_body": "ギャグ専用効果音",
                "rule_scope": SKILL_SCOPE_AGNOSTIC,
                "scene_tone": SKILL_TONE_GAG,
            },
            {
                "rule_id": "r_explicit_only",
                "enabled": True,
                "approval_status": SKILL_APPROVED,
                "category": "acting",
                "rule_body": "濃厚表現専用",
                "rule_scope": SKILL_SCOPE_AGNOSTIC,
                "scene_tone": SKILL_TONE_EXPLICIT,
            },
        ]
        for_qwen_gag = [
            r["rule_id"]
            for r in extract_approved_skill_rules(sample_approved, target_model=SKILL_SCOPE_QWEN_EDIT, scene_tone=SKILL_TONE_GAG)
        ]
        self.assertEqual(for_qwen_gag, ["r_universal", "r_qwen_only", "r_gag_only"])

        for_comfy_battle = [
            r["rule_id"]
            for r in extract_approved_skill_rules(sample_approved, target_model=SKILL_SCOPE_COMFY_SDXL, scene_tone=SKILL_TONE_BATTLE)
        ]
        self.assertEqual(for_comfy_battle, ["r_universal", "r_comfy_only"])


if __name__ == "__main__":
    unittest.main()
