"""Two-layer QA runner for Gemma 4 Manga Director contracts (OpenCode QA Agent backend).

Layer 1 (Deterministic — sole authority for pass_fail):
  JSON Schema, ID integrity, previs constraints, multi-chunk next_state continuity,
  raw output corruption/truncation, approved-only skill rules, and I2I prompt isolation.

Layer 2 (Semantic LLM — strictly advisory, model-agnostic across GLM / DeepSeek):
  Evaluates character psychology/action consistency, composition constraint adherence,
  and direction intent alignment. Records evidence in `layer_summary.layer2_status`
  with `is_deterministic_fact: false` / `layer2_advisory_only: true`. Never promotes or
  overrides deterministic `pass_fail`.

Read-only with respect to Skill, Schema, Master JSON, and test expectations.
Writes only sanitized QA JSONL logs and Markdown reports.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT.parent))

from gemma4_module.scripts.openrouter_client import (
    DEFAULT_POLICY_PATH,
    GuardedOpenRouterClient,
    TokenUsage,
    estimate_cost_usd,
    load_policy,
)
from gemma4_module.scripts.validate_gemma4 import (
    ValidationResult,
    load_json,
    validate_chunk_sequence,
    validate_pair,
    validate_qa_log_entry,
)

SCENARIOS_PATH = MODULE_ROOT / "mocks" / "scenarios.json"
MOCK_SEMANTIC_PATH = MODULE_ROOT / "mocks" / "semantic_qa" / "mock_semantic_judgments.json"
SEMANTIC_RUBRIC_PATH = MODULE_ROOT / "opencode_qa" / "semantic_rubric.md"

SECRET_LEAK_PATTERN = re.compile(r"(sk-or-v1-[A-Za-z0-9_-]{10,}|Bearer\s+[A-Za-z0-9._-]{12,})")
QUOTED_SPAN_PATTERN = re.compile(r"([「『\"])([^」』\"\n]{6,})([」』\"])")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_sensitive_data(input_data: Dict[str, Any], output_source: Any) -> Tuple[List[str], List[str]]:
    """Return (full_sensitive_snippets, dialogue_texts) for log redaction & leak checks."""
    snippets: List[str] = []
    dialogue_texts: List[str] = []

    if isinstance(input_data, dict):
        skel = input_data.get("scene_skeleton") or {}
        for key in ("beat_summary", "direction_intent"):
            val = skel.get(key)
            if isinstance(val, str) and len(val.strip()) >= 12:
                snippets.append(val.strip())
        # v1.2 BATON_HANDOFF bridge text fields
        for bridge_key in ("prev_bridge", "next_bridge"):
            bval = input_data.get(bridge_key)
            if isinstance(bval, str) and len(bval.strip()) >= 12:
                snippets.append(bval.strip())
            elif isinstance(bval, dict):
                for subv in bval.values():
                    if isinstance(subv, str) and len(subv.strip()) >= 12:
                        snippets.append(subv.strip())

    if isinstance(output_source, dict):
        for panel in output_source.get("panels", []):
            for dlg in panel.get("dialogues", []):
                txt = dlg.get("text")
                if isinstance(txt, str) and txt.strip():
                    cleaned = txt.strip()
                    dialogue_texts.append(cleaned)
                    if len(cleaned) >= 12:
                        snippets.append(cleaned)
        # v1.2 pages[].panels[].dialogue[] & next_state
        for page in output_source.get("pages", []):
            for panel in page.get("panels", []):
                for dlg in panel.get("dialogue", []):
                    txt = dlg.get("text")
                    if isinstance(txt, str) and txt.strip():
                        cleaned = txt.strip()
                        dialogue_texts.append(cleaned)
                        if len(cleaned) >= 12:
                            snippets.append(cleaned)
        ns = output_source.get("next_state")
        if isinstance(ns, str) and len(ns.strip()) >= 12:
            snippets.append(ns.strip())

    return snippets, dialogue_texts


def _dialogue_core_substrings(dialogue_texts: Sequence[str]) -> List[str]:
    """Generate normalized core substrings (>= 8 chars) from dialogue texts to catch partial quotes."""
    cores: List[str] = []
    for text in dialogue_texts:
        stripped = re.sub(r"[。、！？!?…\s「」『』\"]+", "", text)
        if len(stripped) >= 8:
            cores.append(stripped)
            # Also catch >= 8-char core fragments (e.g. second clause after comma/exclamation)
            for part in re.split(r"[、。！？!?\s]+", text):
                part_clean = part.strip("「」『』\"。、！？!? ")
                if len(part_clean) >= 8:
                    cores.append(part_clean)
    # Deduplicate preserving longest-first order
    return sorted(set(cores), key=len, reverse=True)


def sanitize_evidence_summary(
    summary: str,
    *,
    sensitive_snippets: Sequence[str] = (),
    dialogue_texts: Sequence[str] = (),
) -> str:
    """Redact leaked script bodies or quoted dialogue lines from Layer 2 summaries."""
    out = summary
    for snippet in sorted(set(sensitive_snippets), key=len, reverse=True):
        if len(snippet) >= 12 and snippet in out:
            out = out.replace(snippet, "[REDACTED_TEXT]")

    cores = _dialogue_core_substrings(dialogue_texts)

    def _replace_quote(match: re.Match[str]) -> str:
        inner = match.group(2)
        inner_norm = re.sub(r"[。、！？!?…\s]+", "", inner)
        for core in cores:
            if inner_norm in core or core in inner_norm:
                return f"{match.group(1)}[REDACTED_DIALOGUE]{match.group(3)}"
        return match.group(0)

    out = QUOTED_SPAN_PATTERN.sub(_replace_quote, out)
    for core in cores:
        if core in out:
            out = out.replace(core, "[REDACTED_DIALOGUE]")
    return out[:300]


def assert_log_entry_sanitized(
    entry: Dict[str, Any],
    forbidden_snippets: Sequence[str] = (),
    dialogue_texts: Sequence[str] = (),
) -> None:
    """Ensure QA logs contain no API keys or raw sensitive script/dialogue texts."""
    serialized = json.dumps(entry, ensure_ascii=False)
    if SECRET_LEAK_PATTERN.search(serialized):
        raise ValueError("QA log privacy violation: potential secret token detected in log entry.")
    for snippet in forbidden_snippets:
        cleaned = snippet.strip()
        if len(cleaned) >= 12 and cleaned in serialized:
            raise ValueError("QA log privacy violation: raw script/dialogue text leaked into QA log entry.")
    for core in _dialogue_core_substrings(dialogue_texts):
        if core in serialized:
            raise ValueError("QA log privacy violation: quoted dialogue substring leaked into QA log entry.")

    schema_findings = validate_qa_log_entry(entry)
    if schema_findings:
        msgs = "; ".join(f"{f.json_path}: {f.summary}" for f in schema_findings)
        raise ValueError(f"QA log entry failed schema validation: {msgs}")


def _run_layer2_mock(
    test_id: str,
    mock_judgments: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]], TokenUsage, float]:
    """Run deterministic mock Layer 2 semantic evaluation (identical contract for GLM/DeepSeek)."""
    by_test = mock_judgments.get("scenarios", {})
    record = by_test.get(test_id)
    if record is None:
        return (
            "PASS",
            [
                {
                    "layer": "layer2_semantic_llm",
                    "code": "SEMANTIC_OK",
                    "severity": "info",
                    "json_path": "$",
                    "summary": "Mock semantic rubric check found no narrative or staging contradictions.",
                    "is_deterministic_fact": False,
                    "confidence": 0.9,
                    "criterion": "overall",
                }
            ],
            TokenUsage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            0.0,
        )

    status = record["status"]
    ev_list: List[Dict[str, Any]] = []
    for item in record.get("evidence", []):
        ev_list.append(
            {
                "layer": "layer2_semantic_llm",
                "code": item["code"],
                "severity": item.get("severity", "warning" if status == "WARN" else "error" if status == "FAIL" else "info"),
                "json_path": item["json_path"],
                "summary": item["summary"][:300],
                "is_deterministic_fact": False,
                "confidence": float(item.get("confidence", 0.75)),
                "criterion": item.get("criterion", "overall"),
            }
        )
    usage_raw = record.get("mock_token_usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    usage = TokenUsage(
        prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
        completion_tokens=int(usage_raw.get("completion_tokens", 0)),
        total_tokens=int(usage_raw.get("total_tokens", 0)),
    )
    return status, ev_list, usage, 0.0


def _run_layer2_live(
    *,
    client: GuardedOpenRouterClient,
    qa_model_spec: Dict[str, Any],
    input_data: Dict[str, Any],
    output_data: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]], TokenUsage, float]:
    """Execute Layer 2 semantic QA against OpenRouter GLM/DeepSeek using the model-agnostic rubric."""
    rubric_text = SEMANTIC_RUBRIC_PATH.read_text(encoding="utf-8")
    messages = [
        {"role": "system", "content": rubric_text},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "task": "Evaluate semantic consistency between input_contract and gemma4_output.",
                    "input_contract": input_data,
                    "gemma4_output": output_data,
                },
                ensure_ascii=False,
            ),
        },
    ]
    resp = client.chat_completion(model_spec=qa_model_spec, messages=messages, response_format_json=True)
    raw_text = (resp.content or "").strip()
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
        raw_text = re.sub(r"\s*```$", "", raw_text).strip()

    if not raw_text:
        return (
            "WARN",
            [
                {
                    "layer": "layer2_semantic_llm",
                    "code": "SEMANTIC_QA_OUTPUT_INVALID",
                    "severity": "warning",
                    "json_path": "$",
                    "summary": (
                        f"Layer 2 QA model returned empty content (finish_reason={resp.finish_reason}). "
                        "Treating as advisory warning; check max_tokens or reasoning budget."
                    )[:300],
                    "is_deterministic_fact": False,
                    "confidence": 0.0,
                    "criterion": "overall",
                }
            ],
            resp.token_usage,
            resp.estimated_cost_usd,
        )

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return (
            "WARN",
            [
                {
                    "layer": "layer2_semantic_llm",
                    "code": "SEMANTIC_QA_OUTPUT_INVALID",
                    "severity": "warning",
                    "json_path": "$",
                    "summary": (
                        f"Layer 2 QA model returned non-JSON output ({exc.msg}; "
                        f"finish_reason={resp.finish_reason})."
                    )[:300],
                    "is_deterministic_fact": False,
                    "confidence": 0.0,
                    "criterion": "overall",
                }
            ],
            resp.token_usage,
            resp.estimated_cost_usd,
        )

    if not isinstance(parsed, dict):
        parsed = {}
    status = parsed.get("status", "WARN")
    if status not in ("PASS", "WARN", "FAIL"):
        status = "WARN"

    evidence_list: List[Dict[str, Any]] = []
    for item in parsed.get("findings", []):
        evidence_list.append(
            {
                "layer": "layer2_semantic_llm",
                "code": str(item.get("code", "SEMANTIC_NOTE"))[:80],
                "severity": item.get("severity", "warning" if status == "WARN" else "error"),
                "json_path": str(item.get("json_path", "$"))[:200],
                "summary": str(item.get("summary", "Semantic assessment recorded."))[:300],
                "is_deterministic_fact": False,
                "confidence": max(0.0, min(1.0, float(item.get("confidence", 0.5)))),
                "criterion": str(item.get("criterion", "overall"))[:80],
            }
        )
    return status, evidence_list, resp.token_usage, resp.estimated_cost_usd


def _build_suggested_fix(error_codes: Sequence[str], layer2_evidence: Sequence[Dict[str, Any]]) -> str:
    suggestions = {
        "ERR_SCHEMA_OUTPUT_INVALID": "output_schema.json の必須フィールド・型定義に合わせてGemma 4 Skillの出力テンプレートを補強する。",
        "ERR_SCENE_ID_MISMATCH": "SkillのID引き継ぎ規約を強化し、入力 scene_skeleton.scene_id の完全転記を明示する。",
        "ERR_PANEL_ID_MISMATCH": "expected_panels の全 panel_id を過不足なく出力するチェック手順をSkillに強化する。",
        "ERR_CHARACTER_ID_UNKNOWN": "登録キャラクター一覧以外のID生成を禁止する制約をSkill内で強調する。",
        "ERR_REQUIRED_CHARACTER_MISSING": "expected_panels[].required_character_ids を visible_in_panel=true として必ず出力するようSkillを強化する。",
        "ERR_I2I_CHARACTER_MISMATCH": "visible_in_panel=true の人物と i2i_prompts を1対1対応させるセルフチェックを追加する。",
        "ERR_PREVIS_CHARACTER_MISMATCH": "プリビズ locked_character_ids の削除・勝手な追加を禁じるVision制約プロンプトを強化する。",
        "ERR_PREVIS_CAMERA_VIOLATION": "camera_constraint.allowed_shot_types / allowed_camera_angles からのみ選択する制約を厳格化する。",
        "ERR_PREVIS_REF_MISSING": "previs_binding.previs_ref_ids と人物別 reference_previs_id の紐付け手順をSkillに明記する。",
        "ERR_PREVIS_SLOT_VIOLATION": "spatial_slots 指定値を character_states.spatial_slot にそのまま転記するよう明示する。",
        "ERR_STATE_UNEXPLAINED_JUMP": "previous_state から衣装・位置・所持品が変わる場合は必ず state_transitions に変化コマと理由を書く規約を強化する。",
        "ERR_STATE_CHAIN_BROKEN": "前チャンク next_state と次チャンク previous_state の受け渡し処理（Antigravity側）または from_chunk_id 出力を確認する。",
        "ERR_OUTPUT_TRUNCATED": "max_tokens 上限・チャンク分割サイズ（1チャンクあたりのコマ数）を見直す。",
        "ERR_JSON_SYNTAX_ERROR": "OpenRouterの response_format=json_object 指定と純粋JSON出力指示を確認する。",
        "ERR_OUTPUT_MARKDOWN_WRAPPED": "Markdownコードフェンス禁止指示をシステムプロンプト先頭・末尾に再強調する。",
        "ERR_UNAPPROVED_RULE_INJECTION": "入力ビルダー側で approval_status=='Approved' && enabled==true のみ抽出しているか確認し、Skillで applied_rule_ids のホワイトリスト制約を徹底する。",
        "ERR_I2I_PROMPT_CONTAMINATION": "人物別I2Iプロンプトから吹き出し・台詞・コマ枠・背景語彙を除去する禁止語リストをSkillに明記する。",
    }
    parts: List[str] = []
    for code in error_codes:
        if code in suggestions:
            parts.append(f"- `{code}`: {suggestions[code]}")
    for ev in layer2_evidence:
        if ev.get("severity") in ("warning", "error"):
            parts.append(
                f"- `[Layer 2 Advisory / 非確定事実]` ({ev.get('criterion')}): {ev.get('summary')} "
                "→ 人間またはGemini Neonが演出意図と照合して判断してください。"
            )
    return "\n".join(parts) if parts else "- 問題なし（修正不要）"


def _format_pricing_source(qa_model_spec: Dict[str, Any], *, mode: str) -> str:
    if mode == "mock":
        return "mock_zero_cost (in=$0/1M, out=$0/1M)"
    pricing = qa_model_spec.get("pricing_usd_per_1m_tokens", {})
    p_rate = pricing.get("prompt", 0.0)
    c_rate = pricing.get("completion", 0.0)
    text = f"openrouter_policy:{qa_model_spec['model_id']} (in=${p_rate}/1M, out=${c_rate}/1M)"
    return text[:120]


def run_qa_suite(
    *,
    scenarios_path: Path = SCENARIOS_PATH,
    policy_path: Path = DEFAULT_POLICY_PATH,
    mode: str = "mock",
    qa_model_profile: str = "glm",
    allow_live_api: bool = False,
    log_output_path: Optional[Path] = None,
    report_output_path: Optional[Path] = None,
    fixed_timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """Run all configured QA scenarios across Layer 1 (authoritative) and Layer 2 (advisory)."""
    policy = load_policy(policy_path)
    scenarios_doc = load_json(scenarios_path)
    mock_judgments = load_json(MOCK_SEMANTIC_PATH)

    qa_profiles = policy["models"]["qa_profiles"]
    if qa_model_profile not in qa_profiles:
        raise ValueError(f"Unknown qa_model_profile '{qa_model_profile}'. Choose from: {sorted(qa_profiles)}")
    qa_model_spec = qa_profiles[qa_model_profile]
    gen_model_spec = policy["models"]["generator"]

    live_client: Optional[GuardedOpenRouterClient] = None
    if mode == "live_api":
        live_client = GuardedOpenRouterClient(policy, allow_live_api_flag=allow_live_api)
    elif mode != "mock":
        raise ValueError(f"Unsupported mode '{mode}'. Use 'mock' or 'live_api'.")

    log_entries: List[Dict[str, Any]] = []
    scenario_outcomes: List[Dict[str, Any]] = []
    all_expectations_matched = True

    for sc in scenarios_doc["scenarios"]:
        test_id = sc["test_id"]
        sc_type = sc.get("type", "single_pair")
        expected_pass_fail = sc["expected_pass_fail"]
        expected_error_codes = sc.get("expected_error_codes", [])
        expected_layer2_statuses = sc.get("expected_layer2_statuses")
        ts = fixed_timestamp or utc_now_iso()

        sensitive_snippets: List[str] = []
        dialogue_texts: List[str] = []
        input_data_for_l2: Optional[Dict[str, Any]] = None
        output_data_for_l2: Optional[Dict[str, Any]] = None

        if sc_type == "chunk_sequence":
            chunk_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
            for item in sc["chunks"]:
                inp = load_json(MODULE_ROOT / item["input_path"])
                out = load_json(MODULE_ROOT / item["output_path"])
                chunk_pairs.append((inp, out))
                snips, dlgs = _extract_sensitive_data(inp, out)
                sensitive_snippets.extend(snips)
                dialogue_texts.extend(dlgs)
            l1_result: ValidationResult = validate_chunk_sequence(chunk_pairs)
            skill_version = chunk_pairs[0][0]["skill_context"]["skill_version"]
            schema_version = chunk_pairs[0][0]["schema_version"]
            input_ref_id = f"sequence:{sc['chunks'][0]['input_path']}..{sc['chunks'][-1]['input_path']}"
            output_ref_id = f"sequence:{sc['chunks'][0]['output_path']}..{sc['chunks'][-1]['output_path']}"
            input_data_for_l2 = chunk_pairs[-1][0]
            output_data_for_l2 = chunk_pairs[-1][1]
        else:
            inp_path = MODULE_ROOT / sc["input_path"]
            out_path = MODULE_ROOT / sc["output_path"]
            inp_data = load_json(inp_path)
            if sc.get("raw_output", False) or out_path.suffix != ".json":
                out_source: Any = out_path.read_text(encoding="utf-8")
            else:
                out_source = load_json(out_path)
            snips, dlgs = _extract_sensitive_data(inp_data, out_source)
            sensitive_snippets.extend(snips)
            dialogue_texts.extend(dlgs)
            l1_result = validate_pair(inp_data, out_source, finish_reason=sc.get("finish_reason"))
            skill_version = inp_data.get("skill_context", {}).get("skill_version", "1.0.0")
            schema_version = inp_data.get("schema_version", "1.0.0")
            input_ref_id = sc["input_path"]
            output_ref_id = sc["output_path"]
            if isinstance(out_source, dict):
                input_data_for_l2 = inp_data
                output_data_for_l2 = out_source

        # Layer 1 evidence (deterministic facts)
        evidence: List[Dict[str, Any]] = [
            {
                "layer": f.layer,
                "code": f.code,
                "severity": f.severity,
                "json_path": f.json_path,
                "summary": sanitize_evidence_summary(
                    f.summary, sensitive_snippets=sensitive_snippets, dialogue_texts=dialogue_texts
                ),
                "is_deterministic_fact": True,
            }
            for f in l1_result.findings
        ]

        layer1_status = "PASS" if l1_result.passed else "FAIL"
        layer2_status = "SKIPPED"
        layer2_evidence: List[Dict[str, Any]] = []
        usage = TokenUsage(0, 0, 0)
        cost_usd = 0.0

        should_run_l2 = (layer1_status == "PASS") and (input_data_for_l2 is not None) and (output_data_for_l2 is not None)
        if should_run_l2:
            if mode == "mock":
                layer2_status, raw_l2_evidence, usage, cost_usd = _run_layer2_mock(test_id, mock_judgments)
            else:
                assert live_client is not None
                layer2_status, raw_l2_evidence, usage, cost_usd = _run_layer2_live(
                    client=live_client,
                    qa_model_spec=qa_model_spec,
                    input_data=input_data_for_l2,
                    output_data=output_data_for_l2,
                )
            for item in raw_l2_evidence:
                sanitized_item = dict(item)
                sanitized_item["summary"] = sanitize_evidence_summary(
                    item["summary"],
                    sensitive_snippets=sensitive_snippets,
                    dialogue_texts=dialogue_texts,
                )
                layer2_evidence.append(sanitized_item)
            evidence.extend(layer2_evidence)

        # P1 fix: Layer 1 is the sole authority for pass_fail; Layer 2 is strictly advisory.
        if layer1_status == "FAIL":
            final_verdict = "FAIL"
            primary_error_code = l1_result.primary_error_code
            error_codes = list(l1_result.error_codes)
        else:
            final_verdict = "PASS"
            primary_error_code = None
            error_codes = []

        pricing_source = _format_pricing_source(qa_model_spec, mode=mode)
        if mode == "mock":
            model_name = gen_model_spec["model_id"]
            provider_name = "mock"
            qa_model_name = f"mock:{qa_model_spec['model_id']}"
        else:
            model_name = gen_model_spec["model_id"]
            provider_name = qa_model_spec["provider"]
            qa_model_name = qa_model_spec["model_id"]
            if cost_usd == 0.0 and usage.total_tokens > 0:
                cost_usd = estimate_cost_usd(usage, qa_model_spec["pricing_usd_per_1m_tokens"])

        entry: Dict[str, Any] = {
            "test_id": test_id,
            "timestamp": ts,
            "model": model_name,
            "provider": provider_name,
            "qa_model": qa_model_name,
            "execution_mode": mode,
            "skill_version": skill_version,
            "schema_version": schema_version,
            "pass_fail": final_verdict,
            "error_code": primary_error_code,
            "error_codes": error_codes,
            "evidence": evidence,
            "token_usage": usage.to_dict(),
            "estimated_cost": {
                "currency": "USD",
                "amount": cost_usd,
                "pricing_source": pricing_source,
            },
            "layer_summary": {
                "layer1_status": layer1_status,
                "layer2_status": layer2_status,
                "layer2_advisory_only": True,
            },
            "artifact_refs": {
                "input_ref_id": input_ref_id,
                "input_sha256": l1_result.input_sha256,
                "output_ref_id": output_ref_id,
                "output_sha256": l1_result.output_sha256,
            },
        }

        assert_log_entry_sanitized(
            entry,
            forbidden_snippets=sensitive_snippets,
            dialogue_texts=dialogue_texts,
        )
        log_entries.append(entry)

        # P2 fix: strict exact set equality for deterministic error codes + optional Layer 2 status range check
        verdict_ok = final_verdict == expected_pass_fail
        codes_ok = set(error_codes) == set(expected_error_codes)
        l2_ok = True if not expected_layer2_statuses else (layer2_status in expected_layer2_statuses)
        matched = verdict_ok and codes_ok and l2_ok
        if not matched:
            all_expectations_matched = False

        scenario_outcomes.append(
            {
                "test_id": test_id,
                "description": sc.get("description", ""),
                "expected_pass_fail": expected_pass_fail,
                "actual_pass_fail": final_verdict,
                "expected_error_codes": expected_error_codes,
                "actual_error_codes": error_codes,
                "expected_layer2_statuses": expected_layer2_statuses,
                "actual_layer2_status": layer2_status,
                "expectation_matched": matched,
                "suggested_fix": _build_suggested_fix(error_codes, layer2_evidence),
                "entry": entry,
            }
        )

    if log_output_path is not None:
        log_output_path.parent.mkdir(parents=True, exist_ok=True)
        with log_output_path.open("w", encoding="utf-8", newline="\n") as fp:
            for item in log_entries:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")

    if report_output_path is not None:
        report_output_path.parent.mkdir(parents=True, exist_ok=True)
        report_output_path.write_text(
            render_failure_report(
                scenario_outcomes,
                mode=mode,
                qa_model_profile=qa_model_profile,
                qa_model_id=qa_model_spec["model_id"],
                pricing_source=pricing_source,
            ),
            encoding="utf-8",
            newline="\n",
        )

    return {
        "mode": mode,
        "qa_model_profile": qa_model_profile,
        "qa_model_id": qa_model_spec["model_id"],
        "total_scenarios": len(scenario_outcomes),
        "all_expectations_matched": all_expectations_matched,
        "outcomes": scenario_outcomes,
        "log_entries": log_entries,
    }


def render_failure_report(
    outcomes: Sequence[Dict[str, Any]],
    *,
    mode: str,
    qa_model_profile: str,
    qa_model_id: str,
    pricing_source: str = "",
) -> str:
    total_prompt = sum(o["entry"]["token_usage"]["prompt_tokens"] for o in outcomes)
    total_completion = sum(o["entry"]["token_usage"]["completion_tokens"] for o in outcomes)
    total_tokens = sum(o["entry"]["token_usage"]["total_tokens"] for o in outcomes)
    total_cost = round(sum(o["entry"]["estimated_cost"]["amount"] for o in outcomes), 6)
    l2_executed = [o for o in outcomes if o["entry"]["layer_summary"]["layer2_status"] != "SKIPPED"]
    l2_count = len(l2_executed)
    avg_tokens = round(total_tokens / l2_count, 1) if l2_count else 0.0
    avg_cost = round(total_cost / l2_count, 6) if l2_count else 0.0
    max_tok_outcome = max(l2_executed, key=lambda o: o["entry"]["token_usage"]["total_tokens"], default=None)

    lines: List[str] = [
        "# OpenCode QA 検収レポート（第1層確定判定・第2層参考所見・修正提案）",
        "",
        f"- 実行モード: `{mode}`",
        f"- QAモデルプロファイル: `{qa_model_profile}` (`{qa_model_id}`)",
        f"- 単価ソース: `{pricing_source or 'n/a'}`",
        f"- 対象シナリオ数: `{len(outcomes)}`",
        f"- 全期待値一致: `{all(o['expectation_matched'] for o in outcomes)}`",
        "",
        "> **注意（役割境界）**: 本レポートは OpenCode QA エージェントによる検収結果と修正提案のみを含みます。",
        "> Skill・JSON Schema・MangaGitFlow正本JSON・テスト期待値の自動変更は禁止されており、実行していません。",
        "> 第1層（`pass_fail`）のみが確定的合否であり、第2層（LLM意味的検証）はすべて非確定の参考情報（`is_deterministic_fact: false`）です。",
        "",
        "## シナリオ別サマリー",
        "",
        "| test_id | 種別・概要 | 第1層期待/実 | 第2層期待/実 | 主エラーコード | 一致 |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        code = o["entry"]["error_code"] or "-"
        matched = "OK" if o["expectation_matched"] else "NG"
        l2_exp = "/".join(o["expected_layer2_statuses"]) if o["expected_layer2_statuses"] else "-"
        l2_act = o["actual_layer2_status"]
        lines.append(
            f"| `{o['test_id']}` | {o['description']} | `{o['expected_pass_fail']}` / `{o['actual_pass_fail']}` | "
            f"`{l2_exp}` / `{l2_act}` | `{code}` | {matched} |"
        )

    lines.extend(
        [
            "",
            "## トークン消費・費用サマリー",
            "",
            "| 項目 | 値 |",
            "|---|---|",
            f"| 第2層実行件数 | `{l2_count}` / `{len(outcomes)}` |",
            f"| Prompt tokens 合計 | `{total_prompt}` |",
            f"| Completion tokens 合計 | `{total_completion}` |",
            f"| Total tokens 合計 | `{total_tokens}` |",
            f"| 概算コスト合計 (USD) | `${total_cost:.6f}` |",
            f"| 第2層1件あたり平均 tokens / cost | `{avg_tokens}` / `${avg_cost:.6f}` |",
            (
                f"| 最大消費シナリオ | `{max_tok_outcome['test_id']}` "
                f"(`{max_tok_outcome['entry']['token_usage']['total_tokens']}` tokens / "
                f"`${max_tok_outcome['entry']['estimated_cost']['amount']:.6f}`) |"
                if max_tok_outcome
                else "| 最大消費シナリオ | `-` |"
            ),
        ]
    )

    lines.extend(["", "## 不合格・第2層参考所見と修正提案", ""])
    for o in outcomes:
        l2_st = o["actual_layer2_status"]
        if o["actual_pass_fail"] == "PASS" and l2_st not in ("WARN", "FAIL"):
            continue
        entry = o["entry"]
        uniq_codes = len(entry["error_codes"])
        ev_count = len(entry["evidence"])
        lines.extend(
            [
                f"### `{o['test_id']}` (第1層:`{o['actual_pass_fail']}` / 第2層:`{l2_st}` / 主コード:`{entry['error_code'] or 'NONE'}`)",
                f"- **入力参照**: `{entry['artifact_refs']['input_ref_id']}` (`sha256:{entry['artifact_refs']['input_sha256'][:12]}...`)",
                f"- **出力参照**: `{entry['artifact_refs']['output_ref_id']}` (`sha256:{entry['artifact_refs']['output_sha256'][:12]}...`)",
                f"- **第1層 / 第2層**: `{entry['layer_summary']['layer1_status']}` / `{entry['layer_summary']['layer2_status']}` (ユニークエラーコード `{uniq_codes}` 件 / 根拠エントリ `{ev_count}` 件)",
                "- **検知根拠**:",
            ]
        )
        for ev in entry["evidence"]:
            fact_tag = "確定事実" if ev["is_deterministic_fact"] else "LLM参考判定(非確定)"
            lines.append(f"  - [{fact_tag}] `{ev['code']}` @ `{ev['json_path']}`: {ev['summary']}")
        lines.extend(["- **修正提案（Gemini Neon / 人間レビュー向け）**:", o["suggested_fix"], ""])

    return "\n".join(lines).rstrip() + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run OpenCode two-layer QA suite for Gemma 4 module.")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS_PATH, help="Path to scenarios.json.")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY_PATH, help="Path to openrouter_policy.json.")
    parser.add_argument("--mode", choices=["mock", "live_api"], default="mock", help="Execution mode (default: mock).")
    parser.add_argument("--qa-model", choices=["glm", "deepseek"], default="glm", help="QA model profile.")
    parser.add_argument(
        "--allow-live-api",
        action="store_true",
        help="Explicitly authorize live OpenRouter API calls (also requires GEMMA4_ALLOW_LIVE_API=1).",
    )
    parser.add_argument("--log-out", type=Path, default=None, help="Optional JSONL log output path.")
    parser.add_argument("--report-out", type=Path, default=None, help="Optional Markdown failure report output path.")
    parser.add_argument("--fixed-timestamp", default=None, help="Optional deterministic UTC ISO timestamp for reproducible logs.")
    args = parser.parse_args(argv)

    summary = run_qa_suite(
        scenarios_path=args.scenarios,
        policy_path=args.policy,
        mode=args.mode,
        qa_model_profile=args.qa_model,
        allow_live_api=args.allow_live_api,
        log_output_path=args.log_out,
        report_output_path=args.report_out,
        fixed_timestamp=args.fixed_timestamp,
    )

    for o in summary["outcomes"]:
        tag = "MATCH" if o["expectation_matched"] else "MISMATCH"
        print(
            f"[{tag}] {o['test_id']}: l1={o['actual_pass_fail']} l2={o['actual_layer2_status']} "
            f"codes={o['actual_error_codes']}"
        )

    print(
        f"Summary: {summary['total_scenarios']} scenarios, "
        f"qa_model={summary['qa_model_profile']} ({summary['qa_model_id']}), "
        f"all_expectations_matched={summary['all_expectations_matched']}"
    )
    return 0 if summary["all_expectations_matched"] else 1


if __name__ == "__main__":
    sys.exit(main())
