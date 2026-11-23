"""End-to-end smoke runner for Gemma 4 (generator model) + Layer 1 deterministic validation.

Supports:
  - `--mode mock` (default): offline smoke using mock raw JSON text, zero API/GPU calls.
  - `--mode live_api --allow-live-api` (+ GEMMA4_ALLOW_LIVE_API=1 & OPENROUTER_API_KEY):
    calls `models.generator` (`google/gemma-4-31b-it` via pinned BF16/ZDR provider)
    with `gemma4_manga_director_skill.md`, optional multimodal previs images (`--image ref_id=path`),
    and validates the raw output strictly via `validate_pair`.

Never touches MangaGitFlow `master/script.json`. Writes optional output & sanitized log
only inside `gemma4_module/logs/` (or user-specified paths).
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import json
import mimetypes
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT.parent))

from gemma4_module.scripts.openrouter_client import (
    DEFAULT_POLICY_PATH,
    GuardedOpenRouterClient,
    TokenUsage,
    load_policy,
)
from gemma4_module.scripts.validate_gemma4 import (
    ValidationResult,
    canonical_json_sha256,
    load_json,
    text_sha256,
    validate_input_contract,
    validate_pair,
)
from gemma4_module.scripts.validate_gemma4_v12 import (
    BATON_OUTPUT_SCHEMA_PATH,
    validate_v12_input_contract,
    validate_v12_pair,
)

DEFAULT_SKILL_PATH = MODULE_ROOT / "skill" / "gemma4_manga_director_skill.md"
DEFAULT_V12_SKILL_PATH = MODULE_ROOT / "skill" / "gemma4_intimate_skill_v1.2.md"
DEFAULT_INPUT_PATH = MODULE_ROOT / "mocks" / "valid" / "chunk01_previs_input.json"
DEFAULT_MOCK_OUTPUT_PATH = MODULE_ROOT / "mocks" / "valid" / "chunk01_previs_output.json"
DEFAULT_OUTPUT_SCHEMA_PATH = MODULE_ROOT / "schemas" / "gemma4_output.schema.json"


def _encode_image_data_url(image_path: Path) -> str:
    if not image_path.exists() or not image_path.is_file():
        raise FileNotFoundError(f"Previs image not found: {image_path}")
    mime, _ = mimetypes.guess_type(str(image_path))
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        mime = "image/png"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def parse_image_bindings(raw_bindings: Sequence[str]) -> Dict[str, Path]:
    """Parse `--image ref_id=path` arguments into a validated mapping."""
    bindings: Dict[str, Path] = {}
    for item in raw_bindings:
        if "=" not in item:
            raise ValueError(f"Invalid --image format '{item}'. Expected ref_id=path/to/image.png")
        ref_id, path_str = item.split("=", 1)
        ref_id = ref_id.strip()
        path_val = Path(path_str.strip())
        if not ref_id:
            raise ValueError(f"Empty ref_id in --image '{item}'")
        bindings[ref_id] = path_val
    return bindings


def format_approved_skill_rules_section(input_data: Dict[str, Any]) -> str:
    """Format Approved+enabled 3_Skill_Gemma4 rules for dynamic system prompt injection."""
    rules = (input_data.get("skill_context") or {}).get("approved_rules") or []
    if not rules:
        return ""
    lines = ["## 動的適用済み Skill ルール（3_Skill_Gemma4: 有効=TRUE & 承認ステータス=Approved）"]
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        rid = str(rule.get("rule_id") or "").strip()
        cat = str(rule.get("category_ja") or rule.get("category") or "general").strip()
        body = str(rule.get("rule_body") or "").strip()
        if rid and body:
            lines.append(f"- [{rid} / {cat}] {body}")
    return "\n".join(lines) if len(lines) > 1 else ""


def build_gemma4_messages(
    *,
    skill_text: str,
    output_schema_text: str,
    input_data: Dict[str, Any],
    image_bindings: Optional[Dict[str, Path]] = None,
    contract_version: str = "auto",
) -> Tuple[List[Dict[str, Any]], int]:
    """Construct system + multimodal/text user messages for Gemma 4 generation."""
    is_v12 = contract_version == "v1.2" or (contract_version == "auto" and "baton_id" in input_data)
    dynamic_rules = format_approved_skill_rules_section(input_data)
    system_parts = [skill_text.strip()]
    if dynamic_rules:
        system_parts.append(dynamic_rules)
    system_parts.append("## 出力JSON Schema（厳守・純粋JSONのみ出力）\n" + output_schema_text.strip())
    system_prompt = "\n\n".join(system_parts)

    schema_label = "gemma4_baton_output.schema.json (v1.2)" if is_v12 else "gemma4_output.schema.json (v1.0.0)"
    user_content: List[Dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"以下の入力契約JSONに従い、{schema_label} に厳密準拠した"
                "純粋なJSONオブジェクト1つのみを出力してください（コードフェンスや解説文は禁止）。\n\n"
                + json.dumps(input_data, ensure_ascii=False, indent=2)
            ),
        }
    ]

    attached_count = 0
    if image_bindings:
        for ref_id, img_path in image_bindings.items():
            data_url = _encode_image_data_url(img_path)
            user_content.append({"type": "text", "text": f"[Previs Attachment ref_id={ref_id}]"})
            user_content.append({"type": "image_url", "image_url": {"url": data_url}})
            attached_count += 1

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content if attached_count > 0 else user_content[0]["text"]},
    ]
    return messages, attached_count


def run_gemma4_smoke(
    *,
    input_path: Path = DEFAULT_INPUT_PATH,
    mock_output_path: Path = DEFAULT_MOCK_OUTPUT_PATH,
    skill_path: Optional[Path] = None,
    output_schema_path: Optional[Path] = None,
    policy_path: Path = DEFAULT_POLICY_PATH,
    mode: str = "mock",
    allow_live_api: bool = False,
    image_bindings: Optional[Dict[str, Path]] = None,
    save_output_path: Optional[Path] = None,
    save_summary_path: Optional[Path] = None,
    client_override: Optional[GuardedOpenRouterClient] = None,
    contract_version: str = "auto",
) -> Dict[str, Any]:
    """Run one Gemma 4 generation (mock or live_api) and validate via Layer 1."""
    policy = load_policy(policy_path)
    gen_spec = policy["models"]["generator"]
    input_data = load_json(input_path)
    is_v12 = contract_version == "v1.2" or (contract_version == "auto" and "baton_id" in input_data)

    resolved_skill_path = skill_path or (DEFAULT_V12_SKILL_PATH if is_v12 else DEFAULT_SKILL_PATH)
    resolved_schema_path = output_schema_path or (BATON_OUTPUT_SCHEMA_PATH if is_v12 else DEFAULT_OUTPUT_SCHEMA_PATH)

    input_errors = validate_v12_input_contract(input_data) if is_v12 else validate_input_contract(input_data)
    if input_errors:
        raise ValueError(f"Input contract invalid: {[f.to_dict() for f in input_errors]}")

    skill_text = resolved_skill_path.read_text(encoding="utf-8")
    schema_text = resolved_schema_path.read_text(encoding="utf-8")
    messages, attached_images = build_gemma4_messages(
        skill_text=skill_text,
        output_schema_text=schema_text,
        input_data=input_data,
        image_bindings=image_bindings,
        contract_version="v1.2" if is_v12 else "v1.0",
    )

    if mode == "mock":
        raw_text = mock_output_path.read_text(encoding="utf-8")
        finish_reason = "stop"
        model_id = gen_spec["model_id"]
        provider = "mock"
        usage = TokenUsage(0, 0, 0)
        cost_usd = 0.0
    elif mode == "live_api":
        client = client_override or GuardedOpenRouterClient(policy, allow_live_api_flag=allow_live_api)
        resp = client.chat_completion(model_spec=gen_spec, messages=messages, response_format_json=True)
        raw_text = resp.content
        finish_reason = resp.finish_reason or "stop"
        model_id = resp.model
        provider = resp.provider
        usage = resp.token_usage
        cost_usd = resp.estimated_cost_usd
    else:
        raise ValueError(f"Unsupported mode '{mode}'. Use 'mock' or 'live_api'.")

    validation: ValidationResult = (
        validate_v12_pair(input_data, raw_text, finish_reason=finish_reason)
        if is_v12
        else validate_pair(input_data, raw_text, finish_reason=finish_reason)
    )

    if save_output_path is not None:
        save_output_path.parent.mkdir(parents=True, exist_ok=True)
        save_output_path.write_text(raw_text, encoding="utf-8", newline="\n")

    pricing = gen_spec.get("pricing_usd_per_1m_tokens", {})
    pricing_source = (
        "mock_zero_cost (in=$0/1M, out=$0/1M)"
        if mode == "mock"
        else f"openrouter_policy:{model_id} (in=${pricing.get('prompt', 0.0)}/1M, out=${pricing.get('completion', 0.0)}/1M)"
    )

    summary = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "execution_mode": mode,
        "model": model_id,
        "provider": provider,
        "required_quantization": gen_spec["required_quantization"],
        "attached_previs_images": attached_images,
        "finish_reason": finish_reason,
        "passed": validation.passed,
        "primary_error_code": validation.primary_error_code,
        "error_codes": validation.error_codes,
        "findings": [f.to_dict() for f in validation.findings],
        "token_usage": usage.to_dict(),
        "estimated_cost_usd": cost_usd,
        "pricing_source": pricing_source[:120],
        "input_sha256": canonical_json_sha256(input_data),
        "raw_output_sha256": text_sha256(raw_text),
    }

    if save_summary_path is not None:
        save_summary_path.parent.mkdir(parents=True, exist_ok=True)
        save_summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-end Gemma 4 generation + Layer 1 validation smoke test.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_PATH, help="Input contract JSON path.")
    parser.add_argument("--mock-output", type=Path, default=DEFAULT_MOCK_OUTPUT_PATH, help="Mock output JSON path.")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY_PATH, help="OpenRouter policy JSON path.")
    parser.add_argument("--mode", choices=["mock", "live_api"], default="mock", help="Execution mode (default: mock).")
    parser.add_argument(
        "--allow-live-api",
        action="store_true",
        help="Explicitly authorize live OpenRouter API call (also requires GEMMA4_ALLOW_LIVE_API=1).",
    )
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        help="Optional multimodal attachment in 'ref_id=path/to/file.png' format (repeatable).",
    )
    parser.add_argument("--save-output", type=Path, default=None, help="Optional path to save raw model output.")
    parser.add_argument("--save-summary", type=Path, default=None, help="Optional path to save sanitized smoke summary JSON.")
    args = parser.parse_args(argv)

    bindings = parse_image_bindings(args.image)
    summary = run_gemma4_smoke(
        input_path=args.input,
        mock_output_path=args.mock_output,
        policy_path=args.policy,
        mode=args.mode,
        allow_live_api=args.allow_live_api,
        image_bindings=bindings,
        save_output_path=args.save_output,
        save_summary_path=args.save_summary,
    )

    status = "PASS" if summary["passed"] else "FAIL"
    print(
        f"[{status}] mode={summary['execution_mode']} model={summary['model']} provider={summary['provider']} "
        f"quant={summary['required_quantization']} images={summary['attached_previs_images']} "
        f"tokens={summary['token_usage']['total_tokens']} cost=${summary['estimated_cost_usd']:.6f}"
    )
    if summary["findings"]:
        for f in summary["findings"]:
            print(f"  - {f['code']} @ {f['json_path']}: {f['summary']}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
