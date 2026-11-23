"""Unit and integration tests for Gemma 4 v1.2 Python Compiler, Sheets, Runpod/SAM, and JobRunner."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(TESTS_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from gemma4_module.scripts.validate_gemma4 import MODULE_ROOT, load_json, validate_qa_log_entry
from worker_sheets_job_test import FakeMgfServer, sample_master
from worker.external_api import ExternalCallDispatcher, MockExternalApiClient, make_minimal_rgba_png
from worker.gemma4_bridge import (
    Gemma4StateStore,
    MockGemma4V12DirectorClient,
    build_generation_contracts_for_panel,
    compile_v12_output_to_master,
    extract_v12_skill_context,
)
from worker.gemma4_compiler import build_baton_input_from_master
from worker.job_runner import JobRunner
from worker.mgf_bridge import MgfBridge
from worker.pipeline_executor import Phase4PipelineExecutor, apply_segmented_panel_to_master
from worker.runpod_client import build_panel_generation_payload
from worker.sheets_client import (
    MockSheetsClient,
    QUEUE_DONE,
    QUEUE_READY,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_SKILL_GEMMA4,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_RUN_GEMMA4,
    build_queue_bundle_from_master,
)
from worker.state_store import WorkerStateStore


class TestGemma4V12CompilerAndPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project_dir = Path(self._tmp.name)
        self.master = sample_master()
        self.master["characters"] = [
            {"id": "nao", "name": "奈緒", "prompt": "Japanese woman, loose wavy brown hair"},
            {"id": "shinji", "name": "真治", "prompt": "Japanese man, neat dark hair"},
        ]
        self.master["scenes"].append({"id": "scene_02", "name": "Hotel", "direction": "dim bedroom"})
        self.master["pages"][0]["layout_id"] = "full"
        p1 = self.master["pages"][0]["panels"][0]
        p1["visual"]["character"] = "nao"
        p1["dialogue"][0]["speaker"] = "nao"

        self.baton_in = load_json(MODULE_ROOT / "mocks/v12/baton_chunk01_input.json")
        self.baton_out = load_json(MODULE_ROOT / "mocks/v12/baton_chunk01_output.json")
        self.master_schema = json.loads((ROOT / "schemas" / "master.schema.json").read_text(encoding="utf-8"))

        self.server = FakeMgfServer()
        self.server.master = self.master
        base_url = self.server.start()
        self.mgf = MgfBridge(base_url)

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def test_extract_v12_skill_context_supports_japanese_headers_and_blocks_blank_approval(self) -> None:
        rows = [
            {
                "rule_id": "G4-001",
                "有効": "TRUE",
                "承認ステータス": "Approved",
                "カテゴリ": "前後接続",
                "ルール本文": "prev_bridge から直結させる",
                "追加日": "2026-11-23",
            },
            {
                "rule_id": "G4-002",
                "有効": "",
                "承認ステータス": "",
                "カテゴリ": "チャンク維持",
                "ルール本文": "未承認のままの初期行",
                "追加日": "2026-11-23",
            },
            {
                "rule_id": "G4-003",
                "有効": "FALSE",
                "承認ステータス": "Approved",
                "カテゴリ": "3D構図固定",
                "ルール本文": "無効化された行",
                "追加日": "2026-11-23",
            },
            {
                "rule_id": "G4-011",
                "有効": "TRUE",
                "承認ステータス": "Approved",
                "カテゴリ": "生成順序分岐",
                "ルール本文": "pose_firstはプリビズ絶対固定",
                "追加日": "2026-11-23",
            },
            {
                "rule_id": "G4-012",
                "有効": "TRUE",
                "承認ステータス": "Approved",
                "カテゴリ": "接触結合分岐",
                "ルール本文": "coupledは統合visual.prompt主軸",
                "追加日": "2026-11-23",
            },
        ]
        ctx = extract_v12_skill_context(rows)
        self.assertEqual([r["rule_id"] for r in ctx["approved_rules"]], ["G4-001", "G4-011", "G4-012"])
        self.assertEqual(ctx["approved_rules"][0]["category"], "continuity")
        self.assertEqual(ctx["approved_rules"][1]["category"], "camera")
        self.assertEqual(ctx["approved_rules"][2]["category"], "prompt")
        self.assertEqual(set(ctx["blocked_rule_ids"]), {"G4-002", "G4-003"})

    def test_compile_v12_output_matches_section3_and_passes_master_schema_and_validate_master(self) -> None:
        uploaded_refs = {
            "p004_02": [
                {
                    "id": "ref_p004_02_nao",
                    "path": "references/p004_02_nao.png",
                    "origin": "blender",
                    "purpose": "pose",
                    "enabled": True,
                    "scope": "character",
                    "role": "previs_char",
                    "character_id": "nao",
                }
            ],
            "p004_03": [
                {
                    "id": "ref_p004_03_all",
                    "path": "references/p004_03_all.png",
                    "origin": "blender",
                    "purpose": "composition",
                    "enabled": True,
                    "scope": "panel",
                    "role": "previs_all",
                }
            ],
        }
        compiled = compile_v12_output_to_master(
            self.master,
            self.baton_out,
            baton_input=self.baton_in,
            uploaded_refs_by_panel=uploaded_refs,
        )

        # Inserted immediately after page_001
        self.assertEqual([pg["id"] for pg in compiled["pages"]], ["page_001", "page_004"])
        pg4 = compiled["pages"][1]
        self.assertNotIn("composition", pg4)
        self.assertEqual(pg4["layout_id"], "3step_emphasis")
        self.assertEqual(len(pg4["panels"]), 3)

        p1, p2, p3 = pg4["panels"]
        # line_style mapping
        self.assertEqual(p1["line"], {"width": 1.2})
        self.assertEqual(p3["line"], {"width": 0.85})
        # segment & asset & visual defaults
        self.assertEqual(p3["segment"], {"target": "person", "invert": False, "feather": 1.2})
        self.assertEqual(p3["asset"], {"source": "generated", "locked": False, "file": None})
        self.assertEqual(p3["visual"]["model"], "workflow_default")
        self.assertEqual(p3["visual"]["width"], 768)
        self.assertEqual(p3["visual"]["height"], 1024)
        self.assertEqual(p3["layout"]["slot"], 3)
        self.assertEqual(p3["layout"]["rect"], {"x": 0.0, "y": 0.57, "w": 1.0, "h": 0.43})
        # dialogue & sfx mapping
        self.assertEqual(p3["dialogue"][0]["id"], "p004_03_d01")
        self.assertEqual(p3["dialogue"][0]["direction"], "vertical")
        self.assertEqual(p3["sfx"][0]["id"], "p004_03_sfx01")
        self.assertEqual(p3["sfx"][0]["font_size"], 26)
        self.assertEqual(p3["sfx"][0]["font_family"], "gothic")
        # layers & reference_assets
        char_layers = [l for l in p3["layers"] if l["type"] == "character"]
        self.assertEqual([l["character_id"] for l in char_layers], ["nao", "shinji"])
        self.assertEqual(char_layers[0]["group_id"], "grp_p004_03")
        self.assertEqual(p3["reference_assets"][0]["role"], "previs_all")
        self.assertEqual(p2["reference_assets"][0]["role"], "previs_char")

        # Validate compiled master against schemas/master.schema.json
        Draft202012Validator(self.master_schema).validate(compiled)

        # Validate compiled master against shared/model.mjs validateMaster
        node_chk = subprocess.run(
            [
                "node",
                "--input-type=module",
                "-e",
                "import fs from 'node:fs'; import { validateMaster } from './shared/model.mjs'; "
                "const data = JSON.parse(fs.readFileSync(0, 'utf8')); validateMaster(data);",
            ],
            input=json.dumps(compiled, ensure_ascii=False),
            text=True,
            encoding="utf-8",
            cwd=str(ROOT),
            capture_output=True,
            check=False,
        )
        self.assertEqual(node_chk.returncode, 0, node_chk.stderr or node_chk.stdout)

        # Re-compiling while p004_03.asset is locked preserves locked asset
        compiled["pages"][1]["panels"][2]["asset"] = {
            "source": "manual",
            "locked": True,
            "file": "/assets/locked_p004_03.png",
        }
        recompiled = compile_v12_output_to_master(
            compiled,
            self.baton_out,
            baton_input=self.baton_in,
        )
        self.assertEqual(
            recompiled["pages"][1]["panels"][2]["asset"],
            {"source": "manual", "locked": True, "file": "/assets/locked_p004_03.png"},
        )

    def test_unified_generation_contracts_and_coupled_sam_occlusion(self) -> None:
        compiled = compile_v12_output_to_master(
            self.master,
            self.baton_out,
            baton_input=self.baton_in,
            uploaded_refs_by_panel={
                "p004_02": [
                    {
                        "id": "ref_p004_02_nao",
                        "path": "references/p004_02_nao.png",
                        "origin": "blender",
                        "purpose": "pose",
                        "enabled": True,
                        "scope": "character",
                        "role": "previs_char",
                        "character_id": "nao",
                    }
                ],
                "p004_03": [
                    {
                        "id": "ref_p004_03_merged",
                        "path": "references/p004_03_merged.png",
                        "origin": "blender",
                        "purpose": "composition",
                        "enabled": True,
                        "scope": "panel",
                        "role": "merged_ref",
                    }
                ],
            },
        )
        p2 = compiled["pages"][1]["panels"][1]
        p3 = compiled["pages"][1]["panels"][2]

        c_sep = build_generation_contracts_for_panel(p2)
        self.assertEqual(len(c_sep), 1)
        self.assertEqual(c_sep[0]["character_id"], "nao")
        self.assertEqual(c_sep[0]["reference_assets"][0]["role"], "previs_char")

        c_coupled = build_generation_contracts_for_panel(p3)
        self.assertEqual(len(c_coupled), 1)
        self.assertEqual(c_coupled[0]["coupling_mode"], "coupled")
        self.assertEqual(c_coupled[0]["reference_assets"][0]["role"], "merged_ref")

        # Runpod payload handles merged_ref as primary composition
        payload = build_panel_generation_payload(
            master=compiled,
            panel=p3,
            panel_id="p004_03",
            character_ids=["nao", "shinji"],
            uploaded_refs=p3["reference_assets"],
            ref_image_bytes=[make_minimal_rgba_png(16, 16)],
            previs_mode="group",
        )
        self.assertEqual(payload["coupling_mode"], "coupled")
        self.assertEqual(payload["input_image_roles"][0]["role"], "merged_ref")
        self.assertEqual(payload["input_image_roles"][0]["priority"], "primary_composition")

        # Pipeline executor sets has_occlusion=True on post-SAM coupled multi-char layers
        sheets = MockSheetsClient(state_path=self.project_dir / "sheets_sam.json")
        store = WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        dispatcher = ExternalCallDispatcher(state_store=store, client=MockExternalApiClient())
        self.server.master = compiled
        executor = Phase4PipelineExecutor(project_dir=self.project_dir, sheets=sheets, mgf=self.mgf, dispatcher=dispatcher)
        updates = executor.generate_and_segment_batch(
            job_id="job_coupled_01",
            call_prefix="ep",
            master=compiled,
            items=[
                {
                    "panel_id": "p004_03",
                    "page_id": "page_004",
                    "panel": p3,
                    "row": {"coupling_mode": "coupled"},
                    "character_ids": ["nao", "shinji"],
                    "uploaded_refs": p3["reference_assets"],
                    "ref_image_bytes": [make_minimal_rgba_png(16, 16)],
                    "previs_mode": "group",
                }
            ],
        )
        layers_out = updates["p004_03"]["character_layers"]
        self.assertEqual(len(layers_out), 2)
        self.assertTrue(all(l["has_occlusion"] is True for l in layers_out))

        # Queue bundle propagates branching columns
        q_rows, _ = build_queue_bundle_from_master(compiled)
        q_p3 = next(r for r in q_rows if r["panel_id"] == "p004_03")
        self.assertEqual(q_p3["staging_mode"], "pose_first")
        self.assertEqual(q_p3["coupling_mode"], "coupled")
        self.assertEqual(q_p3["previs_scope"], "group")
        self.assertEqual(q_p3["interaction_type"], "intimacy")

    def test_job_runner_executes_v12_baton_handoff_and_updates_queue_and_state(self) -> None:
        drive_dir = self.project_dir / "drive_v12"
        (drive_dir / "1_Queue_Images").mkdir(parents=True, exist_ok=True)
        (drive_dir / "1_Queue_Images" / "p004_02.nao.png").write_bytes(make_minimal_rgba_png(16, 16))
        (drive_dir / "1_Queue_Images" / "p004_03.all.png").write_bytes(make_minimal_rgba_png(16, 16))

        handoff = copy.deepcopy(self.baton_in)
        del handoff["skill_context"]
        del handoff["previs_assets"]

        sheets = MockSheetsClient(
            state_path=self.project_dir / "sheets_v12.json",
            drive_dir=drive_dir,
            initial_data={
                TAB_QUEUE: [
                    {
                        "panel_id": "p004_02",
                        "requires_previs": True,
                        "previs_mode": "single",
                        "character_ids": "nao",
                        "status": QUEUE_READY,
                    },
                    {
                        "panel_id": "p004_03",
                        "requires_previs": True,
                        "previs_mode": "group",
                        "character_ids": "nao,shinji",
                        "previs_all": "1_Queue_Images/p004_03.all.png",
                        "status": QUEUE_READY,
                    },
                ],
                TAB_QUEUE_CHARACTERS: [
                    {
                        "entry_id": "p004_02__nao",
                        "panel_id": "p004_02",
                        "character_id": "nao",
                        "character_name": "奈緒",
                        "previs_image": "1_Queue_Images/p004_02.nao.png",
                    }
                ],
                TAB_SKILL_GEMMA4: [
                    {
                        "rule_id": "G4-001",
                        "有効": "TRUE",
                        "承認ステータス": "Approved",
                        "カテゴリ": "前後接続",
                        "ルール本文": "prev_bridge から直結させる",
                        "追加日": "2026-11-23",
                    },
                    {
                        "rule_id": "G4-999-UNAPPROVED",
                        "有効": "",
                        "承認ステータス": "",
                        "カテゴリ": "密度維持",
                        "ルール本文": "未承認ルール本文",
                        "追加日": "2026-11-23",
                    },
                ],
                TAB_CONTROL: {
                    "request_id": "req_v12_baton_01",
                    "action_trigger": TRIGGER_RUN_GEMMA4,
                    "contract_version": "1.2",
                    "baton_handoff": handoff,
                },
            },
        )

        runner = JobRunner(
            project_dir=self.project_dir,
            sheets=sheets,
            mgf=self.mgf,
            gemma4_client=MockGemma4V12DirectorClient(),
        )
        res = runner.run_once()
        self.assertEqual(res["action"], "completed", res)
        self.assertEqual(res["detail"]["contract_version"], "1.2.0")
        self.assertEqual(res["detail"]["processed_panels"], ["p004_01", "p004_02", "p004_03"])
        self.assertTrue(res["detail"]["awaiting_approval"])
        self.assertEqual(sheets.get_control()["job_status"], STATUS_AWAITING_APPROVAL)
        # Canonical master & next_state remain unchanged until human approval
        self.assertEqual([pg["id"] for pg in self.server.master["pages"]], ["page_001"])
        self.assertIsNone(Gemma4StateStore(self.project_dir / ".manga" / "gemma4_state.json").get_scene_record("scene_02"))
        self.assertIsNotNone(self.server.working_draft)

        # Human approves the staged Working Draft
        sheets.update_control({"request_id": "req_v12_approve_01", "action_trigger": TRIGGER_APPROVE_DRAFT})
        res_app = runner.run_once()
        self.assertEqual(res_app["action"], "completed", res_app)
        self.assertEqual(sheets.get_control()["job_status"], STATUS_COMPLETED)
        self.assertIsNone(self.server.working_draft)

        # Page inserted cleanly into canonical master after page_001
        self.assertEqual([pg["id"] for pg in self.server.master["pages"]], ["page_001", "page_004"])
        pg4 = self.server.master["pages"][1]
        self.assertEqual(pg4["panels"][2]["coupling_mode"], "coupled")
        self.assertEqual(pg4["panels"][2]["line"], {"width": 0.85})
        self.assertTrue(
            any(r.get("role") == "previs_all" for r in pg4["panels"][2].get("reference_assets") or [])
        )

        # 1_Queue updated with branching columns & Done status
        q_by_id = {r["panel_id"]: r for r in sheets.list_queue()}
        self.assertEqual(q_by_id["p004_01"]["status"], QUEUE_DONE)
        self.assertEqual(q_by_id["p004_01"]["staging_mode"], "direction_first")
        self.assertEqual(q_by_id["p004_03"]["coupling_mode"], "coupled")
        self.assertEqual(q_by_id["p004_03"]["interaction_type"], "intimacy")

        # next_state persisted cleanly in Gemma4StateStore
        st = Gemma4StateStore(self.project_dir / ".manga" / "gemma4_state.json").get_scene_record("scene_02")
        self.assertIsNotNone(st)
        self.assertEqual(st["last_panel_id"], "p004_03")
        self.assertIsInstance(st["next_state"], str)

        # Sanitized QA log matches schema & contains no raw dialogue
        log_file = self.project_dir / ".manga" / "gemma4_qa_logs.jsonl"
        log_text = log_file.read_text(encoding="utf-8")
        entry = json.loads(log_text.splitlines()[-1])
        self.assertEqual(entry["pass_fail"], "PASS")
        self.assertEqual(entry["schema_version"], "1.2.0")
        self.assertEqual(validate_qa_log_entry(entry), [])
        self.assertNotIn("見落とさないで", log_text)


if __name__ == "__main__":
    unittest.main()
