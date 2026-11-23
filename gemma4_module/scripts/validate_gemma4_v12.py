"""Deterministic validator for Gemma 4 Baton Handoff v1.2 contracts.

Validates:
  1. JSON Schema compliance (gemma4_baton_input & gemma4_baton_output Draft 2020-12)
  2. Baton ID, page ID/order/layout/panel_count, and panel ID/order consistency
  3. Staging mode (direction_first / pose_first) & coupling mode (separated / coupled) rules
  4. Color mapping & previs locked character / requires_previs constraints
  5. Strict ID references (visual.character, layer_prompts keys, dialogue.speaker)
  6. Background enum (blocks 'transparent', requires prompt for 'image') & SFX font_family (blocks 'manga')
  7. Prompt isolation & quality-tag hygiene (blocks masterpiece/LoRA tags and positive balloons/text/borders/bg)
  8. Long-chunk next_state continuity (<= 3 lines when inherit_state_required=true)
  9. Approved-only Skill rule enforcement (blocks Candidate/Rejected/unknown rule leaks)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from gemma4_module.scripts.validate_gemma4 import (
    MODULE_ROOT,
    SCHEMAS_DIR,
    ValidationFinding,
    ValidationResult,
    _finalize,
    _format_json_path,
    _load_validator,
    canonical_json_sha256,
    load_json,
    parse_raw_output_text,
    text_sha256,
)

BATON_INPUT_SCHEMA_PATH = SCHEMAS_DIR / "gemma4_baton_input.schema.json"
BATON_OUTPUT_SCHEMA_PATH = SCHEMAS_DIR / "gemma4_baton_output.schema.json"

LAYOUT_SLOT_COUNTS: Dict[str, int] = {
    "3step_emphasis": 3,
    "3_vertical_focus": 3,
    "2_columns": 2,
    "3_columns": 3,
    "4_grid": 4,
    "2A": 2,
    "full": 1,
}

VALID_SFX_FONTS = {"rock", "reggae", "gothic", "rampart"}
VALID_BACKGROUND_TYPES = {
    "school", "tone", "white", "night", "gradient",
    "erase_radial", "erase_slash", "erase_hatch_35", "dot_mist", "zozo_drip",
    "suspicious_lines", "gloomy_drip", "cloud_gauze", "menace_hatch", "eerie_lines",
    "uneasy_mist", "noise_splatter", "mottled_grad", "watercolor_hatch_mist", "marble_swirl",
    "black_snow", "lightning_flash", "kira_hatch",
    "halftone_flash", "flash_only",
    "image",
}

FORBIDDEN_QUALITY_TAG_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("quality_spell", re.compile(r"\b(masterpiece|best\s+quality|worst\s+quality|lowres|absurdres|highres|8k\s+wallpaper|score_9|score_8_up)\b", re.IGNORECASE)),
    ("lora_tag", re.compile(r"<lora:[^>]+>", re.IGNORECASE)),
)

# Negative exclusion clauses allowed in cutout prompts (stripped before positive contamination checks)
NEGATION_EXCLUSION_PATTERN = re.compile(
    r"(?:\b(?:no|without)\s+(?:speech\s+bubbles?|word\s+balloons?|balloons?|dialogue(?:\s+text)?|comic\s+text|text|panel\s+borders?|comic\s+frames?|borders?|frames?|detailed\s+background|complex\s+background|scenery\s+background|background\s+scenery|background|multiple\s+characters)\b|"
    r"(?:吹き出し|フキダシ|セリフ|台詞|文字|コマ枠|枠線|背景)(?:なし|を描き込まない|を入れない))",
    re.IGNORECASE,
)

FORBIDDEN_POSITIVE_CONTAMINATION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("speech_bubble", re.compile(r"\bspeech\s+bubbles?\b|\bword\s+balloons?\b|吹き出し|フキダシ", re.IGNORECASE)),
    ("dialogue_text", re.compile(r"\bdialogue\s+text\b|\bcomic\s+text\b|\bcaption\s+box\b|台詞文字|セリフ入り|文字入れ", re.IGNORECASE)),
    ("panel_border", re.compile(r"\bpanel\s+borders?\b|\bcomic\s+frames?\b|\bgutter\b|コマ枠|枠線入り", re.IGNORECASE)),
    ("detailed_background", re.compile(r"\bdetailed\s+background\b|\bcomplex\s+background\b|\bscenery\s+background\b|背景を描写|背景付き", re.IGNORECASE)),
)

FORBIDDEN_MULTI_CHAR_PATTERN = re.compile(
    r"\b(multiple\s+characters|group\s+shot|2girls|2boys|1boy\s+1girl)\b|複数人を描写",
    re.IGNORECASE,
)


def _strip_negations(text: str) -> str:
    return NEGATION_EXCLUSION_PATTERN.sub(" ", str(text or ""))


def _scan_prompt_hygiene(
    prompt: str,
    *,
    json_path: str,
    allow_multi_char: bool,
    label_prefix: str,
) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    for tag_name, pat in FORBIDDEN_QUALITY_TAG_PATTERNS:
        if pat.search(prompt):
            findings.append(
                ValidationFinding(
                    code="ERR_PROMPT_QUALITY_TAG_CONTAMINATION",
                    json_path=json_path,
                    summary=f"{label_prefix} contains forbidden model quality/LoRA spell ({tag_name}).",
                )
            )
    positive_only = _strip_negations(prompt)
    for elem_name, pat in FORBIDDEN_POSITIVE_CONTAMINATION_PATTERNS:
        if pat.search(positive_only):
            findings.append(
                ValidationFinding(
                    code="ERR_I2I_PROMPT_CONTAMINATION",
                    json_path=json_path,
                    summary=f"{label_prefix} contains forbidden non-foreground element ({elem_name}).",
                )
            )
    if not allow_multi_char and FORBIDDEN_MULTI_CHAR_PATTERN.search(positive_only):
        findings.append(
            ValidationFinding(
                code="ERR_I2I_PROMPT_CONTAMINATION",
                json_path=json_path,
                summary=f"{label_prefix} contains multi-character tokens in single-character separated mode.",
            )
        )
    return findings


def validate_v12_input_contract(input_data: Dict[str, Any]) -> List[ValidationFinding]:
    """Validate BATON_HANDOFF v1.2 input JSON against schema and internal referential integrity."""
    findings: List[ValidationFinding] = []
    validator = _load_validator(BATON_INPUT_SCHEMA_PATH)
    for err in sorted(validator.iter_errors(input_data), key=lambda e: list(e.absolute_path)):
        path = _format_json_path(list(err.absolute_path))
        code = "ERR_SCHEMA_INPUT_INVALID"
        if "approved_rules" in path and ("approval_status" in path or "enabled" in path):
            code = "ERR_INPUT_CONTAINS_UNAPPROVED_RULE"
        findings.append(
            ValidationFinding(
                code=code,
                json_path=path,
                summary=f"Input schema violation: {err.message}",
            )
        )
    if findings:
        return findings

    char_ids = [c["character_id"] for c in input_data["characters"]]
    if len(char_ids) != len(set(char_ids)):
        findings.append(
            ValidationFinding(
                code="ERR_CHARACTER_ID_DUPLICATE",
                json_path="$.characters",
                summary="Duplicate character_id detected in baton input.characters.",
            )
        )
    char_id_set = set(char_ids)

    seen_page_ids: set[str] = set()
    seen_panel_ids: set[str] = set()
    for p_idx, tp in enumerate(input_data["target_pages"]):
        pg_id = tp["page_id"]
        if pg_id in seen_page_ids:
            findings.append(
                ValidationFinding(
                    code="ERR_PAGE_ID_MISMATCH",
                    json_path=f"$.target_pages[{p_idx}].page_id",
                    summary=f"Duplicate target page_id '{pg_id}'.",
                )
            )
        seen_page_ids.add(pg_id)

        layout_id = tp["layout_id"]
        panel_count = tp["panel_count"]
        if layout_id in LAYOUT_SLOT_COUNTS and panel_count != LAYOUT_SLOT_COUNTS[layout_id]:
            findings.append(
                ValidationFinding(
                    code="ERR_PANEL_COUNT_MISMATCH",
                    json_path=f"$.target_pages[{p_idx}].panel_count",
                    summary=f"Layout '{layout_id}' requires {LAYOUT_SLOT_COUNTS[layout_id]} panels, got {panel_count}.",
                )
            )

        spec_panels = tp.get("panels")
        if spec_panels is not None:
            if len(spec_panels) != panel_count:
                findings.append(
                    ValidationFinding(
                        code="ERR_PANEL_COUNT_MISMATCH",
                        json_path=f"$.target_pages[{p_idx}].panels",
                        summary=f"target_pages[{p_idx}].panels length ({len(spec_panels)}) != panel_count ({panel_count}).",
                    )
                )
            for k_idx, sp in enumerate(spec_panels):
                pid = sp["panel_id"]
                if pid in seen_panel_ids:
                    findings.append(
                        ValidationFinding(
                            code="ERR_PANEL_ID_DUPLICATE",
                            json_path=f"$.target_pages[{p_idx}].panels[{k_idx}].panel_id",
                            summary=f"Duplicate panel_id '{pid}' in target_pages.",
                        )
                    )
                seen_panel_ids.add(pid)
                for cid in sp.get("locked_character_ids") or []:
                    if cid not in char_id_set:
                        findings.append(
                            ValidationFinding(
                                code="ERR_CHARACTER_ID_UNKNOWN",
                                json_path=f"$.target_pages[{p_idx}].panels[{k_idx}].locked_character_ids",
                                summary=f"Unknown character_id '{cid}' in locked_character_ids.",
                            )
                        )
                for color_key, cid in (sp.get("color_mapping") or {}).items():
                    if cid not in char_id_set:
                        findings.append(
                            ValidationFinding(
                                code="ERR_CHARACTER_ID_UNKNOWN",
                                json_path=f"$.target_pages[{p_idx}].panels[{k_idx}].color_mapping.{color_key}",
                                summary=f"Unknown character_id '{cid}' in color_mapping.",
                            )
                        )

    for pv_idx, pv in enumerate(input_data.get("previs_assets") or []):
        if seen_panel_ids and pv["panel_id"] not in seen_panel_ids:
            findings.append(
                ValidationFinding(
                    code="ERR_PANEL_ID_MISMATCH",
                    json_path=f"$.previs_assets[{pv_idx}].panel_id",
                    summary=f"Previs panel_id '{pv['panel_id']}' is not listed in target_pages.",
                )
            )
        for cid in pv.get("locked_character_ids") or []:
            if cid not in char_id_set:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_UNKNOWN",
                        json_path=f"$.previs_assets[{pv_idx}].locked_character_ids",
                        summary=f"Previs locked_character_id '{cid}' is not defined in characters.",
                    )
                )

    approved_ids = {r["rule_id"] for r in input_data["skill_context"]["approved_rules"]}
    blocked_ids = set(input_data["skill_context"].get("blocked_rule_ids") or [])
    overlap = sorted(approved_ids & blocked_ids)
    if overlap:
        findings.append(
            ValidationFinding(
                code="ERR_INPUT_CONTAINS_UNAPPROVED_RULE",
                json_path="$.skill_context",
                summary=f"Rule IDs appear in both approved_rules and blocked_rule_ids: {overlap}",
            )
        )

    return findings


def _check_v12_pages_and_panels(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    if output_data["baton_id"] != input_data["baton_id"]:
        findings.append(
            ValidationFinding(
                code="ERR_BATON_ID_MISMATCH",
                json_path="$.baton_id",
                summary=f"Expected baton_id '{input_data['baton_id']}', got '{output_data['baton_id']}'.",
            )
        )

    if "insert_after_page_id" in input_data and input_data["insert_after_page_id"] is not None:
        if output_data.get("insert_after_page_id") != input_data["insert_after_page_id"]:
            findings.append(
                ValidationFinding(
                    code="ERR_PAGE_ID_MISMATCH",
                    json_path="$.insert_after_page_id",
                    summary=(
                        f"Expected insert_after_page_id '{input_data['insert_after_page_id']}', "
                        f"got '{output_data.get('insert_after_page_id')}'."
                    ),
                )
            )

    target_pages = input_data["target_pages"]
    out_pages = output_data["pages"]
    if len(out_pages) != len(target_pages):
        findings.append(
            ValidationFinding(
                code="ERR_PAGE_ID_MISMATCH",
                json_path="$.pages",
                summary=f"Expected {len(target_pages)} target page(s), got {len(out_pages)}.",
            )
        )
        return findings

    char_id_set = {c["character_id"] for c in input_data["characters"]}
    previs_by_panel = {pv["panel_id"]: pv for pv in (input_data.get("previs_assets") or [])}
    seen_out_page_ids: set[str] = set()
    seen_out_panel_ids: set[str] = set()

    for pg_idx, (tp, op) in enumerate(zip(target_pages, out_pages)):
        pg_path = f"$.pages[{pg_idx}]"
        if op["id"] in seen_out_page_ids:
            findings.append(
                ValidationFinding(
                    code="ERR_PAGE_ID_MISMATCH",
                    json_path=f"{pg_path}.id",
                    summary=f"Duplicate page id '{op['id']}' in output.",
                )
            )
        seen_out_page_ids.add(op["id"])

        if op["id"] != tp["page_id"]:
            findings.append(
                ValidationFinding(
                    code="ERR_PAGE_ID_MISMATCH",
                    json_path=f"{pg_path}.id",
                    summary=f"Expected page id '{tp['page_id']}', got '{op['id']}'.",
                )
            )
        if op["scene_id"] != tp["scene_id"]:
            findings.append(
                ValidationFinding(
                    code="ERR_SCENE_ID_MISMATCH",
                    json_path=f"{pg_path}.scene_id",
                    summary=f"Expected scene_id '{tp['scene_id']}', got '{op['scene_id']}'.",
                )
            )
        if op["layout_id"] != tp["layout_id"]:
            findings.append(
                ValidationFinding(
                    code="ERR_LAYOUT_MISMATCH",
                    json_path=f"{pg_path}.layout_id",
                    summary=f"Expected layout_id '{tp['layout_id']}', got '{op['layout_id']}'.",
                )
            )
        if len(op["panels"]) != tp["panel_count"]:
            findings.append(
                ValidationFinding(
                    code="ERR_PANEL_COUNT_MISMATCH",
                    json_path=f"{pg_path}.panels",
                    summary=f"Page '{op['id']}' expected {tp['panel_count']} panel(s), got {len(op['panels'])}.",
                )
            )

        spec_panels = tp.get("panels") or []
        if spec_panels and len(spec_panels) == len(op["panels"]):
            spec_ids = [sp["panel_id"] for sp in spec_panels]
            out_pids = [p["id"] for p in op["panels"]]
            if set(out_pids) != set(spec_ids):
                findings.append(
                    ValidationFinding(
                        code="ERR_PANEL_ID_MISMATCH",
                        json_path=f"{pg_path}.panels",
                        summary=f"Page '{op['id']}' panel IDs mismatch (expected={spec_ids}, actual={out_pids}).",
                    )
                )
            elif out_pids != spec_ids:
                findings.append(
                    ValidationFinding(
                        code="ERR_PANEL_ORDER_MISMATCH",
                        json_path=f"{pg_path}.panels",
                        summary=f"Page '{op['id']}' panel order mismatch (expected={spec_ids}, actual={out_pids}).",
                    )
                )

        spec_by_pid = {sp["panel_id"]: sp for sp in spec_panels}
        for p_idx, panel in enumerate(op["panels"]):
            p_path = f"{pg_path}.panels[{p_idx}]"
            pid = panel["id"]
            if pid in seen_out_panel_ids:
                findings.append(
                    ValidationFinding(
                        code="ERR_PANEL_ID_DUPLICATE",
                        json_path=f"{p_path}.id",
                        summary=f"Duplicate panel id '{pid}' across pages.",
                    )
                )
            seen_out_panel_ids.add(pid)

            sp = spec_by_pid.get(pid, {})
            pv = previs_by_panel.get(pid)
            no_figures = bool(panel.get("no_figures", False))

            if "staging_mode" in sp and panel["staging_mode"] != sp["staging_mode"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_STAGING_MODE_MISMATCH",
                        json_path=f"{p_path}.staging_mode",
                        summary=f"Panel '{pid}' expected staging_mode '{sp['staging_mode']}', got '{panel['staging_mode']}'.",
                    )
                )
            if "coupling_mode" in sp and panel["coupling_mode"] != sp["coupling_mode"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_COUPLING_MODE_MISMATCH",
                        json_path=f"{p_path}.coupling_mode",
                        summary=f"Panel '{pid}' expected coupling_mode '{sp['coupling_mode']}', got '{panel['coupling_mode']}'.",
                    )
                )
            if "requires_previs" in sp and panel["requires_previs"] != sp["requires_previs"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_REF_MISSING",
                        json_path=f"{p_path}.requires_previs",
                        summary=f"Panel '{pid}' expected requires_previs={sp['requires_previs']}, got {panel['requires_previs']}.",
                    )
                )

            if panel["staging_mode"] == "pose_first" and not no_figures and not panel["requires_previs"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_REF_MISSING",
                        json_path=f"{p_path}.requires_previs",
                        summary=f"Panel '{pid}' has staging_mode='pose_first' so requires_previs must be true.",
                    )
                )

            if pv is not None and not panel["requires_previs"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_REF_MISSING",
                        json_path=f"{p_path}.requires_previs",
                        summary=f"Panel '{pid}' has previs_assets in input so requires_previs must be true.",
                    )
                )

            # Dialogue speaker checks
            for d_idx, dlg in enumerate(panel.get("dialogue") or []):
                spk = dlg["speaker"]
                if spk not in char_id_set:
                    findings.append(
                        ValidationFinding(
                            code="ERR_CHARACTER_ID_UNKNOWN",
                            json_path=f"{p_path}.dialogue[{d_idx}].speaker",
                            summary=f"Unknown dialogue speaker '{spk}' in panel '{pid}'.",
                        )
                    )

            if no_figures:
                continue

            visual = panel.get("visual") or {}
            main_char = visual.get("character")
            if main_char not in char_id_set:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_UNKNOWN",
                        json_path=f"{p_path}.visual.character",
                        summary=f"Unknown visual.character '{main_char}' in panel '{pid}'.",
                    )
                )

            layer_prompts = panel.get("layer_prompts") or {}
            if not layer_prompts:
                findings.append(
                    ValidationFinding(
                        code="ERR_I2I_CHARACTER_MISMATCH",
                        json_path=f"{p_path}.layer_prompts",
                        summary=f"Panel '{pid}' requires non-empty layer_prompts when no_figures is false.",
                    )
                )
            for cid in layer_prompts:
                if cid not in char_id_set:
                    findings.append(
                        ValidationFinding(
                            code="ERR_CHARACTER_ID_UNKNOWN",
                            json_path=f"{p_path}.layer_prompts.{cid}",
                            summary=f"Unknown character_id '{cid}' in layer_prompts for panel '{pid}'.",
                        )
                    )
            if main_char in char_id_set and layer_prompts and main_char not in layer_prompts:
                findings.append(
                    ValidationFinding(
                        code="ERR_I2I_CHARACTER_MISMATCH",
                        json_path=f"{p_path}.layer_prompts",
                        summary=f"Panel '{pid}' visual.character '{main_char}' missing from layer_prompts.",
                    )
                )

            # Locked characters from target_panel / color_mapping / previs_assets
            required_chars: set[str] = set(sp.get("locked_character_ids") or [])
            required_chars.update((sp.get("color_mapping") or {}).values())
            if pv is not None:
                required_chars.update(pv.get("locked_character_ids") or [])
                required_chars.update((pv.get("color_mapping") or {}).values())
            if required_chars:
                missing_chars = sorted(required_chars - set(layer_prompts.keys()))
                if missing_chars:
                    findings.append(
                        ValidationFinding(
                            code="ERR_PREVIS_CHARACTER_MISMATCH",
                            json_path=f"{p_path}.layer_prompts",
                            summary=f"Panel '{pid}' drops locked/color-mapped previs characters: {missing_chars}.",
                        )
                    )
                if pv is not None and not pv.get("allow_additional_characters", False):
                    extra_chars = sorted(set(layer_prompts.keys()) - required_chars)
                    if extra_chars:
                        findings.append(
                            ValidationFinding(
                                code="ERR_PREVIS_CHARACTER_MISMATCH",
                                json_path=f"{p_path}.layer_prompts",
                                summary=f"Panel '{pid}' adds unauthorized characters not in previs lock: {extra_chars}.",
                            )
                        )

            # Prompt isolation & quality-tag hygiene
            coupling_mode = panel["coupling_mode"]
            findings.extend(
                _scan_prompt_hygiene(
                    visual.get("prompt", ""),
                    json_path=f"{p_path}.visual.prompt",
                    allow_multi_char=(coupling_mode == "coupled"),
                    label_prefix=f"Panel '{pid}' visual.prompt",
                )
            )
            for cid, lprompt in layer_prompts.items():
                findings.extend(
                    _scan_prompt_hygiene(
                        lprompt,
                        json_path=f"{p_path}.layer_prompts.{cid}",
                        allow_multi_char=False,
                        label_prefix=f"Panel '{pid}' layer_prompts['{cid}']",
                    )
                )

    return findings


def _check_v12_state_and_skills(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    inherit_req = bool(input_data.get("inherit_state_required", False))
    next_state = output_data.get("next_state")

    if inherit_req:
        if not isinstance(next_state, str) or not next_state.strip():
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHAIN_BROKEN",
                    json_path="$.next_state",
                    summary="inherit_state_required=true requires non-empty next_state string.",
                )
            )
        else:
            lines = [ln for ln in next_state.splitlines() if ln.strip()]
            if len(lines) > 3:
                findings.append(
                    ValidationFinding(
                        code="ERR_STATE_CHAIN_BROKEN",
                        json_path="$.next_state",
                        summary=f"next_state must be <= 3 non-empty lines, got {len(lines)}.",
                    )
                )

    skill_ctx = input_data["skill_context"]
    approved_ids = {r["rule_id"] for r in skill_ctx["approved_rules"]}
    blocked_ids = set(skill_ctx.get("blocked_rule_ids") or [])

    for idx, rid in enumerate(output_data.get("applied_rule_ids") or []):
        if rid in blocked_ids or rid not in approved_ids:
            findings.append(
                ValidationFinding(
                    code="ERR_UNAPPROVED_RULE_INJECTION",
                    json_path=f"$.applied_rule_ids[{idx}]",
                    summary=f"Rule ID '{rid}' is not in approved_rules (blocked or unapproved).",
                )
            )

    if blocked_ids:
        serialized = json.dumps(output_data, ensure_ascii=False)
        for blocked in sorted(blocked_ids):
            if re.search(rf"\b{re.escape(blocked)}\b", serialized):
                findings.append(
                    ValidationFinding(
                        code="ERR_UNAPPROVED_RULE_INJECTION",
                        json_path="$",
                        summary=f"Blocked/unapproved rule ID '{blocked}' leaked into output payload.",
                    )
                )

    return findings


def _classify_v12_schema_error(path: str, message: str) -> str:
    if path.endswith(".background.type") and "transparent" in message:
        return "ERR_BACKGROUND_TRANSPARENT_FORBIDDEN"
    if path.endswith(".font_family") and "manga" in message:
        return "ERR_SFX_FONT_FORBIDDEN"
    return "ERR_SCHEMA_OUTPUT_INVALID"


def validate_v12_pair(
    input_data: Dict[str, Any],
    output_source: Any,
    *,
    finish_reason: Optional[str] = None,
) -> ValidationResult:
    """Validate a v1.2 BATON_HANDOFF input and lightweight compiler-input output."""
    input_digest = canonical_json_sha256(input_data) if isinstance(input_data, dict) else text_sha256(str(input_data))
    findings: List[ValidationFinding] = []

    if not isinstance(input_data, dict):
        findings.append(
            ValidationFinding(
                code="ERR_SCHEMA_INPUT_INVALID",
                json_path="$",
                summary="Input payload must be a JSON object.",
            )
        )
        return _finalize(findings, input_digest, text_sha256(str(output_source)))

    findings.extend(validate_v12_input_contract(input_data))

    if isinstance(output_source, str):
        output_digest = text_sha256(output_source)
        output_data, parse_findings = parse_raw_output_text(output_source, finish_reason=finish_reason)
        findings.extend(parse_findings)
        if output_data is None:
            return _finalize(findings, input_digest, output_digest)
    elif isinstance(output_source, dict):
        output_data = output_source
        output_digest = canonical_json_sha256(output_data)
    else:
        output_digest = text_sha256(str(output_source))
        findings.append(
            ValidationFinding(
                code="ERR_SCHEMA_OUTPUT_INVALID",
                json_path="$",
                summary=f"Unsupported output_source type: {type(output_source).__name__}",
            )
        )
        return _finalize(findings, input_digest, output_digest)

    out_validator = _load_validator(BATON_OUTPUT_SCHEMA_PATH)
    for err in sorted(out_validator.iter_errors(output_data), key=lambda e: list(e.absolute_path)):
        path = _format_json_path(list(err.absolute_path))
        findings.append(
            ValidationFinding(
                code=_classify_v12_schema_error(path, err.message),
                json_path=path,
                summary=f"Output schema violation: {err.message}",
            )
        )

    if not findings:
        findings.extend(_check_v12_pages_and_panels(input_data, output_data))
        findings.extend(_check_v12_state_and_skills(input_data, output_data))

    return _finalize(findings, input_digest, output_digest)


def validate_v12_chunk_sequence(chunk_pairs: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> ValidationResult:
    """Validate sequential v1.2 chunks and verify next_state -> previous_state continuity."""
    findings: List[ValidationFinding] = []
    if len(chunk_pairs) < 2:
        findings.append(
            ValidationFinding(
                code="ERR_STATE_CHAIN_BROKEN",
                json_path="$",
                summary="Sequence validation requires at least 2 chunk pairs.",
            )
        )
        return _finalize(findings, canonical_json_sha256([]), canonical_json_sha256([]))

    combined_in = []
    combined_out = []
    for idx, (inp, out) in enumerate(chunk_pairs):
        combined_in.append(inp)
        combined_out.append(out)
        pair_res = validate_v12_pair(inp, out)
        for f in pair_res.findings:
            findings.append(
                ValidationFinding(
                    code=f.code,
                    json_path=f"$.chunks[{idx}].{f.json_path.lstrip('$.')}",
                    summary=f"[chunk {idx}] {f.summary}",
                    severity=f.severity,
                    layer=f.layer,
                    is_deterministic_fact=f.is_deterministic_fact,
                )
            )

    for idx in range(len(chunk_pairs) - 1):
        prev_in, prev_out = chunk_pairs[idx]
        next_in = chunk_pairs[idx + 1][0]
        if not isinstance(prev_out, dict) or not isinstance(next_in, dict):
            continue
        emitted = prev_out.get("next_state")
        received = next_in.get("previous_state")
        if prev_in.get("inherit_state_required") and not received:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHAIN_BROKEN",
                    json_path=f"$.chunks[{idx + 1}].previous_state",
                    summary=f"Chunk {idx + 1} previous_state missing while chunk {idx} required state handoff.",
                )
            )
            continue
        if emitted and received is not None and emitted != received:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHAIN_BROKEN",
                    json_path=f"$.chunks[{idx + 1}].previous_state",
                    summary=f"Chunk {idx} next_state does not match chunk {idx + 1} previous_state.",
                )
            )

    return _finalize(findings, canonical_json_sha256(combined_in), canonical_json_sha256(combined_out))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic validator for Gemma 4 v1.2 Baton contracts.")
    parser.add_argument("--input", required=True, type=Path, help="Path to Gemma 4 baton input JSON.")
    parser.add_argument("--output", required=True, type=Path, help="Path to Gemma 4 v1.2 output JSON or raw text.")
    parser.add_argument("--raw", action="store_true", help="Treat --output as raw model text.")
    parser.add_argument("--finish-reason", default=None, help="Optional API finish_reason.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print structured JSON result.")
    args = parser.parse_args(argv)

    input_data = load_json(args.input)
    output_source: Any = args.output.read_text(encoding="utf-8") if (args.raw or args.output.suffix != ".json") else load_json(args.output)
    result = validate_v12_pair(input_data, output_source, finish_reason=args.finish_reason)
    if args.as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        status = "PASS" if result.passed else "FAIL"
        print(f"[{status}] primary_error_code={result.primary_error_code} findings={len(result.findings)}")
        for f in result.findings:
            print(f"  - {f.code} @ {f.json_path}: {f.summary}")
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
