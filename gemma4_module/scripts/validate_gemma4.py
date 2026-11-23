"""Deterministic validator for Gemma 4 Manga Director intermediate contracts.

Validates:
  1. JSON Schema compliance (input & output Draft 2020-12)
  2. Scene ID, Chunk ID, Panel ID, and Character ID consistency
  3. Previs character, camera, slot, and reference binding constraints
  4. Multi-chunk next_state continuity and transition justification
  5. Raw output integrity (empty, truncated, markdown-wrapped, malformed JSON)
  6. Approved-only Skill rule enforcement (blocks Candidate/Rejected/unknown rules)
  7. Per-character I2I prompt isolation (blocks dialogue/balloons/borders/background)

External APIs, GPU, and MangaGitFlow core are not required.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from jsonschema import Draft202012Validator


MODULE_ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = MODULE_ROOT / "schemas"
INPUT_SCHEMA_PATH = SCHEMAS_DIR / "gemma4_input.schema.json"
OUTPUT_SCHEMA_PATH = SCHEMAS_DIR / "gemma4_output.schema.json"
QA_LOG_SCHEMA_PATH = SCHEMAS_DIR / "qa_log_entry.schema.json"

# Tokens that must NOT appear in positive per-character I2I prompts.
FORBIDDEN_I2I_PROMPT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("speech_bubble", re.compile(r"\bspeech\s+bubbles?\b|\bword\s+balloons?\b|吹き出し|フキダシ", re.IGNORECASE)),
    ("dialogue_text", re.compile(r"\bdialogue\s+text\b|\bcomic\s+text\b|\bcaption\s+box\b|台詞文字|セリフ入り|文字入れ", re.IGNORECASE)),
    ("panel_border", re.compile(r"\bpanel\s+borders?\b|\bcomic\s+frames?\b|\bgutter\b|コマ枠|枠線入り", re.IGNORECASE)),
    (
        "detailed_background",
        re.compile(
            r"\bdetailed\s+background\b|\bcomplex\s+background\b|\bscenery\s+background\b|背景を描写|背景付き|エレベーター内装を描写",
            re.IGNORECASE,
        ),
    ),
    ("multi_character", re.compile(r"\bmultiple\s+characters\b|\bgroup\s+shot\b|複数人を描写|3人全員を描写", re.IGNORECASE)),
)

# Fields in next_state where an unexplained change from previous_state is a continuity error.
TRACKED_TRANSITION_FIELDS: Tuple[str, ...] = ("position", "outfit_state", "props_held")


@dataclass
class ValidationFinding:
    code: str
    json_path: str
    summary: str
    severity: str = "error"
    layer: str = "layer1_deterministic"
    is_deterministic_fact: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationResult:
    passed: bool
    primary_error_code: Optional[str]
    error_codes: List[str]
    findings: List[ValidationFinding]
    input_sha256: str
    output_sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "primary_error_code": self.primary_error_code,
            "error_codes": self.error_codes,
            "findings": [f.to_dict() for f in self.findings],
            "input_sha256": self.input_sha256,
            "output_sha256": self.output_sha256,
        }


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_json_sha256(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def text_sha256(raw_text: str) -> str:
    return hashlib.sha256(raw_text.encode("utf-8")).hexdigest()


def _load_validator(schema_path: Path) -> Draft202012Validator:
    schema = load_json(schema_path)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _format_json_path(path_parts: Sequence[Any]) -> str:
    if not path_parts:
        return "$"
    out = "$"
    for part in path_parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}"
    return out


def _detect_truncation(raw_text: str) -> bool:
    stripped = raw_text.strip()
    if not stripped:
        return False
    if stripped.startswith("{") and not stripped.endswith("}"):
        return True
    if stripped.startswith("[") and not stripped.endswith("]"):
        return True
    # Count unescaped braces/brackets/quotes
    in_string = False
    escaped = False
    brace_depth = 0
    bracket_depth = 0
    for ch in stripped:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth -= 1
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
    return in_string or brace_depth > 0 or bracket_depth > 0


def parse_raw_output_text(
    raw_text: str,
    *,
    finish_reason: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], List[ValidationFinding]]:
    """Parse raw Gemma 4 text response and classify empty/truncated/wrapped/syntax failures."""
    findings: List[ValidationFinding] = []

    if raw_text is None or not raw_text.strip():
        findings.append(
            ValidationFinding(
                code="ERR_OUTPUT_EMPTY",
                json_path="$",
                summary="Model output is empty or whitespace-only.",
            )
        )
        return None, findings

    stripped = raw_text.strip()

    if finish_reason == "length":
        findings.append(
            ValidationFinding(
                code="ERR_OUTPUT_TRUNCATED",
                json_path="$",
                summary="Model response terminated with finish_reason='length' (truncated output).",
            )
        )
        return None, findings

    if stripped.startswith("```") or "```json" in stripped:
        findings.append(
            ValidationFinding(
                code="ERR_OUTPUT_MARKDOWN_WRAPPED",
                json_path="$",
                summary="Output contains Markdown code fences instead of pure JSON.",
            )
        )
        return None, findings

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        if _detect_truncation(stripped) or "Unterminated string" in exc.msg or exc.pos >= len(stripped) - 1:
            findings.append(
                ValidationFinding(
                    code="ERR_OUTPUT_TRUNCATED",
                    json_path="$",
                    summary=f"JSON appears truncated before completion (line {exc.lineno}, col {exc.colno}).",
                )
            )
        else:
            findings.append(
                ValidationFinding(
                    code="ERR_JSON_SYNTAX_ERROR",
                    json_path="$",
                    summary=f"Malformed JSON syntax at line {exc.lineno}, col {exc.colno}: {exc.msg}.",
                )
            )
        return None, findings

    if not isinstance(parsed, dict):
        findings.append(
            ValidationFinding(
                code="ERR_SCHEMA_OUTPUT_INVALID",
                json_path="$",
                summary=f"Top-level JSON value must be an object, got {type(parsed).__name__}.",
            )
        )
        return None, findings

    return parsed, findings


def validate_input_contract(input_data: Dict[str, Any]) -> List[ValidationFinding]:
    """Validate input JSON against schema and internal referential integrity."""
    findings: List[ValidationFinding] = []
    validator = _load_validator(INPUT_SCHEMA_PATH)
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
                summary="Duplicate character_id detected in input.characters.",
            )
        )
    char_id_set = set(char_ids)

    expected_panel_ids = [p["panel_id"] for p in input_data["scene_skeleton"]["expected_panels"]]
    if len(expected_panel_ids) != len(set(expected_panel_ids)):
        findings.append(
            ValidationFinding(
                code="ERR_PANEL_ID_DUPLICATE",
                json_path="$.scene_skeleton.expected_panels",
                summary="Duplicate panel_id detected in expected_panels.",
            )
        )
    expected_panel_set = set(expected_panel_ids)

    # Validate previs_assets references
    for idx, pv in enumerate(input_data.get("previs_assets", [])):
        if pv["panel_id"] not in expected_panel_set:
            findings.append(
                ValidationFinding(
                    code="ERR_PANEL_ID_MISMATCH",
                    json_path=f"$.previs_assets[{idx}].panel_id",
                    summary=f"Previs panel_id '{pv['panel_id']}' is not listed in expected_panels.",
                )
            )
        if pv.get("previs_mode") == "group" and not any(
            a.get("kind") == "previs_3d_all" for a in pv.get("assets", [])
        ):
            findings.append(
                ValidationFinding(
                    code="ERR_PREVIS_REF_MISSING",
                    json_path=f"$.previs_assets[{idx}].assets",
                    summary=f"Group previs panel '{pv['panel_id']}' requires a previs_3d_all asset.",
                )
            )
        for cid in pv["locked_character_ids"]:
            if cid not in char_id_set:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_UNKNOWN",
                        json_path=f"$.previs_assets[{idx}].locked_character_ids",
                        summary=f"Previs locked_character_id '{cid}' is not defined in characters.",
                    )
                )

    # Validate skill approved rules vs blocked rules overlap
    approved_ids = {r["rule_id"] for r in input_data["skill_context"]["approved_rules"]}
    blocked_ids = set(input_data["skill_context"].get("blocked_rule_ids", []))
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


def _check_ids_and_panels(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    skeleton = input_data["scene_skeleton"]

    if output_data["scene_id"] != skeleton["scene_id"]:
        findings.append(
            ValidationFinding(
                code="ERR_SCENE_ID_MISMATCH",
                json_path="$.scene_id",
                summary=f"Expected scene_id '{skeleton['scene_id']}', got '{output_data['scene_id']}'.",
            )
        )

    if output_data["chunk_id"] != skeleton["chunk_id"]:
        findings.append(
            ValidationFinding(
                code="ERR_CHUNK_ID_MISMATCH",
                json_path="$.chunk_id",
                summary=f"Expected chunk_id '{skeleton['chunk_id']}', got '{output_data['chunk_id']}'.",
            )
        )

    expected_panels = sorted(skeleton["expected_panels"], key=lambda p: p["order"])
    expected_ids = [p["panel_id"] for p in expected_panels]
    expected_by_id = {p["panel_id"]: p for p in expected_panels}

    out_panels = output_data["panels"]
    out_ids = [p["panel_id"] for p in out_panels]

    if len(out_ids) != len(set(out_ids)):
        findings.append(
            ValidationFinding(
                code="ERR_PANEL_ID_DUPLICATE",
                json_path="$.panels",
                summary="Duplicate panel_id detected in output.panels.",
            )
        )

    if set(out_ids) != set(expected_ids):
        missing = sorted(set(expected_ids) - set(out_ids))
        extra = sorted(set(out_ids) - set(expected_ids))
        findings.append(
            ValidationFinding(
                code="ERR_PANEL_ID_MISMATCH",
                json_path="$.panels",
                summary=f"Panel ID set mismatch (missing={missing}, unexpected={extra}).",
            )
        )
    elif out_ids != expected_ids:
        findings.append(
            ValidationFinding(
                code="ERR_PANEL_ORDER_MISMATCH",
                json_path="$.panels",
                summary=f"Panel sequence order mismatch (expected={expected_ids}, actual={out_ids}).",
            )
        )

    char_id_set = {c["character_id"] for c in input_data["characters"]}

    for p_idx, panel in enumerate(out_panels):
        p_path = f"$.panels[{p_idx}]"
        pid = panel["panel_id"]
        exp_panel = expected_by_id.get(pid, {})

        # Dialogues speaker checks
        seen_dialogue_ids = set()
        for d_idx, dlg in enumerate(panel["dialogues"]):
            did = dlg["dialogue_id"]
            if did in seen_dialogue_ids:
                findings.append(
                    ValidationFinding(
                        code="ERR_DIALOGUE_ID_DUPLICATE",
                        json_path=f"{p_path}.dialogues[{d_idx}].dialogue_id",
                        summary=f"Duplicate dialogue_id '{did}' in panel '{pid}'.",
                    )
                )
            seen_dialogue_ids.add(did)

            speaker = dlg["speaker_id"]
            kind = dlg["kind"]
            if kind == "narration":
                if speaker is not None and speaker not in char_id_set:
                    findings.append(
                        ValidationFinding(
                            code="ERR_CHARACTER_ID_UNKNOWN",
                            json_path=f"{p_path}.dialogues[{d_idx}].speaker_id",
                            summary=f"Unknown narration speaker_id '{speaker}' in panel '{pid}'.",
                        )
                    )
            else:
                if speaker is None or speaker not in char_id_set:
                    findings.append(
                        ValidationFinding(
                            code="ERR_CHARACTER_ID_UNKNOWN",
                            json_path=f"{p_path}.dialogues[{d_idx}].speaker_id",
                            summary=f"Non-narration dialogue requires valid registered speaker_id; got '{speaker}'.",
                        )
                    )

        # Character states & visibility checks
        visible_chars: List[str] = []
        seen_state_chars = set()
        for c_idx, cstate in enumerate(panel["character_states"]):
            cid = cstate["character_id"]
            if cid not in char_id_set:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_UNKNOWN",
                        json_path=f"{p_path}.character_states[{c_idx}].character_id",
                        summary=f"Unknown character_id '{cid}' in panel '{pid}' character_states.",
                    )
                )
            if cid in seen_state_chars:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_DUPLICATE",
                        json_path=f"{p_path}.character_states[{c_idx}].character_id",
                        summary=f"Duplicate character_id '{cid}' in panel '{pid}' character_states.",
                    )
                )
            seen_state_chars.add(cid)

            if cstate["visible_in_panel"]:
                visible_chars.append(cid)
                if cstate["spatial_slot"] == "offscreen":
                    findings.append(
                        ValidationFinding(
                            code="ERR_SPATIAL_SLOT_CONFLICT",
                            json_path=f"{p_path}.character_states[{c_idx}].spatial_slot",
                            summary=f"Visible character '{cid}' in panel '{pid}' cannot have spatial_slot='offscreen'.",
                        )
                    )
            else:
                if cstate["spatial_slot"] != "offscreen":
                    findings.append(
                        ValidationFinding(
                            code="ERR_SPATIAL_SLOT_CONFLICT",
                            json_path=f"{p_path}.character_states[{c_idx}].spatial_slot",
                            summary=f"Hidden character '{cid}' in panel '{pid}' must have spatial_slot='offscreen'.",
                        )
                    )

        # Required characters from expected_panels
        for req_cid in exp_panel.get("required_character_ids", []):
            if req_cid not in visible_chars:
                findings.append(
                    ValidationFinding(
                        code="ERR_REQUIRED_CHARACTER_MISSING",
                        json_path=f"{p_path}.character_states",
                        summary=f"Required character '{req_cid}' is not visible in panel '{pid}'.",
                    )
                )

        # I2I prompts 1-to-1 match with visible characters
        prompt_chars: List[str] = []
        for pr_idx, pr in enumerate(panel["i2i_prompts"]):
            cid = pr["character_id"]
            if cid not in char_id_set:
                findings.append(
                    ValidationFinding(
                        code="ERR_CHARACTER_ID_UNKNOWN",
                        json_path=f"{p_path}.i2i_prompts[{pr_idx}].character_id",
                        summary=f"Unknown character_id '{cid}' in panel '{pid}' i2i_prompts.",
                    )
                )
            prompt_chars.append(cid)

        if len(prompt_chars) != len(set(prompt_chars)):
            findings.append(
                ValidationFinding(
                    code="ERR_I2I_CHARACTER_MISMATCH",
                    json_path=f"{p_path}.i2i_prompts",
                    summary=f"Duplicate character_id in i2i_prompts for panel '{pid}'.",
                )
            )

        if exp_panel.get("no_figures", False):
            if visible_chars or prompt_chars:
                findings.append(
                    ValidationFinding(
                        code="ERR_I2I_CHARACTER_MISMATCH",
                        json_path=f"{p_path}.i2i_prompts",
                        summary=f"Panel '{pid}' has no_figures=true but includes visible characters or i2i_prompts.",
                    )
                )
        elif set(visible_chars) != set(prompt_chars):
            missing_pr = sorted(set(visible_chars) - set(prompt_chars))
            extra_pr = sorted(set(prompt_chars) - set(visible_chars))
            findings.append(
                ValidationFinding(
                    code="ERR_I2I_CHARACTER_MISMATCH",
                    json_path=f"{p_path}.i2i_prompts",
                    summary=(
                        f"Panel '{pid}' i2i_prompts must match visible characters 1-to-1 "
                        f"(missing_prompts={missing_pr}, extra_prompts={extra_pr})."
                    ),
                )
            )

    # Check next_state characters are registered
    for idx, nchar in enumerate(output_data["next_state"]["characters"]):
        if nchar["character_id"] not in char_id_set:
            findings.append(
                ValidationFinding(
                    code="ERR_CHARACTER_ID_UNKNOWN",
                    json_path=f"$.next_state.characters[{idx}].character_id",
                    summary=f"Unknown character_id '{nchar['character_id']}' in next_state.",
                )
            )

    return findings


def _check_previs_constraints(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    previs_by_panel = {pv["panel_id"]: pv for pv in input_data.get("previs_assets", [])}

    for p_idx, panel in enumerate(output_data["panels"]):
        p_path = f"$.panels[{p_idx}]"
        pid = panel["panel_id"]
        binding = panel["previs_binding"]
        pv = previs_by_panel.get(pid)

        if pv is None:
            if binding["used"] or binding["previs_ref_ids"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_REF_MISSING",
                        json_path=f"{p_path}.previs_binding",
                        summary=f"Panel '{pid}' claims previs_binding.used=true without input previs_assets.",
                    )
                )
            continue

        expected_ref_ids = {a["ref_id"] for a in pv["assets"]}
        actual_ref_ids = set(binding["previs_ref_ids"])
        if not binding["used"]:
            findings.append(
                ValidationFinding(
                    code="ERR_PREVIS_REF_MISSING",
                    json_path=f"{p_path}.previs_binding.used",
                    summary=f"Panel '{pid}' has previs_assets in input but previs_binding.used is false.",
                )
            )
        if not expected_ref_ids.issubset(actual_ref_ids) or not actual_ref_ids.issubset(expected_ref_ids):
            findings.append(
                ValidationFinding(
                    code="ERR_PREVIS_REF_MISSING",
                    json_path=f"{p_path}.previs_binding.previs_ref_ids",
                    summary=(
                        f"Panel '{pid}' previs_ref_ids mismatch "
                        f"(expected={sorted(expected_ref_ids)}, actual={sorted(actual_ref_ids)})."
                    ),
                )
            )

        # Character lock check
        locked_chars = set(pv["locked_character_ids"])
        visible_chars = {c["character_id"] for c in panel["character_states"] if c["visible_in_panel"]}
        missing_locked = sorted(locked_chars - visible_chars)
        if missing_locked:
            findings.append(
                ValidationFinding(
                    code="ERR_PREVIS_CHARACTER_MISMATCH",
                    json_path=f"{p_path}.character_states",
                    summary=f"Panel '{pid}' drops previs locked characters: {missing_locked}.",
                )
            )
        if not pv.get("allow_additional_characters", False):
            added_chars = sorted(visible_chars - locked_chars)
            if added_chars:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_CHARACTER_MISMATCH",
                        json_path=f"{p_path}.character_states",
                        summary=f"Panel '{pid}' adds unauthorized characters not in previs: {added_chars}.",
                    )
                )

        if set(binding["character_ids_preserved"]) != locked_chars:
            findings.append(
                ValidationFinding(
                    code="ERR_PREVIS_CHARACTER_MISMATCH",
                    json_path=f"{p_path}.previs_binding.character_ids_preserved",
                    summary=(
                        f"Panel '{pid}' character_ids_preserved must equal locked_character_ids "
                        f"({sorted(locked_chars)})."
                    ),
                )
            )

        # Camera constraint check
        cam = pv["camera_constraint"]
        if cam["locked"]:
            if not binding["camera_preserved"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_CAMERA_VIOLATION",
                        json_path=f"{p_path}.previs_binding.camera_preserved",
                        summary=f"Panel '{pid}' camera is locked in previs but camera_preserved is false.",
                    )
                )
            direction = panel["direction"]
            if direction["shot_type"] not in cam["allowed_shot_types"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_CAMERA_VIOLATION",
                        json_path=f"{p_path}.direction.shot_type",
                        summary=(
                            f"Panel '{pid}' shot_type '{direction['shot_type']}' violates previs constraint "
                            f"{cam['allowed_shot_types']}."
                        ),
                    )
                )
            if direction["camera_angle"] not in cam["allowed_camera_angles"]:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_CAMERA_VIOLATION",
                        json_path=f"{p_path}.direction.camera_angle",
                        summary=(
                            f"Panel '{pid}' camera_angle '{direction['camera_angle']}' violates previs constraint "
                            f"{cam['allowed_camera_angles']}."
                        ),
                    )
                )

        # Spatial slots check
        expected_slots = pv.get("spatial_slots", {})
        state_by_char = {c["character_id"]: c for c in panel["character_states"]}
        for cid, exp_slot in expected_slots.items():
            cstate = state_by_char.get(cid)
            if cstate and cstate["spatial_slot"] != exp_slot:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_SLOT_VIOLATION",
                        json_path=f"{p_path}.character_states",
                        summary=(
                            f"Panel '{pid}' character '{cid}' spatial_slot '{cstate['spatial_slot']}' "
                            f"violates previs slot '{exp_slot}'."
                        ),
                    )
                )

        # Per-character previs reference check on i2i_prompts
        char_previs_ref = {
            a["character_id"]: a["ref_id"]
            for a in pv["assets"]
            if a["kind"] == "previs_3d_char" and a.get("character_id")
        }
        for pr_idx, pr in enumerate(panel["i2i_prompts"]):
            cid = pr["character_id"]
            expected_ref = char_previs_ref.get(cid)
            if expected_ref and pr["reference_previs_id"] != expected_ref:
                findings.append(
                    ValidationFinding(
                        code="ERR_PREVIS_REF_MISSING",
                        json_path=f"{p_path}.i2i_prompts[{pr_idx}].reference_previs_id",
                        summary=(
                            f"Panel '{pid}' character '{cid}' i2i prompt must bind reference_previs_id "
                            f"'{expected_ref}', got '{pr['reference_previs_id']}'."
                        ),
                    )
                )

    return findings


def _check_state_continuity(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    next_state = output_data["next_state"]
    panels = output_data["panels"]
    panel_id_set = {p["panel_id"] for p in panels}
    last_panel = panels[-1]

    if next_state["from_chunk_id"] != output_data["chunk_id"]:
        findings.append(
            ValidationFinding(
                code="ERR_STATE_CHAIN_BROKEN",
                json_path="$.next_state.from_chunk_id",
                summary=(
                    f"next_state.from_chunk_id '{next_state['from_chunk_id']}' "
                    f"must match chunk_id '{output_data['chunk_id']}'."
                ),
            )
        )

    if next_state["last_panel_id"] != last_panel["panel_id"]:
        findings.append(
            ValidationFinding(
                code="ERR_STATE_PANEL_SYNC",
                json_path="$.next_state.last_panel_id",
                summary=(
                    f"next_state.last_panel_id '{next_state['last_panel_id']}' "
                    f"must match final panel_id '{last_panel['panel_id']}'."
                ),
            )
        )

    next_by_char = {c["character_id"]: c for c in next_state["characters"]}
    if len(next_by_char) != len(next_state["characters"]):
        findings.append(
            ValidationFinding(
                code="ERR_CHARACTER_ID_DUPLICATE",
                json_path="$.next_state.characters",
                summary="Duplicate character_id in next_state.characters.",
            )
        )

    # Verify final panel states agree with next_state for characters present in final panel
    for cstate in last_panel["character_states"]:
        cid = cstate["character_id"]
        nchar = next_by_char.get(cid)
        if nchar is None:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHARACTER_MISSING",
                    json_path="$.next_state.characters",
                    summary=f"Character '{cid}' from final panel '{last_panel['panel_id']}' is missing in next_state.",
                )
            )
            continue
        if cstate["visible_in_panel"] and cstate["spatial_slot"] != nchar["position"]:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_PANEL_SYNC",
                    json_path="$.next_state.characters",
                    summary=(
                        f"Character '{cid}' position '{nchar['position']}' in next_state conflicts with "
                        f"final panel spatial_slot '{cstate['spatial_slot']}'."
                    ),
                )
            )
        if cstate["outfit_state"] != nchar["outfit_state"]:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_PANEL_SYNC",
                    json_path="$.next_state.characters",
                    summary=(
                        f"Character '{cid}' outfit_state in next_state conflicts with final panel "
                        f"'{last_panel['panel_id']}'."
                    ),
                )
            )

    # Validate transitions reference valid panels and characters
    char_id_set = {c["character_id"] for c in input_data["characters"]}
    transitions_index: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for t_idx, tr in enumerate(next_state.get("state_transitions", [])):
        if tr["character_id"] not in char_id_set:
            findings.append(
                ValidationFinding(
                    code="ERR_CHARACTER_ID_UNKNOWN",
                    json_path=f"$.next_state.state_transitions[{t_idx}].character_id",
                    summary=f"Transition references unknown character_id '{tr['character_id']}'.",
                )
            )
        if tr["panel_id"] not in panel_id_set:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHAIN_BROKEN",
                    json_path=f"$.next_state.state_transitions[{t_idx}].panel_id",
                    summary=f"Transition references panel_id '{tr['panel_id']}' not in current chunk.",
                )
            )
        transitions_index.setdefault((tr["character_id"], tr["field"]), []).append(tr)

    # Compare previous_state -> next_state continuity
    prev_state = input_data.get("previous_state")
    if prev_state is not None:
        prev_by_char = {c["character_id"]: c for c in prev_state["characters"]}
        for cid, pchar in prev_by_char.items():
            nchar = next_by_char.get(cid)
            if nchar is None:
                findings.append(
                    ValidationFinding(
                        code="ERR_STATE_CHARACTER_MISSING",
                        json_path="$.next_state.characters",
                        summary=f"Character '{cid}' carried in previous_state was dropped from next_state.",
                    )
                )
                continue
            for field in TRACKED_TRANSITION_FIELDS:
                prev_val = pchar.get(field, [] if field == "props_held" else "")
                next_val = nchar.get(field, [] if field == "props_held" else "")
                if prev_val != next_val:
                    recorded = transitions_index.get((cid, field), [])
                    if not recorded:
                        findings.append(
                            ValidationFinding(
                                code="ERR_STATE_UNEXPLAINED_JUMP",
                                json_path="$.next_state.state_transitions",
                                summary=(
                                    f"Character '{cid}' field '{field}' changed without a justified "
                                    f"state_transitions entry referencing a panel in this chunk."
                                ),
                            )
                        )
                    else:
                        # Check transition from_value / to_value consistency
                        prev_str = ", ".join(prev_val) if isinstance(prev_val, list) else str(prev_val)
                        next_str = ", ".join(next_val) if isinstance(next_val, list) else str(next_val)
                        if not any(t["from_value"] == prev_str and t["to_value"] == next_str for t in recorded):
                            findings.append(
                                ValidationFinding(
                                    code="ERR_STATE_CHAIN_BROKEN",
                                    json_path="$.next_state.state_transitions",
                                    summary=(
                                        f"Character '{cid}' field '{field}' transition entry does not match "
                                        f"previous_state -> next_state values."
                                    ),
                                )
                            )

    return findings


def _check_skill_rules(input_data: Dict[str, Any], output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    skill_ctx = input_data["skill_context"]

    if output_data["skill_version"] != skill_ctx["skill_version"]:
        findings.append(
            ValidationFinding(
                code="ERR_SKILL_VERSION_MISMATCH",
                json_path="$.skill_version",
                summary=(
                    f"Output skill_version '{output_data['skill_version']}' does not match "
                    f"input skill_context.skill_version '{skill_ctx['skill_version']}'."
                ),
            )
        )

    approved_ids = {r["rule_id"] for r in skill_ctx["approved_rules"]}
    blocked_ids = set(skill_ctx.get("blocked_rule_ids", []))

    for idx, rid in enumerate(output_data["applied_rule_ids"]):
        if rid in blocked_ids or rid not in approved_ids:
            findings.append(
                ValidationFinding(
                    code="ERR_UNAPPROVED_RULE_INJECTION",
                    json_path=f"$.applied_rule_ids[{idx}]",
                    summary=f"Rule ID '{rid}' is not in approved_rules (blocked or unapproved rule injection).",
                )
            )

    # Also scan serialized output text for leaked blocked_rule_ids
    if blocked_ids:
        serialized = json.dumps(output_data, ensure_ascii=False)
        for blocked in sorted(blocked_ids):
            if re.search(rf"\b{re.escape(blocked)}\b", serialized):
                findings.append(
                    ValidationFinding(
                        code="ERR_UNAPPROVED_RULE_INJECTION",
                        json_path="$",
                        summary=f"Blocked/unapproved rule ID '{blocked}' was referenced inside output payload.",
                    )
                )

    return findings


def _check_i2i_prompt_isolation(output_data: Dict[str, Any]) -> List[ValidationFinding]:
    findings: List[ValidationFinding] = []
    for p_idx, panel in enumerate(output_data["panels"]):
        for pr_idx, pr in enumerate(panel["i2i_prompts"]):
            text = pr["prompt_text"]
            for label, pattern in FORBIDDEN_I2I_PROMPT_PATTERNS:
                if pattern.search(text):
                    findings.append(
                        ValidationFinding(
                            code="ERR_I2I_PROMPT_CONTAMINATION",
                            json_path=f"$.panels[{p_idx}].i2i_prompts[{pr_idx}].prompt_text",
                            summary=(
                                f"Per-character I2I prompt for '{pr['character_id']}' contains forbidden "
                                f"non-foreground element ({label})."
                            ),
                        )
                    )
    return findings


def validate_pair(
    input_data: Dict[str, Any],
    output_source: Any,
    *,
    finish_reason: Optional[str] = None,
) -> ValidationResult:
    """Validate an input object and either parsed output dict or raw output text string."""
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

    findings.extend(validate_input_contract(input_data))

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

    out_validator = _load_validator(OUTPUT_SCHEMA_PATH)
    schema_errors = sorted(out_validator.iter_errors(output_data), key=lambda e: list(e.absolute_path))
    for err in schema_errors:
        findings.append(
            ValidationFinding(
                code="ERR_SCHEMA_OUTPUT_INVALID",
                json_path=_format_json_path(list(err.absolute_path)),
                summary=f"Output schema violation: {err.message}",
            )
        )

    # Proceed with structural cross-checks only when both input and output schemas passed.
    if not findings:
        findings.extend(_check_ids_and_panels(input_data, output_data))
        findings.extend(_check_previs_constraints(input_data, output_data))
        findings.extend(_check_state_continuity(input_data, output_data))
        findings.extend(_check_skill_rules(input_data, output_data))
        findings.extend(_check_i2i_prompt_isolation(output_data))

    return _finalize(findings, input_digest, output_digest)


def validate_chunk_sequence(chunk_pairs: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> ValidationResult:
    """Validate multiple sequential chunks and verify next_state -> previous_state exact handoff."""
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
        pair_res = validate_pair(inp, out)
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
        prev_out = chunk_pairs[idx][1]
        next_in = chunk_pairs[idx + 1][0]
        if not isinstance(prev_out, dict) or not isinstance(next_in, dict):
            continue
        emitted_next_state = prev_out.get("next_state")
        received_prev_state = next_in.get("previous_state")
        if received_prev_state is None:
            findings.append(
                ValidationFinding(
                    code="ERR_STATE_CHAIN_BROKEN",
                    json_path=f"$.chunks[{idx + 1}].previous_state",
                    summary=f"Chunk {idx + 1} previous_state is null; expected chunk {idx} next_state.",
                )
            )
            continue
        # Compare core state fields (state_transitions is optional on previous_state handoff)
        core_keys = ("from_chunk_id", "last_panel_id", "scene_time_marker", "spatial_layout", "characters", "open_tensions")
        for key in core_keys:
            if emitted_next_state.get(key) != received_prev_state.get(key):
                findings.append(
                    ValidationFinding(
                        code="ERR_STATE_CHAIN_BROKEN",
                        json_path=f"$.chunks[{idx + 1}].previous_state.{key}",
                        summary=(
                            f"Chunk handoff mismatch between chunk {idx} next_state.{key} and "
                            f"chunk {idx + 1} previous_state.{key}."
                        ),
                    )
                )

    return _finalize(findings, canonical_json_sha256(combined_in), canonical_json_sha256(combined_out))


def validate_qa_log_entry(entry: Dict[str, Any]) -> List[ValidationFinding]:
    """Validate one JSONL QA log record against qa_log_entry.schema.json."""
    validator = _load_validator(QA_LOG_SCHEMA_PATH)
    findings: List[ValidationFinding] = []
    for err in sorted(validator.iter_errors(entry), key=lambda e: list(e.absolute_path)):
        findings.append(
            ValidationFinding(
                code="ERR_QA_LOG_SCHEMA_INVALID",
                json_path=_format_json_path(list(err.absolute_path)),
                summary=f"QA log entry schema violation: {err.message}",
            )
        )
    return findings


def _finalize(findings: List[ValidationFinding], input_sha256: str, output_sha256: str) -> ValidationResult:
    error_codes: List[str] = []
    for f in findings:
        if f.severity == "error" and f.code not in error_codes:
            error_codes.append(f.code)
    passed = len(error_codes) == 0
    return ValidationResult(
        passed=passed,
        primary_error_code=error_codes[0] if error_codes else None,
        error_codes=error_codes,
        findings=findings,
        input_sha256=input_sha256,
        output_sha256=output_sha256,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic validator for Gemma 4 Manga Director contracts.")
    parser.add_argument("--input", required=True, type=Path, help="Path to Gemma 4 input JSON file.")
    parser.add_argument("--output", required=True, type=Path, help="Path to Gemma 4 output JSON or raw text file.")
    parser.add_argument("--raw", action="store_true", help="Treat --output as raw model text response.")
    parser.add_argument("--finish-reason", default=None, help="Optional API finish_reason (e.g. 'length').")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print structured JSON result.")
    args = parser.parse_args(argv)

    input_data = load_json(args.input)
    if args.raw or args.output.suffix != ".json":
        output_source: Any = args.output.read_text(encoding="utf-8")
    else:
        output_source = load_json(args.output)

    result = validate_pair(input_data, output_source, finish_reason=args.finish_reason)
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
