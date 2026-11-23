"""Automated offline test suite for gemma4_module.

Requires NO external API, NO GPU, NO ComfyUI, and NO MangaGitFlow core runtime.
Run via:
    python -m unittest discover -s gemma4_module/tests -v
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gemma4_module.scripts.gemma4_smoke import (
    parse_image_bindings,
    run_gemma4_smoke,
)
from gemma4_module.scripts.openrouter_client import (
    BudgetExceededError,
    GuardedOpenRouterClient,
    LiveApiNotAuthorizedError,
    OpenRouterRequestError,
    ProviderCapabilityError,
    load_policy,
    validate_provider_requirements,
)
from gemma4_module.scripts.qa_runner import (
    _run_layer2_live,
    assert_log_entry_sanitized,
    run_qa_suite,
    sanitize_evidence_summary,
)
from gemma4_module.scripts.validate_gemma4 import (
    MODULE_ROOT,
    load_json,
    validate_chunk_sequence,
    validate_pair,
    validate_qa_log_entry,
)


class TestDeterministicValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.in_c1 = load_json(MODULE_ROOT / "mocks/valid/chunk01_previs_input.json")
        self.out_c1 = load_json(MODULE_ROOT / "mocks/valid/chunk01_previs_output.json")
        self.in_c2 = load_json(MODULE_ROOT / "mocks/valid/chunk02_continuation_input.json")
        self.out_c2 = load_json(MODULE_ROOT / "mocks/valid/chunk02_continuation_output.json")

    def test_valid_chunk01_and_chunk02_and_sequence_pass(self) -> None:
        res1 = validate_pair(self.in_c1, self.out_c1)
        self.assertTrue(res1.passed, res1.findings)

        res2 = validate_pair(self.in_c2, self.out_c2)
        self.assertTrue(res2.passed, res2.findings)

        seq = validate_chunk_sequence([(self.in_c1, self.out_c1), (self.in_c2, self.out_c2)])
        self.assertTrue(seq.passed, seq.findings)

    def test_broken_chunk_sequence_handoff_detected(self) -> None:
        tampered_in_c2 = copy.deepcopy(self.in_c2)
        tampered_in_c2["previous_state"]["scene_time_marker"] = "改ざんされた時刻"
        seq = validate_chunk_sequence([(self.in_c1, self.out_c1), (tampered_in_c2, self.out_c2)])
        self.assertFalse(seq.passed)
        self.assertIn("ERR_STATE_CHAIN_BROKEN", seq.error_codes)

    def test_input_unapproved_rule_rejected(self) -> None:
        bad_in = copy.deepcopy(self.in_c1)
        bad_in["skill_context"]["approved_rules"][0]["approval_status"] = "Candidate"
        res = validate_pair(bad_in, self.out_c1)
        self.assertFalse(res.passed)
        self.assertIn("ERR_INPUT_CONTAINS_UNAPPROVED_RULE", res.error_codes)

    def test_empty_and_finish_reason_length_detected(self) -> None:
        res_empty = validate_pair(self.in_c1, "   \n  ")
        self.assertFalse(res_empty.passed)
        self.assertEqual(res_empty.primary_error_code, "ERR_OUTPUT_EMPTY")

        res_len = validate_pair(self.in_c1, json.dumps(self.out_c1), finish_reason="length")
        self.assertFalse(res_len.passed)
        self.assertEqual(res_len.primary_error_code, "ERR_OUTPUT_TRUNCATED")

    def test_visible_character_missing_i2i_prompt_detected(self) -> None:
        bad_out = copy.deepcopy(self.out_c1)
        bad_out["panels"][1]["i2i_prompts"].pop()
        res = validate_pair(self.in_c1, bad_out)
        self.assertFalse(res.passed)
        self.assertIn("ERR_I2I_CHARACTER_MISMATCH", res.error_codes)

    def test_skill_version_mismatch_detected(self) -> None:
        bad_out = copy.deepcopy(self.out_c1)
        bad_out["skill_version"] = "2.0.0"
        res = validate_pair(self.in_c1, bad_out)
        self.assertFalse(res.passed)
        self.assertIn("ERR_SKILL_VERSION_MISMATCH", res.error_codes)

    def test_previs_unauthorized_added_character_detected(self) -> None:
        bad_in = copy.deepcopy(self.in_c1)
        bad_in["characters"].append(
            {
                "character_id": "extra_colleague",
                "display_name": "別社員",
                "appearance_fixed_tags": "office worker",
                "outfit_default": "suit",
                "personality": "quiet",
            }
        )
        bad_out = copy.deepcopy(self.out_c1)
        bad_out["panels"][0]["character_states"].append(
            {
                "character_id": "extra_colleague",
                "visible_in_panel": True,
                "action": "割り込む",
                "posture": "直立",
                "expression": "無表情",
                "gaze_target": "ore",
                "internal_psychology": "観察",
                "outfit_state": "suit",
                "spatial_slot": "midground_center",
            }
        )
        bad_out["panels"][0]["i2i_prompts"].append(
            {
                "character_id": "extra_colleague",
                "prompt_text": "monochrome manga lineart, solo office worker standing on pure white background",
                "negative_prompt": "speech bubble, text, panel border, background scenery, multiple characters",
                "pose_anchor": "直立",
                "expression_anchor": "無表情",
                "reference_previs_id": None,
                "isolation_constraints": {
                    "no_dialogue": True,
                    "no_balloons": True,
                    "no_background": True,
                    "no_panel_border": True,
                    "single_character_foreground": True,
                },
            }
        )
        res = validate_pair(bad_in, bad_out)
        self.assertFalse(res.passed)
        self.assertIn("ERR_PREVIS_CHARACTER_MISMATCH", res.error_codes)


class TestQaRunnerAndModelInvariance(unittest.TestCase):
    def test_mock_qa_suite_matches_all_expectations_for_glm_and_deepseek(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            glm_log = tmp / "glm.jsonl"
            glm_rep = tmp / "glm.md"
            ds_log = tmp / "deepseek.jsonl"
            ds_rep = tmp / "deepseek.md"

            res_glm = run_qa_suite(
                mode="mock",
                qa_model_profile="glm",
                log_output_path=glm_log,
                report_output_path=glm_rep,
                fixed_timestamp="2026-11-23T00:00:00Z",
            )
            res_ds = run_qa_suite(
                mode="mock",
                qa_model_profile="deepseek",
                log_output_path=ds_log,
                report_output_path=ds_rep,
                fixed_timestamp="2026-11-23T00:00:00Z",
            )

            self.assertTrue(res_glm["all_expectations_matched"])
            self.assertTrue(res_ds["all_expectations_matched"])
            self.assertEqual(res_glm["total_scenarios"], 13)
            self.assertEqual(res_ds["total_scenarios"], 13)

            # Swapping GLM <-> DeepSeek must NOT change Layer 1 verdicts, Layer 2 statuses, or error codes
            glm_verdicts = [
                (o["test_id"], o["actual_pass_fail"], o["actual_layer2_status"], o["actual_error_codes"])
                for o in res_glm["outcomes"]
            ]
            ds_verdicts = [
                (o["test_id"], o["actual_pass_fail"], o["actual_layer2_status"], o["actual_error_codes"])
                for o in res_ds["outcomes"]
            ]
            self.assertEqual(glm_verdicts, ds_verdicts)

            # P1: warn_chunk02_semantic_drift has Layer 1 PASS and Layer 2 WARN (never promoted to FAIL)
            warn_outcome = next(o for o in res_glm["outcomes"] if o["test_id"] == "warn_chunk02_semantic_drift")
            self.assertEqual(warn_outcome["actual_pass_fail"], "PASS")
            self.assertEqual(warn_outcome["actual_layer2_status"], "WARN")

            # Validate every written JSONL line against schema & Layer 2 non-fact flag
            lines = [json.loads(line) for line in glm_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 13)
            for entry in lines:
                self.assertEqual(validate_qa_log_entry(entry), [])
                self.assertTrue(entry["layer_summary"]["layer2_advisory_only"])
                self.assertIn("in=$", entry["estimated_cost"]["pricing_source"])
                for ev in entry["evidence"]:
                    if ev["layer"] == "layer2_semantic_llm":
                        self.assertFalse(ev["is_deterministic_fact"])

            rep_text = glm_rep.read_text(encoding="utf-8")
            self.assertIn("OpenCode QA 検収レポート", rep_text)
            self.assertIn("トークン消費・費用サマリー", rep_text)

    def test_exact_error_code_set_rejects_missing_or_extra_expectation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            scenarios_doc = load_json(MODULE_ROOT / "mocks/scenarios.json")
            # Drop one expected error code from invalid_03 so actual != expected
            tampered = copy.deepcopy(scenarios_doc)
            for sc in tampered["scenarios"]:
                if sc["test_id"] == "invalid_03_previs_constraint_violation":
                    sc["expected_error_codes"] = sc["expected_error_codes"][:2]
            sc_path = tmp / "scenarios.json"
            sc_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
            res = run_qa_suite(scenarios_path=sc_path, mode="mock", qa_model_profile="glm")
            self.assertFalse(res["all_expectations_matched"])
            inv3 = next(o for o in res["outcomes"] if o["test_id"] == "invalid_03_previs_constraint_violation")
            self.assertFalse(inv3["expectation_matched"])

    def test_log_sanitizer_blocks_secret_and_raw_script_and_partial_dialogue_leak(self) -> None:
        sample_log = MODULE_ROOT / "logs/sample_qa_run.jsonl"
        first_entry = json.loads(sample_log.read_text(encoding="utf-8").splitlines()[0])

        leaked_secret = copy.deepcopy(first_entry)
        leaked_secret["evidence"][0]["summary"] = "Debug token sk-or-v1-secret1234567890 leaked"
        with self.assertRaises(ValueError):
            assert_log_entry_sanitized(leaked_secret)

        leaked_script = copy.deepcopy(first_entry)
        leaked_script["evidence"][0]["summary"] = "生台本: あはは、ごめーん！ 今の、私！"
        with self.assertRaises(ValueError):
            assert_log_entry_sanitized(leaked_script, forbidden_snippets=["あはは、ごめーん！ 今の、私！"])

        # Partial dialogue quote redaction & validation
        dialogue_lines = ["まあまあ、今の私ってことにしておこうか。"]
        raw_summary = "出力の台詞は『今の私ってことにしておこうか』と和解調になっている。"
        redacted = sanitize_evidence_summary(raw_summary, dialogue_texts=dialogue_lines)
        self.assertNotIn("今の私ってことにしておこうか", redacted)
        self.assertIn("[REDACTED_DIALOGUE]", redacted)

        leaked_partial = copy.deepcopy(first_entry)
        leaked_partial["evidence"][0]["summary"] = raw_summary
        with self.assertRaises(ValueError):
            assert_log_entry_sanitized(leaked_partial, dialogue_texts=dialogue_lines)


class TestGemma4SmokeRunner(unittest.TestCase):
    def test_mock_smoke_and_guarded_live_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out_file = tmp / "smoke_out.json"
            sum_file = tmp / "smoke_summary.json"
            res_mock = run_gemma4_smoke(mode="mock", save_output_path=out_file, save_summary_path=sum_file)
            self.assertTrue(res_mock["passed"])
            self.assertEqual(res_mock["provider"], "mock")
            self.assertTrue(out_file.exists())
            self.assertTrue(sum_file.exists())

        # Live smoke using mocked transport verifying Crusoe BF16 + ZDR routing + image attachment
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "previs.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\n")
            valid_out_text = (MODULE_ROOT / "mocks/valid/chunk01_previs_output.json").read_text(encoding="utf-8")

            def ok_gen_transport(_url, _headers, payload, _timeout):
                self.assertEqual(payload["model"], "google/gemma-4-31b-it")
                self.assertEqual(payload["provider"]["order"], ["Crusoe"])
                self.assertEqual(payload["provider"]["quantizations"], ["bf16"])
                self.assertFalse(payload["provider"]["allow_fallbacks"])
                self.assertTrue(payload["provider"]["zdr"])
                self.assertIsInstance(payload["messages"][1]["content"], list)
                return (
                    200,
                    {
                        "model": payload["model"],
                        "provider": "Crusoe",
                        "choices": [{"message": {"content": valid_out_text}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1200, "completion_tokens": 900, "total_tokens": 2100},
                    },
                )

            policy = load_policy()
            client = GuardedOpenRouterClient(
                policy,
                allow_live_api_flag=True,
                env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
                transport=ok_gen_transport,
            )
            bindings = parse_image_bindings([f"ref_p001_01_all={img_path}"])
            res_live = run_gemma4_smoke(mode="live_api", allow_live_api=True, image_bindings=bindings, client_override=client)
            self.assertTrue(res_live["passed"])
            self.assertEqual(res_live["provider"], "Crusoe")
            self.assertEqual(res_live["attached_previs_images"], 1)
            self.assertEqual(res_live["token_usage"]["total_tokens"], 2100)


class TestOpenRouterSecurityAndBudgetGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = load_policy()
        self.qa_spec = self.policy["models"]["qa_profiles"]["glm"]
        self.messages = [{"role": "user", "content": "test"}]

    def test_live_api_denied_without_dual_gate(self) -> None:
        client_no_flag = GuardedOpenRouterClient(
            self.policy,
            allow_live_api_flag=False,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
        )
        with self.assertRaises(LiveApiNotAuthorizedError) as ctx1:
            client_no_flag.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(ctx1.exception.error_code, "ERR_LIVE_API_DENIED")

        client_no_env = GuardedOpenRouterClient(
            self.policy,
            allow_live_api_flag=True,
            env={"OPENROUTER_API_KEY": "sk-test-dummy"},
        )
        with self.assertRaises(LiveApiNotAuthorizedError) as ctx2:
            client_no_env.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(ctx2.exception.error_code, "ERR_LIVE_API_DENIED")

    def test_missing_api_key_fails_explicitly_without_mock_fallback(self) -> None:
        client = GuardedOpenRouterClient(
            self.policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1"},
        )
        with self.assertRaises(OpenRouterRequestError) as ctx:
            client.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(ctx.exception.error_code, "ERR_API_KEY_MISSING")

    def test_provider_zdr_and_quantization_and_no_fallback_enforced(self) -> None:
        # Provider without ZDR must be blocked when policy requires zdr=true
        with self.assertRaises(ProviderCapabilityError):
            validate_provider_requirements(self.policy, provider="Google AI Studio", required_quantization="bf16")

        # Unsupported quantization must be blocked
        with self.assertRaises(ProviderCapabilityError):
            validate_provider_requirements(self.policy, provider="DeepInfra", required_quantization="int4")

        # Unknown provider must be blocked
        with self.assertRaises(ProviderCapabilityError):
            validate_provider_requirements(self.policy, provider="UnknownProvider", required_quantization="fp8")

        # Valid provider produces strict no-fallback routing object
        routing = validate_provider_requirements(self.policy, provider="DeepInfra", required_quantization="fp8")
        self.assertEqual(routing["order"], ["DeepInfra"])
        self.assertFalse(routing["allow_fallbacks"])
        self.assertEqual(routing["data_collection"], "deny")
        self.assertTrue(routing["zdr"])
        self.assertEqual(routing["quantizations"], ["fp8"])

    def test_call_limit_cost_limit_and_bounded_retry(self) -> None:
        # Bounded retry: 503 retries at most max_retries (1) then stops (2 total calls)
        attempts = []

        def failing_503(_url, _headers, _payload, _timeout):
            attempts.append(1)
            return 503, {"error": {"message": "overloaded"}}

        policy_small = copy.deepcopy(self.policy)
        policy_small["limits"]["max_calls_per_run"] = 5
        policy_small["limits"]["max_retries"] = 1
        client_retry = GuardedOpenRouterClient(
            policy_small,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=failing_503,
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(OpenRouterRequestError):
            client_retry.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(len(attempts), 2)

        # Non-retryable 400 fails immediately without retry
        attempts_400 = []

        def failing_400(_url, _headers, _payload, _timeout):
            attempts_400.append(1)
            return 400, {"error": {"message": "bad request"}}

        client_400 = GuardedOpenRouterClient(
            policy_small,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=failing_400,
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(OpenRouterRequestError):
            client_400.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(len(attempts_400), 1)

        # Call limit enforcement
        def ok_transport(_url, _headers, payload, _timeout):
            self.assertFalse(payload["provider"]["allow_fallbacks"])
            return (
                200,
                {
                    "model": payload["model"],
                    "provider": "DeepInfra",
                    "choices": [{"message": {"content": '{"status":"PASS","findings":[]}'}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                },
            )

        policy_limit1 = copy.deepcopy(self.policy)
        policy_limit1["limits"]["max_calls_per_run"] = 1
        client_limit = GuardedOpenRouterClient(
            policy_limit1,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=ok_transport,
        )
        resp = client_limit.chat_completion(model_spec=self.qa_spec, messages=self.messages)
        self.assertEqual(resp.provider, "DeepInfra")
        with self.assertRaises(BudgetExceededError):
            client_limit.chat_completion(model_spec=self.qa_spec, messages=self.messages)

        # Cost ceiling enforcement
        policy_tiny_budget = copy.deepcopy(self.policy)
        policy_tiny_budget["limits"]["max_estimated_cost_usd"] = 0.0001
        client_cost = GuardedOpenRouterClient(
            policy_tiny_budget,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=ok_transport,
        )
        with self.assertRaises(BudgetExceededError):
            client_cost.chat_completion(model_spec=self.qa_spec, messages=self.messages)

    def test_null_content_from_reasoning_exhaustion_handled_gracefully(self) -> None:
        def null_content_transport(_url, _headers, payload, _timeout):
            self.assertEqual(payload.get("reasoning"), {"effort": "none", "enabled": False})
            return (
                200,
                {
                    "model": payload["model"],
                    "provider": "DeepInfra",
                    "choices": [{"message": {"content": None, "reasoning": "thinking..."}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 1536, "total_tokens": 1736},
                },
            )

        client = GuardedOpenRouterClient(
            self.policy,
            allow_live_api_flag=True,
            env={"GEMMA4_ALLOW_LIVE_API": "1", "OPENROUTER_API_KEY": "sk-test-dummy"},
            transport=null_content_transport,
        )
        status, ev, usage, _cost = _run_layer2_live(
            client=client,
            qa_model_spec=self.policy["models"]["qa_profiles"]["deepseek"],
            input_data={"dummy": 1},
            output_data={"dummy": 2},
        )
        self.assertEqual(status, "WARN")
        self.assertEqual(ev[0]["code"], "SEMANTIC_QA_OUTPUT_INVALID")
        self.assertFalse(ev[0]["is_deterministic_fact"])
        self.assertEqual(usage.total_tokens, 1736)


if __name__ == "__main__":
    unittest.main()
