"""Offline tests for Gemma 4 v1.2 BATON_HANDOFF skill, schemas, validator, and smoke runner."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gemma4_module.scripts.gemma4_smoke import run_gemma4_smoke
from gemma4_module.scripts.openrouter_client import GuardedOpenRouterClient, load_policy
from gemma4_module.scripts.validate_gemma4 import MODULE_ROOT, load_json
from gemma4_module.scripts.validate_gemma4_v12 import (
    validate_v12_chunk_sequence,
    validate_v12_input_contract,
    validate_v12_pair,
)


class TestGemma4V12Validation(unittest.TestCase):
    def setUp(self) -> None:
        self.in1 = load_json(MODULE_ROOT / "mocks/v12/baton_chunk01_input.json")
        self.out1 = load_json(MODULE_ROOT / "mocks/v12/baton_chunk01_output.json")

    def test_valid_v12_baton_passes_including_negative_cutout_phrases(self) -> None:
        self.assertEqual(validate_v12_input_contract(self.in1), [])
        res = validate_v12_pair(self.in1, self.out1)
        self.assertTrue(res.passed, res.findings)

    def test_rejects_transparent_background_and_manga_sfx_font(self) -> None:
        bad_bg = copy.deepcopy(self.out1)
        bad_bg["pages"][0]["panels"][0]["background"] = {"type": "transparent"}
        res_bg = validate_v12_pair(self.in1, bad_bg)
        self.assertFalse(res_bg.passed)
        self.assertIn("ERR_BACKGROUND_TRANSPARENT_FORBIDDEN", res_bg.error_codes)

        bad_sfx = copy.deepcopy(self.out1)
        bad_sfx["pages"][0]["panels"][1]["sfx"][0]["font_family"] = "manga"
        res_sfx = validate_v12_pair(self.in1, bad_sfx)
        self.assertFalse(res_sfx.passed)
        self.assertIn("ERR_SFX_FONT_FORBIDDEN", res_sfx.error_codes)

    def test_rejects_quality_tags_and_positive_balloon_contamination(self) -> None:
        bad_q = copy.deepcopy(self.out1)
        bad_q["pages"][0]["panels"][0]["visual"]["prompt"] += ", masterpiece, best quality, <lora:test:0.8>"
        res_q = validate_v12_pair(self.in1, bad_q)
        self.assertFalse(res_q.passed)
        self.assertIn("ERR_PROMPT_QUALITY_TAG_CONTAMINATION", res_q.error_codes)

        bad_contam = copy.deepcopy(self.out1)
        bad_contam["pages"][0]["panels"][0]["layer_prompts"]["nao"] += ", add speech bubble and detailed background"
        res_c = validate_v12_pair(self.in1, bad_contam)
        self.assertFalse(res_c.passed)
        self.assertIn("ERR_I2I_PROMPT_CONTAMINATION", res_c.error_codes)

    def test_rejects_pose_first_and_color_mapping_violations(self) -> None:
        bad_previs = copy.deepcopy(self.out1)
        bad_previs["pages"][0]["panels"][2]["requires_previs"] = False
        res_pv = validate_v12_pair(self.in1, bad_previs)
        self.assertFalse(res_pv.passed)
        self.assertIn("ERR_PREVIS_REF_MISSING", res_pv.error_codes)

        bad_char = copy.deepcopy(self.out1)
        del bad_char["pages"][0]["panels"][2]["layer_prompts"]["shinji"]
        res_ch = validate_v12_pair(self.in1, bad_char)
        self.assertFalse(res_ch.passed)
        self.assertIn("ERR_PREVIS_CHARACTER_MISMATCH", res_ch.error_codes)

    def test_rejects_panel_count_and_layout_mismatch(self) -> None:
        bad_cnt = copy.deepcopy(self.out1)
        bad_cnt["pages"][0]["panels"].pop()
        res_cnt = validate_v12_pair(self.in1, bad_cnt)
        self.assertFalse(res_cnt.passed)
        self.assertIn("ERR_SCHEMA_OUTPUT_INVALID", res_cnt.error_codes)

    def test_rejects_missing_or_overlong_next_state_and_chunk_handoff_break(self) -> None:
        bad_ns = copy.deepcopy(self.out1)
        bad_ns["next_state"] = "line1\nline2\nline3\nline4"
        res_ns = validate_v12_pair(self.in1, bad_ns)
        self.assertFalse(res_ns.passed)
        self.assertIn("ERR_STATE_CHAIN_BROKEN", res_ns.error_codes)

        in2 = copy.deepcopy(self.in1)
        in2["baton_id"] = "ep01_baton_01b"
        in2["insert_after_page_id"] = "page_004"
        in2["target_pages"][0]["page_id"] = "page_005"
        for idx, sp in enumerate(in2["target_pages"][0]["panels"], start=1):
            sp["panel_id"] = f"p005_0{idx}"
        in2["previs_assets"] = []
        in2["previous_state"] = self.out1["next_state"]

        out2 = copy.deepcopy(self.out1)
        out2["baton_id"] = "ep01_baton_01b"
        out2["insert_after_page_id"] = "page_004"
        out2["pages"][0]["id"] = "page_005"
        for idx, p in enumerate(out2["pages"][0]["panels"], start=1):
            p["id"] = f"p005_0{idx}"

        seq_ok = validate_v12_chunk_sequence([(self.in1, self.out1), (in2, out2)])
        self.assertTrue(seq_ok.passed, seq_ok.findings)

        in2_broken = copy.deepcopy(in2)
        in2_broken["previous_state"] = None
        seq_bad = validate_v12_chunk_sequence([(self.in1, self.out1), (in2_broken, out2)])
        self.assertFalse(seq_bad.passed)
        self.assertIn("ERR_STATE_CHAIN_BROKEN", seq_bad.error_codes)

    def test_rejects_blocked_rule_injection(self) -> None:
        bad_rule = copy.deepcopy(self.out1)
        bad_rule["applied_rule_ids"] = ["G4-999-CANDIDATE"]
        res = validate_v12_pair(self.in1, bad_rule)
        self.assertFalse(res.passed)
        self.assertIn("ERR_UNAPPROVED_RULE_INJECTION", res.error_codes)

    def test_smoke_runner_v12_mock_and_guarded_live_system_prompt(self) -> None:
        summary = run_gemma4_smoke(
            input_path=MODULE_ROOT / "mocks/v12/baton_chunk01_input.json",
            mock_output_path=MODULE_ROOT / "mocks/v12/baton_chunk01_output.json",
            mode="mock",
            contract_version="auto",
        )
        self.assertTrue(summary["passed"], summary["findings"])

        captured = []

        def fake_transport(_url, _headers, payload, _timeout):
            captured.append(payload)
            return (
                200,
                {
                    "model": "google/gemma-4-31b-it",
                    "provider": "Crusoe",
                    "choices": [
                        {"message": {"content": json.dumps(self.out1, ensure_ascii=False)}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 300},
                },
            )

        client = GuardedOpenRouterClient(
            load_policy(),
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=fake_transport,
        )
        live_sum = run_gemma4_smoke(
            input_path=MODULE_ROOT / "mocks/v12/baton_chunk01_input.json",
            mode="live_api",
            allow_live_api=True,
            client_override=client,
            contract_version="v1.2",
        )
        self.assertTrue(live_sum["passed"], live_sum["findings"])
        sys_prompt = captured[0]["messages"][0]["content"]
        self.assertIn("G4-001", sys_prompt)
        self.assertIn("G4-003", sys_prompt)
        self.assertNotIn("G4-999-CANDIDATE", sys_prompt)


if __name__ == "__main__":
    unittest.main()
