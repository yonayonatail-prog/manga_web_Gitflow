"""Antigravity bridge connecting MangaGitFlow, Sheets, and gemma4_module.

Responsibilities:
1. Extract only human-approved & enabled Skill rules from Sheets `3_Skill_Gemma4`
   (`approval_status == "Approved"` and `enabled == True`); block all others.
2. Convert MangaGitFlow `master` + `1_Queue` previs assets + persisted `next_state`
   into a schema-validated `gemma4_input.schema.json` payload.
3. Invoke Gemma 4 via either offline `MockGemma4DirectorClient` (zero GPU/network)
   or explicitly authorized `LiveGemma4DirectorClient` (OpenRouter Crusoe BF16 + ZDR).
4. Enforce Layer 1 deterministic validation (`validate_pair` + `validate_chunk_sequence`)
   and write sanitized QA JSONL logs before any Working Draft write.
5. Convert validated `gemma4_output` intermediate JSON into MangaGitFlow Working Draft
   mutations (`apply_gemma4_output_to_master`), preserving locked assets and global ID uniqueness.
6. Persist `next_state` per scene in `.manga/gemma4_state.json` without ever directly
   modifying `master/script.json` or `.manga/working-draft.json`.
"""
from __future__ import annotations

import abc
import base64
import copy
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from gemma4_module.scripts.gemma4_smoke import (
    DEFAULT_OUTPUT_SCHEMA_PATH,
    DEFAULT_SKILL_PATH,
    DEFAULT_V12_SKILL_PATH,
    format_approved_skill_rules_section,
)
from gemma4_module.scripts.openrouter_client import (
    DEFAULT_POLICY_PATH,
    GuardedOpenRouterClient,
    OpenRouterPolicyError,
    TokenUsage,
    load_policy,
)
from gemma4_module.scripts.qa_runner import (
    _extract_sensitive_data,
    assert_log_entry_sanitized,
    sanitize_evidence_summary,
)
from gemma4_module.scripts.validate_gemma4 import (
    ValidationResult,
    canonical_json_sha256,
    load_json,
    validate_chunk_sequence,
    validate_input_contract,
    validate_pair,
)
from gemma4_module.scripts.validate_gemma4_v12 import (
    BATON_OUTPUT_SCHEMA_PATH,
    validate_v12_chunk_sequence,
    validate_v12_pair,
)
from worker.gemma4_compiler import (
    CompilerContractError,
    build_baton_input_from_master,
    build_generation_contracts_for_panel,
    compile_v12_output_to_master,
    extract_v12_skill_context,
    is_layer_asset_locked,
)
from worker.sheets_client import (
    SKILL_APPROVED,
    collect_panel_character_previs,
    normalize_skill_row,
    parse_character_ids_csv,
    resolve_previs_mode,
)
from worker.state_store import atomic_write_json, read_json_file, utc_now_iso


VALID_SKILL_CATEGORIES = {"general", "dialogue", "camera", "acting", "composition", "prompt", "continuity"}
VALID_SHOT_TYPES = {
    "extreme_wide",
    "wide",
    "full",
    "medium_wide",
    "medium",
    "medium_close",
    "close_up",
    "extreme_close_up",
    "over_the_shoulder",
    "insert",
}
VALID_CAMERA_ANGLES = {
    "eye_level",
    "high_angle",
    "low_angle",
    "bird_eye",
    "worm_eye",
    "dutch_angle",
    "profile",
    "three_quarter",
}
VALID_BALLOON_SHAPES = {
    "ellipse",
    "thought",
    "cloud",
    "box",
    "rounded",
    "double_box",
    "jagged",
    "flash",
    "burst",
    "wavy",
    "dashed",
    "none",
}
SHOT_ALIAS_MAP = {
    "extreme_wide": "extreme_wide",
    "wide": "wide",
    "full": "full",
    "medium_wide": "medium_wide",
    "medium": "medium",
    "medium_close": "medium_close",
    "closeup": "close_up",
    "close_up": "close_up",
    "extreme_close_up": "extreme_close_up",
    "over_the_shoulder": "over_the_shoulder",
    "insert": "insert",
}


class Gemma4ContractError(RuntimeError):
    """Non-retryable contract or validation failure in Gemma 4 pipeline."""

    def __init__(self, message: str, *, error_codes: Optional[List[str]] = None):
        super().__init__(message)
        self.error_codes = error_codes or []
        self.retryable = False


def _sanitize_id(raw: str, fallback: str = "id_01") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "").strip())
    cleaned = cleaned[:80].strip("_")
    return cleaned or fallback


def _collect_all_master_ids(master: Dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for c in master.get("characters") or []:
        if c.get("id"):
            ids.add(str(c["id"]))
    for s in master.get("scenes") or []:
        if s.get("id"):
            ids.add(str(s["id"]))
    for sa in master.get("scene_assets") or []:
        if sa.get("id"):
            ids.add(str(sa["id"]))
    for page in master.get("pages") or []:
        if page.get("id"):
            ids.add(str(page["id"]))
        for panel in page.get("panels") or []:
            if panel.get("id"):
                ids.add(str(panel["id"]))
            for st in panel.get("screen_text") or []:
                if st.get("id"):
                    ids.add(str(st["id"]))
            for d in panel.get("dialogue") or []:
                if d.get("id"):
                    ids.add(str(d["id"]))
            for sfx in panel.get("sfx") or []:
                if sfx.get("id"):
                    ids.add(str(sfx["id"]))
    return ids


def _allocate_unique_id(preferred: str, used_ids: set[str], fallback_prefix: str) -> str:
    base = _sanitize_id(preferred, fallback=fallback_prefix)
    candidate = base
    suffix = 1
    while candidate in used_ids:
        tail = f"_{suffix}"
        candidate = f"{base[: 80 - len(tail)]}{tail}"
        suffix += 1
    used_ids.add(candidate)
    return candidate


class Gemma4StateStore:
    """Persistent chunk-to-chunk `next_state` store under `.manga/gemma4_state.json`."""

    def __init__(self, state_path: Path):
        self.state_path = Path(state_path)

    def _load(self) -> Dict[str, Any]:
        raw = read_json_file(self.state_path, {"schema_version": 1, "scenes": {}})
        if not isinstance(raw, dict):
            return {"schema_version": 1, "scenes": {}}
        if not isinstance(raw.get("scenes"), dict):
            raw["scenes"] = {}
        return raw

    def get_scene_record(self, scene_id: str) -> Optional[Dict[str, Any]]:
        data = self._load()
        rec = data["scenes"].get(scene_id)
        return copy.deepcopy(rec) if isinstance(rec, dict) else None

    def get_previous_state(self, scene_id: str) -> Optional[Any]:
        rec = self.get_scene_record(scene_id)
        if not rec:
            return None
        state = rec.get("next_state")
        if isinstance(state, dict):
            return copy.deepcopy(state)
        if isinstance(state, str) and state.strip():
            return state
        return None

    def get_canonical_excerpt(self, scene_id: str) -> Optional[Dict[str, Any]]:
        rec = self.get_scene_record(scene_id)
        if not rec:
            return None
        excerpt = rec.get("canonical_excerpt")
        return copy.deepcopy(excerpt) if isinstance(excerpt, dict) else None

    def save_scene_state(
        self,
        scene_id: str,
        *,
        chunk_id: str,
        next_state: Any,
        last_panel_id: Optional[str] = None,
        revision_id: Optional[str] = None,
        job_id: Optional[str] = None,
        state_source: str = "gemma4_output",
        canonical_excerpt: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        data = self._load()
        resolved_last_pid = last_panel_id
        if resolved_last_pid is None and isinstance(next_state, dict):
            resolved_last_pid = next_state.get("last_panel_id")
        record = {
            "scene_id": scene_id,
            "last_chunk_id": chunk_id,
            "last_panel_id": resolved_last_pid,
            "next_state": copy.deepcopy(next_state),
            "state_source": str(state_source or "gemma4_output"),
            "canonical_excerpt": copy.deepcopy(canonical_excerpt) if isinstance(canonical_excerpt, dict) else None,
            "revision_id": revision_id,
            "job_id": job_id,
            "updated_at": utc_now_iso(),
        }
        data["scenes"][scene_id] = record
        atomic_write_json(self.state_path, data)
        return copy.deepcopy(record)


def extract_narrative_panel_snapshot(
    master: Dict[str, Any],
    *,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Extract ONLY narrative/direction fields from master panels (ignoring pure layout/cosmetic fields)."""
    target_set = {str(p).strip() for p in (panel_ids or ()) if str(p).strip()}
    out: Dict[str, Dict[str, Any]] = {}
    for page in master.get("pages") or []:
        if not isinstance(page, dict):
            continue
        if scene_id and not target_set and str(page.get("scene_id") or "") != str(scene_id):
            continue
        for panel in page.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            pid = str(panel.get("id") or "").strip()
            if not pid:
                continue
            if target_set and pid not in target_set:
                continue
            vis = panel.get("visual") if isinstance(panel.get("visual"), dict) else {}
            bg = panel.get("background") if isinstance(panel.get("background"), dict) else {}
            dialogues = [
                {
                    "id": str(d.get("id") or ""),
                    "speaker": str(d.get("speaker") or ""),
                    "text": str(d.get("text") or ""),
                    "type": str(d.get("type") or ""),
                }
                for d in (panel.get("dialogue") or [])
                if isinstance(d, dict)
            ]
            out[pid] = {
                "id": pid,
                "no_figures": bool(panel.get("no_figures", False)),
                "direction": str(panel.get("direction") or ""),
                "direction_note": str(panel.get("direction_note") or ""),
                "direction_request": str(panel.get("direction_request") or ""),
                "character_ids": [str(c) for c in (panel.get("character_ids") or []) if str(c).strip()],
                "visual": {
                    "character": str(vis.get("character") or ""),
                    "shot": str(vis.get("shot") or ""),
                    "pose": str(vis.get("pose") or ""),
                    "expression": str(vis.get("expression") or ""),
                    "prompt": str(vis.get("prompt") or ""),
                },
                "background_prompt": str(bg.get("prompt") or ""),
                "layer_prompts": copy.deepcopy(panel.get("layer_prompts") or {}),
                "dialogue": dialogues,
            }
    return out


def classify_master_edit_scope(
    staged_narrative_snapshot: Optional[Dict[str, Dict[str, Any]]],
    approved_master: Dict[str, Any],
    *,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Classify whether PC edits touched narrative/direction fields vs layout/cosmetic fields only."""
    approved_snap = extract_narrative_panel_snapshot(
        approved_master, scene_id=scene_id, panel_ids=panel_ids
    )
    if not isinstance(staged_narrative_snapshot, dict) or not staged_narrative_snapshot:
        return {
            "narrative_changed": True,
            "changed_panel_ids": sorted(approved_snap.keys()),
            "changed_fields": ["snapshot_unavailable"],
        }

    changed_panels: List[str] = []
    changed_fields: List[str] = []
    all_pids = sorted(set(staged_narrative_snapshot.keys()) | set(approved_snap.keys()))
    for pid in all_pids:
        before = staged_narrative_snapshot.get(pid)
        after = approved_snap.get(pid)
        if before is None or after is None:
            changed_panels.append(pid)
            changed_fields.append(f"{pid}:panel_set_changed")
            continue
        panel_diff = False
        for key in sorted(set(before.keys()) | set(after.keys())):
            if before.get(key) != after.get(key):
                panel_diff = True
                changed_fields.append(f"{pid}.{key}")
        if panel_diff:
            changed_panels.append(pid)

    return {
        "narrative_changed": bool(changed_panels),
        "changed_panel_ids": changed_panels,
        "changed_fields": changed_fields,
    }


def extract_canonical_scene_excerpt(
    master: Dict[str, Any],
    *,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
    revision_id: Optional[str] = None,
    max_panels: int = 3,
) -> Dict[str, Any]:
    """Extract strictly factual panel records verbatim from committed canonical master (zero fabrication)."""
    target_set = {str(p).strip() for p in (panel_ids or ()) if str(p).strip()}
    matched: List[Dict[str, Any]] = []
    for page in master.get("pages") or []:
        if not isinstance(page, dict):
            continue
        if scene_id and not target_set and str(page.get("scene_id") or "") != str(scene_id):
            continue
        for panel in page.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            pid = str(panel.get("id") or "").strip()
            if not pid:
                continue
            if target_set and pid not in target_set:
                continue
            vis = panel.get("visual") if isinstance(panel.get("visual"), dict) else {}
            cids: List[str] = []
            for raw_cid in panel.get("character_ids") or []:
                c = str(raw_cid or "").strip()
                if c and c not in cids:
                    cids.append(c)
            vc = str(vis.get("character") or "").strip()
            if vc and vc not in cids and not panel.get("no_figures"):
                cids.append(vc)
            entry: Dict[str, Any] = {
                "panel_id": pid,
                "character_ids": cids,
            }
            direction = str(panel.get("direction") or "").strip()
            if direction:
                entry["direction"] = direction[:300]
            pose = str(vis.get("pose") or "").strip()
            if pose:
                entry["pose"] = pose[:200]
            expression = str(vis.get("expression") or "").strip()
            if expression:
                entry["expression"] = expression[:200]
            dialogues = [
                {"speaker": str(d.get("speaker") or "").strip(), "text": str(d.get("text") or "").strip()[:200]}
                for d in (panel.get("dialogue") or [])
                if isinstance(d, dict) and str(d.get("text") or "").strip()
            ]
            if dialogues:
                entry["dialogues"] = dialogues
            matched.append(entry)
    tail = matched[-max(1, int(max_panels)) :] if matched else []
    return {
        "scene_id": scene_id,
        "revision_id": revision_id,
        "last_panel_id": tail[-1]["panel_id"] if tail else None,
        "panels": tail,
    }


def format_canonical_excerpt_lines(excerpt: Dict[str, Any], *, max_lines: int = 3, max_chars: int = 500) -> str:
    """Format strictly verbatim lines from a canonical master excerpt without adding invented details."""
    lines: List[str] = []
    for p in (excerpt.get("panels") or [])[-max_lines:]:
        parts: List[str] = [str(p.get("panel_id") or "")]
        if p.get("character_ids"):
            parts.append("登場:" + ",".join(p["character_ids"]))
        if p.get("direction"):
            parts.append(p["direction"])
        if p.get("pose"):
            parts.append("ポーズ:" + p["pose"])
        if p.get("expression"):
            parts.append("表情:" + p["expression"])
        dlgs = p.get("dialogues") or []
        if dlgs:
            dlg_text = " / ".join(f"{d['speaker']}「{d['text']}」" for d in dlgs[:2])
            parts.append(dlg_text)
        line = " | ".join(part for part in parts if part).replace("\n", " ").strip()
        if line:
            lines.append(line[:160])
    joined = "\n".join(lines[:max_lines]).strip()
    return joined[:max_chars]


def reconcile_gemma4_state_after_human_edit(
    *,
    staged_narrative_snapshot: Optional[Dict[str, Dict[str, Any]]],
    approved_master: Dict[str, Any],
    staged_next_state: Any,
    edited_after_stage: bool,
    scene_id: str,
    panel_ids: Optional[Sequence[str]] = None,
    revision_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Reconcile persisted Gemma 4 `next_state` with zero fabrication when PC edited a pending draft.

    Contract:
    - Unedited draft -> persist `staged_next_state` as-is (`gemma4_output`).
    - PC edited layout/cosmetic fields ONLY -> preserve `staged_next_state` (`preserved_layout_only_edit`).
    - PC edited narrative/direction/dialogue/characters:
      - v1.2 (string summary): rebuild strictly verbatim <=3-line summary from committed canonical master
        (`rebuilt_from_master`). Never invents facts absent from `approved_master`.
      - v1.0 (structured `narrative_state` dict): NEVER fabricate `position` (`spatial_slot`),
        `outfit_state`, `props_held`, `gaze_target`, `emotion`, or `open_tensions`. Reset `next_state` to
        `None` (valid per `gemma4_input.schema.json`) and store verbatim `canonical_excerpt` from committed
        master (`canonical_master_only`) so the next chunk grounds itself strictly in canonical master.
    """
    excerpt = extract_canonical_scene_excerpt(
        approved_master, scene_id=scene_id, panel_ids=panel_ids, revision_id=revision_id
    )
    if not edited_after_stage:
        return {
            "next_state": copy.deepcopy(staged_next_state),
            "state_source": "gemma4_output",
            "narrative_changed": False,
            "changed_fields": [],
            "canonical_excerpt": excerpt,
        }

    scope = classify_master_edit_scope(
        staged_narrative_snapshot, approved_master, scene_id=scene_id, panel_ids=panel_ids
    )
    if not scope["narrative_changed"]:
        return {
            "next_state": copy.deepcopy(staged_next_state),
            "state_source": "preserved_layout_only_edit",
            "narrative_changed": False,
            "changed_fields": [],
            "canonical_excerpt": excerpt,
        }

    if isinstance(staged_next_state, str):
        factual_summary = format_canonical_excerpt_lines(excerpt, max_lines=3, max_chars=500)
        return {
            "next_state": factual_summary if factual_summary else None,
            "state_source": "rebuilt_from_master" if factual_summary else "canonical_master_only",
            "narrative_changed": True,
            "changed_fields": scope["changed_fields"],
            "canonical_excerpt": excerpt,
        }

    # Structured v1.0 narrative_state requires enum spatial_slot & non-empty outfit/gaze fields that do not
    # exist in canonical master. To guarantee zero fabrication, clear structured next_state to None and pass
    # verbatim canonical_excerpt as factual context on the next chunk.
    return {
        "next_state": None,
        "state_source": "canonical_master_only",
        "narrative_changed": True,
        "changed_fields": scope["changed_fields"],
        "canonical_excerpt": excerpt,
    }


def extract_skill_context(
    skill_rows: Sequence[Dict[str, Any]],
    *,
    skill_id: str = "gemma4_manga_director",
    skill_version: str = "1.0.0",
) -> Dict[str, Any]:
    """Filter Sheets `3_Skill_Gemma4` rows so ONLY Approved+enabled rules enter Gemma 4."""
    approved_rules: List[Dict[str, Any]] = []
    blocked_rule_ids: List[str] = []
    seen_approved: set[str] = set()
    seen_blocked: set[str] = set()

    for idx, raw_row in enumerate(skill_rows):
        if not isinstance(raw_row, dict):
            continue
        row = normalize_skill_row(raw_row)
        rid = _sanitize_id(str(row.get("rule_id") or f"skill_row_{idx + 1}"), fallback=f"skill_row_{idx + 1}")
        target = str(row.get("target_skill") or "Gemma4_Skill").strip()
        if target and target not in ("Gemma4_Skill", skill_id):
            continue

        status = str(row.get("approval_status") or "").strip()
        enabled = bool(row.get("enabled", False))
        body = str(row.get("rule_body") or "").strip()

        if status == SKILL_APPROVED and enabled and body:
            if rid in seen_approved:
                continue
            seen_approved.add(rid)
            cat_raw = str(row.get("category") or "general").strip().lower()
            category = cat_raw if cat_raw in VALID_SKILL_CATEGORIES else "general"
            added_date = str(row.get("added_date") or "").strip()
            rule_obj: Dict[str, Any] = {
                "rule_id": rid,
                "category": category,
                "rule_body": body[:1000],
                "approval_status": "Approved",
                "enabled": True,
                "target_skill": target or "Gemma4_Skill",
            }
            if re.match(r"^\d{4}-\d{2}-\d{2}$", added_date):
                rule_obj["added_date"] = added_date
            approved_rules.append(rule_obj)
        else:
            if rid not in seen_blocked and rid not in seen_approved:
                seen_blocked.add(rid)
                blocked_rule_ids.append(rid)

    return {
        "skill_id": skill_id,
        "skill_version": skill_version,
        "approved_rules": approved_rules,
        "blocked_rule_ids": blocked_rule_ids,
    }


def _find_panels_for_scene(
    master: Dict[str, Any],
    *,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, Any], List[Tuple[Dict[str, Any], Dict[str, Any]]]]:
    scenes_by_id = {str(s.get("id")): s for s in (master.get("scenes") or []) if s.get("id")}
    target_set = set(panel_ids) if panel_ids else None
    matched: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    resolved_scene_id = scene_id

    for page in master.get("pages") or []:
        page_scene_id = str(page.get("scene_id") or "")
        for panel in page.get("panels") or []:
            pid = str(panel.get("id") or "")
            if target_set is not None:
                if pid not in target_set:
                    continue
                if resolved_scene_id is None:
                    resolved_scene_id = page_scene_id
                elif resolved_scene_id != page_scene_id:
                    raise Gemma4ContractError(
                        f"Panels span multiple scenes ({resolved_scene_id} vs {page_scene_id}); "
                        "process one scene per Gemma 4 chunk.",
                        error_codes=["ERR_SCENE_ID_MISMATCH"],
                    )
                matched.append((page, panel))
            else:
                if resolved_scene_id is None:
                    resolved_scene_id = page_scene_id
                if page_scene_id == resolved_scene_id:
                    matched.append((page, panel))

    if not resolved_scene_id or resolved_scene_id not in scenes_by_id:
        raise Gemma4ContractError(
            f"Target scene_id '{resolved_scene_id}' not found in master.scenes.",
            error_codes=["ERR_SCENE_ID_MISMATCH"],
        )
    if not matched:
        raise Gemma4ContractError(
            f"No target panels found for scene_id='{resolved_scene_id}' (panel_ids={panel_ids}).",
            error_codes=["ERR_PANEL_ID_MISMATCH"],
        )
    if target_set is not None:
        found_ids = {str(p["id"]) for _, p in matched}
        missing = sorted(target_set - found_ids)
        if missing:
            raise Gemma4ContractError(
                f"Target panel_ids not found in master: {missing}",
                error_codes=["ERR_PANEL_ID_MISMATCH"],
            )

    return scenes_by_id[resolved_scene_id], matched


def build_gemma4_input_from_master(
    *,
    master: Dict[str, Any],
    request_id: str,
    chunk_id: str,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
    skill_rows: Sequence[Dict[str, Any]] = (),
    previous_state: Optional[Dict[str, Any]] = None,
    previs_assets: Optional[List[Dict[str, Any]]] = None,
    beat_summary: Optional[str] = None,
    direction_intent: Optional[str] = None,
    setting: Optional[str] = None,
    direction_requests: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Build and validate a `gemma4_input.schema.json` payload from MangaGitFlow master."""
    scene_obj, page_panel_pairs = _find_panels_for_scene(master, scene_id=scene_id, panel_ids=panel_ids)
    resolved_scene_id = str(scene_obj["id"])
    scene_dir = str(scene_obj.get("direction") or scene_obj.get("name") or "シーン進行").strip()

    characters_out: List[Dict[str, Any]] = []
    for ch in master.get("characters") or []:
        cid = str(ch["id"])
        cname = str(ch.get("name") or cid)
        cprompt = str(ch.get("prompt") or cname).strip()
        characters_out.append(
            {
                "character_id": cid,
                "display_name": cname[:80],
                "appearance_fixed_tags": cprompt[:1000],
                "outfit_default": cprompt[:500],
                "personality": f"{cname}のキャラクター設定に従う",
            }
        )

    expected_panels: List[Dict[str, Any]] = []
    for idx, (_, panel) in enumerate(page_panel_pairs, start=1):
        pid = str(panel["id"])
        no_figures = bool(panel.get("no_figures", False))
        req_chars: List[str] = []
        if not no_figures:
            def _add_req(raw_cid: Any) -> None:
                val = str(raw_cid or "").strip()
                if val and val not in req_chars:
                    req_chars.append(val)

            for raw_cid in panel.get("character_ids") or []:
                _add_req(raw_cid)
            _add_req((panel.get("visual") or {}).get("character"))
            for layer in panel.get("layers") or []:
                if layer.get("type") == "character" and layer.get("character_id"):
                    _add_req(layer["character_id"])
            for ref in panel.get("reference_assets") or []:
                if isinstance(ref, dict) and ref.get("enabled", True) is not False and ref.get("character_id"):
                    _add_req(ref["character_id"])
        p_dir = str(panel.get("direction") or "").strip() or f"Panel {pid} beat"
        p_note = str(panel.get("direction_note") or "").strip()
        if p_note and not p_note.startswith("[Gemma4]") and p_note not in p_dir:
            beat_hint = f"{p_dir} | {p_note}"
        else:
            beat_hint = p_dir
        exp_entry: Dict[str, Any] = {
            "panel_id": pid,
            "order": idx,
            "beat_hint": beat_hint[:500],
            "no_figures": no_figures,
            "required_character_ids": req_chars,
        }
        dir_req = str((direction_requests or {}).get(pid) or panel.get("direction_request") or "").strip()
        if dir_req:
            exp_entry["direction_request"] = dir_req[:2000]
        expected_panels.append(exp_entry)

    input_payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "request_id": _sanitize_id(request_id, "req_001"),
        "scene_skeleton": {
            "scene_id": resolved_scene_id,
            "chunk_id": _sanitize_id(chunk_id, "chunk_01"),
            "setting": (setting or str(scene_obj.get("name") or scene_dir))[:1000],
            "beat_summary": (beat_summary or scene_dir)[:2000],
            "direction_intent": (direction_intent or scene_dir)[:2000],
            "visual_style_anchor": str((master.get("style") or {}).get("visual") or "monochrome manga")[:1000],
            "expected_panels": expected_panels,
        },
        "characters": characters_out,
        "previs_assets": copy.deepcopy(previs_assets or []),
        "previous_state": copy.deepcopy(previous_state),
        "skill_context": extract_skill_context(skill_rows),
    }

    findings = validate_input_contract(input_payload)
    if findings:
        codes = [f.code for f in findings]
        detail = "; ".join(f"{f.json_path}: {f.summary}" for f in findings)
        raise Gemma4ContractError(f"Generated gemma4_input failed contract validation: {detail}", error_codes=codes)

    return input_payload


def build_previs_assets_from_queue_rows(
    *,
    queue_rows: Sequence[Dict[str, Any]],
    panel_ids: Sequence[str],
    download_image: Callable[[str], bytes],
    queue_char_rows: Sequence[Dict[str, Any]] = (),
) -> Tuple[List[Dict[str, Any]], Dict[str, bytes]]:
    """Build `previs_assets` contract entries and collect raw PNG bytes from 1_Queue + 1_Queue_Characters."""
    row_by_panel = {str(r.get("panel_id") or "").strip(): r for r in queue_rows}
    chars_by_panel: Dict[str, List[Dict[str, Any]]] = {}
    for cr in queue_char_rows or ():
        if isinstance(cr, dict):
            pid_key = str(cr.get("panel_id") or "").strip()
            if pid_key:
                chars_by_panel.setdefault(pid_key, []).append(cr)

    previs_entries: List[Dict[str, Any]] = []
    image_bytes_by_ref: Dict[str, bytes] = {}

    for pid in panel_ids:
        row = row_by_panel.get(pid)
        if not row:
            continue
        panel_char_rows = chars_by_panel.get(pid, [])
        assets: List[Dict[str, Any]] = []
        locked_chars: List[str] = []
        mode = resolve_previs_mode(row, char_rows=panel_char_rows)

        previs_all = str(row.get("previs_all") or "").strip()
        if previs_all:
            raw = download_image(previs_all)
            ref_id = _sanitize_id(f"ref_{pid}_all")
            image_bytes_by_ref[ref_id] = raw
            assets.append(
                {
                    "ref_id": ref_id,
                    "kind": "previs_3d_all",
                    "character_id": None,
                    "image_ref": previs_all.replace("\\", "/"),
                    "sha256": __import__("hashlib").sha256(raw).hexdigest(),
                    "note": (
                        "PRIMARY COMPOSITION AUTHORITY (構図の正・最優先参照): "
                        "相対位置・前後重なり・視線の流れ・距離感・カメラはこの全体プリビズを基準とし、"
                        "個別プリビズで上書きしないこと。"
                    ),
                }
            )

        for entry_i, entry in enumerate(collect_panel_character_previs(row, panel_char_rows), start=1):
            rel = str(entry.get("previs_image") or "").strip()
            cid = str(entry.get("character_id") or "").strip()
            cname = str(entry.get("character_name") or cid).strip()
            if not rel:
                continue
            raw = download_image(rel)
            ref_id = _sanitize_id(f"ref_{pid}_{cid or f'char_{entry_i}'}")
            image_bytes_by_ref[ref_id] = raw
            if cid and cid not in locked_chars:
                locked_chars.append(cid)
            char_note = (
                f"AUXILIARY CHARACTER POSE ({cname or cid}・補助情報): 個別ポーズ・造形補助のみ参照。配置・視線・カメラは previs_3d_all を最優先。"
                if previs_all
                else f"CHARACTER POSE ({cname or cid}・単独コマ個別プリビズ): 個別ポーズ・カメラ参照。"
            )
            assets.append(
                {
                    "ref_id": ref_id,
                    "kind": "previs_3d_char",
                    "character_id": cid or None,
                    "image_ref": rel.replace("\\", "/"),
                    "sha256": __import__("hashlib").sha256(raw).hexdigest(),
                    "note": char_note,
                }
            )

        if assets:
            for cid in parse_character_ids_csv(row.get("character_ids")):
                if cid not in locked_chars:
                    locked_chars.append(cid)
            for entry in collect_panel_character_previs(row, panel_char_rows):
                cid = str(entry.get("character_id") or "").strip()
                if cid and cid not in locked_chars:
                    locked_chars.append(cid)
            comp_note = (
                "【最優先参照: previs_3d_all（構図の正）】集合コマでは全体プリビズを構図・相対位置・前後関係・視線・距離感の正とし、"
                "previs_3d_char は補助情報としてのみ参照する。"
                if (previs_all or mode == "group")
                else "Sheets 1_Queue プリビズ指定のカメラ・登場人物を維持"
            )
            entry: Dict[str, Any] = {
                "panel_id": pid,
                "assets": assets,
                "locked_character_ids": locked_chars,
                "allow_additional_characters": False,
                "camera_constraint": {
                    "locked": True,
                    "allowed_shot_types": ["wide", "full", "medium_wide", "medium"],
                    "allowed_camera_angles": ["eye_level", "high_angle", "low_angle", "three_quarter"],
                    "composition_note": comp_note,
                },
            }
            if mode in ("none", "single", "group"):
                entry["previs_mode"] = mode
            previs_entries.append(entry)

    return previs_entries, image_bytes_by_ref


class Gemma4DirectorClient(abc.ABC):
    """Abstract client for Gemma 4 structured script/direction/I2I prompt generation."""

    @abc.abstractmethod
    def generate_chunk(
        self,
        input_payload: Dict[str, Any],
        *,
        previs_image_bytes: Optional[Dict[str, bytes]] = None,
    ) -> Dict[str, Any]:
        """Return {'raw_text', 'finish_reason', 'model', 'provider', 'token_usage', 'estimated_cost_usd'}."""


class MockGemma4DirectorClient(Gemma4DirectorClient):
    """Deterministic offline Gemma 4 simulator requiring no GPU, network, or OpenRouter key."""

    def __init__(self, *, response_override: Optional[Callable[[Dict[str, Any]], str]] = None):
        self.response_override = response_override
        self.calls: List[Dict[str, Any]] = []

    def generate_chunk(
        self,
        input_payload: Dict[str, Any],
        *,
        previs_image_bytes: Optional[Dict[str, bytes]] = None,
    ) -> Dict[str, Any]:
        self.calls.append(
            {
                "request_id": input_payload.get("request_id"),
                "scene_id": (input_payload.get("scene_skeleton") or {}).get("scene_id"),
                "chunk_id": (input_payload.get("scene_skeleton") or {}).get("chunk_id"),
                "previs_ref_count": len(previs_image_bytes or {}),
            }
        )
        if self.response_override is not None:
            raw_text = self.response_override(input_payload)
        else:
            raw_text = json.dumps(self._synthesize_valid_output(input_payload), ensure_ascii=False)
        return {
            "raw_text": raw_text,
            "finish_reason": "stop",
            "model": "google/gemma-4-31b-it",
            "provider": "mock",
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "estimated_cost_usd": 0.0,
        }

    def _synthesize_valid_output(self, inp: Dict[str, Any]) -> Dict[str, Any]:
        skel = inp["scene_skeleton"]
        chars = inp["characters"]
        char_by_id = {c["character_id"]: c for c in chars}
        previs_by_panel = {pv["panel_id"]: pv for pv in inp.get("previs_assets", [])}
        prev_state = inp.get("previous_state")
        prev_chars = {c["character_id"]: c for c in (prev_state or {}).get("characters", [])}

        applied_rules = [r["rule_id"] for r in inp["skill_context"]["approved_rules"]]
        panels_out: List[Dict[str, Any]] = []
        last_panel_char_slots: Dict[str, Dict[str, Any]] = {}

        for exp in sorted(skel["expected_panels"], key=lambda p: p["order"]):
            pid = exp["panel_id"]
            pv = previs_by_panel.get(pid)
            no_figures = bool(exp.get("no_figures", False))

            if pv is not None:
                has_all = any(a.get("kind") == "previs_3d_all" for a in pv["assets"])
                obs = (
                    f"Mock Vision check prioritized previs_3d_all as primary composition across {len(pv['assets'])} previs asset(s)."
                    if has_all
                    else f"Mock Vision check bound {len(pv['assets'])} previs asset(s)."
                )
                previs_binding = {
                    "used": True,
                    "previs_ref_ids": [a["ref_id"] for a in pv["assets"]],
                    "camera_preserved": bool(pv["camera_constraint"]["locked"]),
                    "character_ids_preserved": list(pv["locked_character_ids"]),
                    "vision_observation": obs,
                }
                shot_type = pv["camera_constraint"]["allowed_shot_types"][0]
                cam_angle = pv["camera_constraint"]["allowed_camera_angles"][0]
                char_ref_map = {
                    a["character_id"]: a["ref_id"]
                    for a in pv["assets"]
                    if a["kind"] == "previs_3d_char" and a.get("character_id")
                }
                visible_ids = list(pv["locked_character_ids"]) if not no_figures else []
                slot_overrides = pv.get("spatial_slots") or {}
            else:
                previs_binding = {
                    "used": False,
                    "previs_ref_ids": [],
                    "camera_preserved": False,
                    "character_ids_preserved": [],
                }
                shot_type = "medium"
                cam_angle = "eye_level"
                char_ref_map = {}
                visible_ids = (
                    list(exp.get("required_character_ids") or [chars[0]["character_id"]])
                    if not no_figures
                    else []
                )
                slot_overrides = {}

            char_states: List[Dict[str, Any]] = []
            i2i_prompts: List[Dict[str, Any]] = []
            for c_idx, cid in enumerate(visible_ids):
                cinfo = char_by_id[cid]
                prev_c = prev_chars.get(cid)
                slot = slot_overrides.get(cid) or (prev_c["position"] if prev_c else ("foreground_center" if c_idx == 0 else "midground_right"))
                if slot == "offscreen":
                    slot = "midground_center"
                outfit = prev_c["outfit_state"] if prev_c else cinfo["outfit_default"]
                posture = prev_c["posture"] if prev_c else "自然体で立つ"
                gaze = prev_c["gaze_target"] if prev_c else "camera"
                char_states.append(
                    {
                        "character_id": cid,
                        "visible_in_panel": True,
                        "action": f"{cinfo['display_name']}が「{exp['beat_hint'][:60]}」に応じた演技をする",
                        "posture": posture,
                        "expression": "緊張を帯びた微細な表情",
                        "gaze_target": gaze,
                        "internal_psychology": f"{exp['beat_hint'][:80]}に対する内面の駆け引き",
                        "outfit_state": outfit,
                        "spatial_slot": slot,
                    }
                )
                i2i_prompts.append(
                    {
                        "character_id": cid,
                        "prompt_text": (
                            f"monochrome Japanese manga lineart, sharp G-pen ink, subtle screentone, "
                            f"solo {cinfo['appearance_fixed_tags']}, tense subtle expression, "
                            f"isolated single character on pure plain white background"
                        )[:1500],
                        "negative_prompt": "speech bubble, text, watermark, panel border, comic frame, background scenery, multiple characters",
                        "pose_anchor": posture,
                        "expression_anchor": "緊張した視線と口元",
                        "reference_previs_id": char_ref_map.get(cid),
                        "isolation_constraints": {
                            "no_dialogue": True,
                            "no_balloons": True,
                            "no_background": True,
                            "no_panel_border": True,
                            "single_character_foreground": True,
                        },
                    }
                )
                last_panel_char_slots[cid] = {
                    "position": slot,
                    "posture": posture,
                    "outfit_state": outfit,
                    "gaze_target": gaze,
                }

            dialogues: List[Dict[str, Any]] = []
            if visible_ids:
                dialogues.append(
                    {
                        "dialogue_id": _sanitize_id(f"dlg_{pid}_1"),
                        "speaker_id": visible_ids[0],
                        "kind": "thought",
                        "text": f"……（{exp['beat_hint'][:28]}）",
                        "balloon_hint": "thought",
                    }
                )

            dir_req_hint = str(exp.get("direction_request") or "").strip()
            framing = f"{exp['beat_hint'][:160]} / {dir_req_hint[:120]}" if dir_req_hint else f"{exp['beat_hint'][:200]}"
            staging = f"{skel['direction_intent'][:160]} / {dir_req_hint[:120]}" if dir_req_hint else f"{skel['direction_intent'][:200]}"
            panels_out.append(
                {
                    "panel_id": pid,
                    "order": exp["order"],
                    "previs_binding": previs_binding,
                    "dialogues": dialogues,
                    "sfx": [],
                    "character_states": char_states,
                    "direction": {
                        "shot_type": shot_type,
                        "camera_angle": cam_angle,
                        "framing_notes": framing,
                        "eye_line_flow": "人物間の緊張した視線交錯",
                        "staging_intent": staging,
                        "lighting_mood": "シャープなモノクロコントラスト",
                        "background_direction": f"{skel['setting'][:200]}（背景レイヤー専用）",
                        "panel_pacing_role": "beat",
                    },
                    "i2i_prompts": i2i_prompts,
                }
            )

        # Build continuous next_state preserving carried characters and explaining transitions
        next_chars: List[Dict[str, Any]] = []
        transitions: List[Dict[str, Any]] = []
        last_pid = panels_out[-1]["panel_id"]

        seen_next: set[str] = set()
        for cid, prev_c in prev_chars.items():
            seen_next.add(cid)
            final_c = last_panel_char_slots.get(cid)
            pos = final_c["position"] if final_c else prev_c["position"]
            posture = final_c["posture"] if final_c else prev_c["posture"]
            outfit = final_c["outfit_state"] if final_c else prev_c["outfit_state"]
            gaze = final_c["gaze_target"] if final_c else prev_c["gaze_target"]
            props = list(prev_c.get("props_held", []))
            if pos != prev_c["position"]:
                transitions.append(
                    {
                        "character_id": cid,
                        "field": "position",
                        "from_value": prev_c["position"],
                        "to_value": pos,
                        "panel_id": last_pid,
                        "reason": "チャンク内コマ配置の更新による位置遷移",
                    }
                )
            next_chars.append(
                {
                    "character_id": cid,
                    "position": pos,
                    "posture": posture,
                    "outfit_state": outfit,
                    "emotion": prev_c["emotion"],
                    "gaze_target": gaze,
                    "props_held": props,
                }
            )

        for cid, final_c in last_panel_char_slots.items():
            if cid in seen_next:
                continue
            seen_next.add(cid)
            next_chars.append(
                {
                    "character_id": cid,
                    "position": final_c["position"],
                    "posture": final_c["posture"],
                    "outfit_state": final_c["outfit_state"],
                    "emotion": "緊張状態",
                    "gaze_target": final_c["gaze_target"],
                    "props_held": [],
                }
            )

        if not next_chars:
            first_c = chars[0]
            next_chars.append(
                {
                    "character_id": first_c["character_id"],
                    "position": "offscreen",
                    "posture": "シーン外待機",
                    "outfit_state": first_c["outfit_default"],
                    "emotion": "静観",
                    "gaze_target": "scene",
                    "props_held": [],
                }
            )

        return {
            "schema_version": "1.0.0",
            "skill_version": inp["skill_context"]["skill_version"],
            "chunk_id": skel["chunk_id"],
            "scene_id": skel["scene_id"],
            "applied_rule_ids": applied_rules,
            "panels": panels_out,
            "next_state": {
                "from_chunk_id": skel["chunk_id"],
                "last_panel_id": last_pid,
                "scene_time_marker": skel.get("time_and_weather") or skel["setting"][:80],
                "spatial_layout": skel["setting"][:400],
                "characters": next_chars,
                "open_tensions": list((prev_state or {}).get("open_tensions") or [skel["direction_intent"][:200]]),
                "state_transitions": transitions,
            },
        }


class LiveGemma4DirectorClient(Gemma4DirectorClient):
    """Guarded OpenRouter client calling Gemma 4 (`google/gemma-4-31b-it` / Crusoe BF16 + ZDR)."""

    def __init__(
        self,
        *,
        policy_path: Path = DEFAULT_POLICY_PATH,
        skill_path: Path = DEFAULT_SKILL_PATH,
        output_schema_path: Path = DEFAULT_OUTPUT_SCHEMA_PATH,
        allow_live_api: bool = False,
        env: Optional[Dict[str, str]] = None,
        client_override: Optional[GuardedOpenRouterClient] = None,
    ):
        self.policy = load_policy(policy_path)
        self.skill_text = skill_path.read_text(encoding="utf-8")
        self.output_schema_text = output_schema_path.read_text(encoding="utf-8")
        self.client = client_override or GuardedOpenRouterClient(
            self.policy, allow_live_api_flag=allow_live_api, env=env
        )

    def generate_chunk(
        self,
        input_payload: Dict[str, Any],
        *,
        previs_image_bytes: Optional[Dict[str, bytes]] = None,
    ) -> Dict[str, Any]:
        gen_spec = self.policy["models"]["generator"]
        system_prompt = (
            self.skill_text.strip()
            + "\n\n## 出力JSON Schema（厳守・純粋JSONのみ出力）\n"
            + self.output_schema_text.strip()
        )
        user_text = (
            "以下の入力契約JSONに従い、gemma4_output.schema.json (v1.0.0) に厳密準拠した"
            "純粋なJSONオブジェクト1つのみを出力してください（コードフェンスや解説文は禁止）。\n\n"
            + json.dumps(input_payload, ensure_ascii=False, indent=2)
        )

        if previs_image_bytes:
            content_blocks: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
            ordered_attachments: List[Tuple[str, str]] = []
            seen_refs: set[str] = set()
            for pv in input_payload.get("previs_assets") or []:
                pid = str(pv.get("panel_id") or "")
                assets = pv.get("assets") or []
                has_all = any(a.get("kind") == "previs_3d_all" for a in assets)
                sorted_assets = sorted(
                    assets,
                    key=lambda a: (0 if a.get("kind") == "previs_3d_all" else (1 if a.get("kind") in ("rough_sketch", "line_guide") else 2)),
                )
                for asset in sorted_assets:
                    rid = str(asset.get("ref_id") or "")
                    if not rid or rid not in previs_image_bytes or rid in seen_refs:
                        continue
                    seen_refs.add(rid)
                    kind = str(asset.get("kind") or "")
                    cid = str(asset.get("character_id") or "")
                    char_tag = f" char={cid}" if cid else ""
                    if kind == "previs_3d_all":
                        label = (
                            f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind} "
                            "priority=PRIMARY_COMPOSITION_AUTHORITY (構図の正・最優先参照)]"
                        )
                    elif has_all:
                        label = (
                            f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind}{char_tag} "
                            "priority=AUXILIARY_CHARACTER_INFO (補助情報: 配置・重なり・視線・カメラはprevis_3d_all優先)]"
                        )
                    else:
                        label = f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind}{char_tag} priority=CHARACTER_PREVIS]"
                    ordered_attachments.append((rid, label))
            for rid in previs_image_bytes:
                if rid not in seen_refs:
                    seen_refs.add(rid)
                    ordered_attachments.append((rid, f"[Previs Attachment ref_id={rid}]"))

            for rid, label in ordered_attachments:
                b64 = base64.b64encode(previs_image_bytes[rid]).decode("ascii")
                content_blocks.append({"type": "text", "text": label})
                content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
            user_content: Any = content_blocks
        else:
            user_content = user_text

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        resp = self.client.chat_completion(model_spec=gen_spec, messages=messages, response_format_json=True)
        return {
            "raw_text": resp.content,
            "finish_reason": resp.finish_reason or "stop",
            "model": resp.model,
            "provider": resp.provider,
            "token_usage": resp.token_usage.to_dict(),
            "estimated_cost_usd": resp.estimated_cost_usd,
        }


def apply_gemma4_output_to_master(
    master: Dict[str, Any],
    gemma4_output: Dict[str, Any],
) -> Dict[str, Any]:
    """Translate validated Gemma 4 intermediate JSON into MangaGitFlow master updates.

    Guarantees:
    - Does not mutate caller's `master` in place (returns a copy).
    - Keeps all IDs globally unique across `master` (satisfies `shared/model.mjs` `validateMaster`).
    - Preserves `panel.asset` whenever `panel.asset.locked` is True.
    - Maps `dialogue.speaker` to a valid registered character ID (fallback for narration).
    - Separates character foreground prompts (`panel.visual` / `layers`) from `background_direction`.
    """
    next_master = copy.deepcopy(master)
    used_ids = _collect_all_master_ids(next_master)
    char_ids = [str(c["id"]) for c in (next_master.get("characters") or []) if c.get("id")]
    fallback_speaker = char_ids[0] if char_ids else "narrator"

    panel_index: Dict[str, Dict[str, Any]] = {}
    for page in next_master.get("pages") or []:
        for panel in page.get("panels") or []:
            if panel.get("id"):
                panel_index[str(panel["id"])] = panel

    for p_plan in gemma4_output.get("panels") or []:
        pid = str(p_plan["panel_id"])
        panel = panel_index.get(pid)
        if panel is None:
            raise Gemma4ContractError(
                f"gemma4_output references panel_id '{pid}' which does not exist in master.",
                error_codes=["ERR_PANEL_ID_MISMATCH"],
            )

        # Free previously used dialogue/sfx IDs inside this panel before replacing them
        for old_d in panel.get("dialogue") or []:
            if old_d.get("id"):
                used_ids.discard(str(old_d["id"]))
        for old_s in panel.get("sfx") or []:
            if old_s.get("id"):
                used_ids.discard(str(old_s["id"]))

        direction_obj = p_plan["direction"]
        panel["direction"] = f"{direction_obj['staging_intent']} ({direction_obj['framing_notes']})"[:1000]
        existing_note = str(panel.get("direction_note") or "").strip()
        gemma4_note = (
            f"[Gemma4] eye_line={direction_obj['eye_line_flow']} | "
            f"lighting={direction_obj['lighting_mood']} | "
            f"bg={direction_obj['background_direction']}"
        )[:2000]
        if not existing_note or existing_note.startswith("[Gemma4]"):
            panel["direction_note"] = gemma4_note

        # Preserve existing balloon positions when dialogue_id matches, otherwise place neatly
        old_balloons = {str(d.get("id")): d.get("balloon") for d in (panel.get("dialogue") or []) if d.get("id")}
        new_dialogue: List[Dict[str, Any]] = []
        for idx, dlg in enumerate((p_plan.get("dialogues") or [])[:10]):
            did = _allocate_unique_id(str(dlg["dialogue_id"]), used_ids, f"d_{pid}_{idx + 1}")
            speaker = dlg.get("speaker_id")
            if not speaker or speaker not in char_ids:
                speaker = (panel.get("visual") or {}).get("character") or fallback_speaker
                if speaker not in char_ids:
                    speaker = fallback_speaker
            kind = dlg["kind"]
            mgf_type = "thought" if kind == "monologue" else kind
            shape = dlg.get("balloon_hint") or ("thought" if mgf_type == "thought" else "ellipse")
            if shape not in VALID_BALLOON_SHAPES:
                shape = "ellipse"
            balloon = copy.deepcopy(old_balloons.get(str(dlg["dialogue_id"]))) or {
                "x": round(min(0.75, 0.08 + idx * 0.22), 3),
                "y": round(min(0.7, 0.06 + idx * 0.14), 3),
                "w": 0.24,
                "h": 0.22,
                "shape": shape,
            }
            balloon["shape"] = shape
            d_entry: Dict[str, Any] = {
                "id": did,
                "speaker": speaker,
                "text": str(dlg["text"])[:2000],
                "direction": "vertical",
                "type": mgf_type,
                "balloon": balloon,
            }
            if dlg.get("delivery_tone"):
                d_entry["direction_note"] = str(dlg["delivery_tone"])[:2000]
            new_dialogue.append(d_entry)
        panel["dialogue"] = new_dialogue

        # SFX mapping
        new_sfx: List[Dict[str, Any]] = []
        for idx, s in enumerate((p_plan.get("sfx") or [])[:20]):
            sid = _allocate_unique_id(str(s["sfx_id"]), used_ids, f"sfx_{pid}_{idx + 1}")
            new_sfx.append(
                {
                    "id": sid,
                    "text": str(s["text"])[:200],
                    "image": None,
                    "x": round(min(0.75, 0.1 + idx * 0.15), 3),
                    "y": round(min(0.75, 0.55 + idx * 0.08), 3),
                    "w": 0.22,
                    "h": 0.14,
                    "rotation": -8,
                    "font_family": "rock",
                }
            )
        if new_sfx:
            panel["sfx"] = new_sfx

        # Visual & foreground character layers (never overwrite locked panel.asset; respect no_figures)
        i2i_list = p_plan.get("i2i_prompts") or []
        if not panel.get("no_figures") and i2i_list:
            primary_i2i = i2i_list[0]
            existing_visual = copy.deepcopy(panel.get("visual") or {})
            shot_str = SHOT_ALIAS_MAP.get(direction_obj["shot_type"], direction_obj["shot_type"])
            existing_visual.update(
                {
                    "character": primary_i2i["character_id"],
                    "shot": shot_str,
                    "pose": primary_i2i["pose_anchor"],
                    "expression": primary_i2i["expression_anchor"],
                    "prompt": primary_i2i["prompt_text"],
                    "seed": int(existing_visual.get("seed", 1001)),
                    "model": str(existing_visual.get("model") or "workflow_default"),
                    "width": int(existing_visual.get("width", 768)),
                    "height": int(existing_visual.get("height", 1024)),
                }
            )
            panel["visual"] = existing_visual

            # Preserve background layer and any locked character layers while syncing character layers
            existing_layers = copy.deepcopy(panel.get("layers") or [])
            bg_layers = [l for l in existing_layers if l.get("type") == "background"]
            if not bg_layers:
                bg_transform = copy.deepcopy((panel.get("background") or {}).get("transform") or {"x": 0, "y": 0, "scale": 1, "flip": False, "z": 0})
                bg_layers = [{"id": "background", "type": "background", "transform": bg_transform, "clip": "panel"}]

            existing_char_by_cid = {
                str(l.get("character_id")): l for l in existing_layers if l.get("type") == "character" and l.get("character_id")
            }
            new_char_layers: List[Dict[str, Any]] = []
            for idx, i2i in enumerate(i2i_list):
                cid = i2i["character_id"]
                prev_layer = existing_char_by_cid.get(cid)
                if prev_layer is not None:
                    layer_obj = copy.deepcopy(prev_layer)
                else:
                    layer_obj = {
                        "id": f"char_{cid}" if idx > 0 else "character_primary",
                        "type": "character",
                        "character_id": cid,
                        "source": "primary" if idx == 0 else "manual",
                        "asset": None,
                        "transform": {
                            "x": round(max(-1.0, min(1.0, 0.25 + idx * 0.25)), 3),
                            "y": 0.0,
                            "scale": 1.0,
                            "flip": False,
                            "z": idx + 1,
                        },
                        "clip": "panel",
                        "locked": False,
                        "asset_locked": False,
                    }
                # Ensure layer IDs stay unique within panel
                if idx == 0:
                    layer_obj["source"] = "primary"
                layer_obj["pose_assets"] = {
                    "gemma4_prompt_sha256": canonical_json_sha256(i2i["prompt_text"]),
                    "reference_previs_id": i2i.get("reference_previs_id"),
                }
                new_char_layers.append(layer_obj)

            seen_cids = {str(l.get("character_id")) for l in new_char_layers if l.get("character_id")}
            for ex_layer in existing_layers:
                if (
                    isinstance(ex_layer, dict)
                    and is_layer_asset_locked(panel, ex_layer)
                    and str(ex_layer.get("character_id") or "") not in seen_cids
                ):
                    preserved = copy.deepcopy(ex_layer)
                    preserved["asset_locked"] = True
                    new_char_layers.append(preserved)

            # Deduplicate layer IDs within panel
            seen_layer_ids: set[str] = set()
            final_layers: List[Dict[str, Any]] = []
            for l in [*bg_layers, *new_char_layers]:
                lid = _sanitize_id(str(l.get("id") or "layer"), "layer")
                base_lid = lid
                cnt = 1
                while lid in seen_layer_ids:
                    lid = f"{base_lid[:75]}_{cnt}"
                    cnt += 1
                seen_layer_ids.add(lid)
                l["id"] = lid
                final_layers.append(l)
            panel["layers"] = final_layers

    return next_master


def _write_sanitized_qa_log(
    *,
    log_path: Path,
    request_id: str,
    input_payload: Dict[str, Any],
    raw_output_text: str,
    validation: ValidationResult,
    gen_result: Dict[str, Any],
    mode: str,
) -> Dict[str, Any]:
    try:
        parsed_out: Any = json.loads(raw_output_text) if validation.passed else raw_output_text
    except Exception:
        parsed_out = raw_output_text

    sensitive_snippets, dialogue_texts = _extract_sensitive_data(input_payload, parsed_out)
    evidence = [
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
        for f in validation.findings
    ]
    model_id = str(gen_result.get("model") or "google/gemma-4-31b-it")
    provider = str(gen_result.get("provider") or "mock")
    usage = gen_result.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    cost_amt = float(gen_result.get("estimated_cost_usd") or 0.0)
    pricing_source = (
        "mock_zero_cost (in=$0/1M, out=$0/1M)"
        if mode == "mock"
        else f"openrouter_policy:{model_id} (in=$0.14/1M, out=$0.40/1M)"
    )

    entry = {
        "test_id": _sanitize_id(f"worker_{request_id}"),
        "timestamp": utc_now_iso(),
        "model": model_id,
        "provider": provider,
        "qa_model": None,
        "execution_mode": mode,
        "skill_version": input_payload["skill_context"]["skill_version"],
        "schema_version": input_payload["schema_version"],
        "pass_fail": "PASS" if validation.passed else "FAIL",
        "error_code": validation.primary_error_code,
        "error_codes": validation.error_codes,
        "evidence": evidence,
        "token_usage": {
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)),
        },
        "estimated_cost": {
            "currency": "USD",
            "amount": round(cost_amt, 6),
            "pricing_source": pricing_source[:120],
        },
        "layer_summary": {
            "layer1_status": "PASS" if validation.passed else "FAIL",
            "layer2_status": "SKIPPED",
            "layer2_advisory_only": True,
        },
        "artifact_refs": {
            "input_ref_id": f"worker_request:{request_id}:input",
            "input_sha256": validation.input_sha256,
            "output_ref_id": f"worker_request:{request_id}:output",
            "output_sha256": validation.output_sha256,
        },
    }
    assert_log_entry_sanitized(
        entry,
        forbidden_snippets=sensitive_snippets,
        dialogue_texts=dialogue_texts,
    )

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as fp:
        fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def run_gemma4_chunk_pipeline(
    *,
    master: Dict[str, Any],
    request_id: str,
    chunk_id: str,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
    skill_rows: Sequence[Dict[str, Any]] = (),
    previs_assets: Optional[List[Dict[str, Any]]] = None,
    previs_image_bytes: Optional[Dict[str, bytes]] = None,
    gemma4_state_store: Optional[Gemma4StateStore] = None,
    director_client: Optional[Gemma4DirectorClient] = None,
    qa_log_path: Optional[Path] = None,
    beat_summary: Optional[str] = None,
    direction_intent: Optional[str] = None,
    setting: Optional[str] = None,
    direction_requests: Optional[Dict[str, str]] = None,
    previous_input_output: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build input -> invoke Gemma 4 -> validate Layer 1 -> log QA -> prepare Working Draft mutator."""
    scene_obj, page_panel_pairs = _find_panels_for_scene(master, scene_id=scene_id, panel_ids=panel_ids)
    resolved_scene_id = str(scene_obj["id"])
    resolved_panel_ids = [str(p["id"]) for _, p in page_panel_pairs]

    previous_state = (
        gemma4_state_store.get_previous_state(resolved_scene_id) if gemma4_state_store is not None else None
    )
    effective_beat_summary = beat_summary
    if previous_state is None and gemma4_state_store is not None:
        canonical_excerpt = gemma4_state_store.get_canonical_excerpt(resolved_scene_id)
        if canonical_excerpt and canonical_excerpt.get("panels"):
            excerpt_text = format_canonical_excerpt_lines(canonical_excerpt, max_lines=3, max_chars=500)
            if excerpt_text:
                rev_tag = canonical_excerpt.get("revision_id") or "latest"
                prefix = f"[直前確定正本 rev={rev_tag}]\n{excerpt_text}"
                base_summary = str(effective_beat_summary or scene_obj.get("direction") or scene_obj.get("name") or "").strip()
                effective_beat_summary = (f"{base_summary}\n{prefix}" if base_summary else prefix)[:2000]

    input_payload = build_gemma4_input_from_master(
        master=master,
        request_id=request_id,
        chunk_id=chunk_id,
        scene_id=resolved_scene_id,
        panel_ids=resolved_panel_ids,
        skill_rows=skill_rows,
        previous_state=previous_state,
        previs_assets=previs_assets,
        beat_summary=effective_beat_summary,
        direction_intent=direction_intent,
        setting=setting,
        direction_requests=direction_requests,
    )

    client = director_client or MockGemma4DirectorClient()
    mode = "mock" if isinstance(client, MockGemma4DirectorClient) else "live_api"
    try:
        gen_result = client.generate_chunk(input_payload, previs_image_bytes=previs_image_bytes)
    except OpenRouterPolicyError as exc:
        raise Gemma4ContractError(f"[{exc.error_code}] {exc}", error_codes=[exc.error_code]) from exc

    raw_text = str(gen_result.get("raw_text") or "")
    finish_reason = gen_result.get("finish_reason")
    validation = validate_pair(input_payload, raw_text, finish_reason=finish_reason)

    parsed_output: Optional[Dict[str, Any]] = None
    if validation.passed:
        parsed_output = json.loads(raw_text)
        if previous_input_output is not None:
            seq_val = validate_chunk_sequence([previous_input_output, (input_payload, parsed_output)])
            if not seq_val.passed:
                validation = seq_val

    if qa_log_path is not None:
        _write_sanitized_qa_log(
            log_path=qa_log_path,
            request_id=request_id,
            input_payload=input_payload,
            raw_output_text=raw_text,
            validation=validation,
            gen_result=gen_result,
            mode=mode,
        )

    if not validation.passed or parsed_output is None:
        detail = "; ".join(f"{f.code}@{f.json_path}: {f.summary}" for f in validation.findings)
        raise Gemma4ContractError(
            f"Gemma 4 output failed deterministic validation ({validation.primary_error_code}): {detail}",
            error_codes=validation.error_codes,
        )

    return {
        "scene_id": resolved_scene_id,
        "chunk_id": chunk_id,
        "panel_ids": resolved_panel_ids,
        "input_payload": input_payload,
        "gemma4_output": parsed_output,
        "next_state": parsed_output["next_state"],
        "validation": validation.to_dict(),
        "gen_meta": {
            "model": gen_result.get("model"),
            "provider": gen_result.get("provider"),
            "token_usage": gen_result.get("token_usage"),
            "estimated_cost_usd": gen_result.get("estimated_cost_usd"),
        },
    }


class MockGemma4V12DirectorClient(Gemma4DirectorClient):
    """Deterministic offline Gemma 4 v1.2 simulator (BATON_HANDOFF -> lightweight compiler JSON)."""

    def __init__(self, *, response_override: Optional[Callable[[Dict[str, Any]], str]] = None):
        self.response_override = response_override
        self.calls: List[Dict[str, Any]] = []

    def generate_chunk(
        self,
        input_payload: Dict[str, Any],
        *,
        previs_image_bytes: Optional[Dict[str, bytes]] = None,
    ) -> Dict[str, Any]:
        self.calls.append(
            {
                "baton_id": input_payload.get("baton_id"),
                "page_ids": [tp.get("page_id") for tp in (input_payload.get("target_pages") or [])],
                "previs_ref_count": len(previs_image_bytes or {}),
            }
        )
        if self.response_override is not None:
            raw_text = self.response_override(input_payload)
        else:
            raw_text = json.dumps(self._synthesize_v12_output(input_payload), ensure_ascii=False)
        return {
            "raw_text": raw_text,
            "finish_reason": "stop",
            "model": "google/gemma-4-31b-it",
            "provider": "mock",
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "estimated_cost_usd": 0.0,
        }

    def _synthesize_v12_output(self, inp: Dict[str, Any]) -> Dict[str, Any]:
        chars = inp["characters"]
        char_by_id = {c["character_id"]: c for c in chars}
        previs_by_panel = {pv["panel_id"]: pv for pv in (inp.get("previs_assets") or [])}
        shift = inp.get("style_mode_shift")
        default_line = (
            shift.get("default_line_style")
            if isinstance(shift, dict) and shift.get("default_line_style") in ("normal", "detailed")
            else "normal"
        )

        pages_out: List[Dict[str, Any]] = []
        last_panel_summary = ""

        for tp in inp["target_pages"]:
            pg_id = tp["page_id"]
            sc_id = tp["scene_id"]
            layout_id = tp["layout_id"]
            panel_count = int(tp["panel_count"])
            spec_panels = tp.get("panels") or []

            panels_out: List[Dict[str, Any]] = []
            for p_idx in range(panel_count):
                sp = spec_panels[p_idx] if p_idx < len(spec_panels) else {}
                pid = str(sp.get("panel_id") or f"p_{pg_id}_{p_idx + 1:02d}")
                pv = previs_by_panel.get(pid)
                no_figures = bool(sp.get("no_figures", False))

                locked_cids: List[str] = []
                for cid in (sp.get("locked_character_ids") or []):
                    if cid not in locked_cids:
                        locked_cids.append(cid)
                for cid in ((sp.get("color_mapping") or {}).values()):
                    if cid not in locked_cids:
                        locked_cids.append(cid)
                if pv is not None:
                    for cid in (pv.get("locked_character_ids") or []):
                        if cid not in locked_cids:
                            locked_cids.append(cid)
                    for cid in ((pv.get("color_mapping") or {}).values()):
                        if cid not in locked_cids:
                            locked_cids.append(cid)
                if not locked_cids and not no_figures:
                    locked_cids = [chars[0]["character_id"]]

                has_previs = pv is not None or bool(sp.get("requires_previs", False))
                staging_mode = str(sp.get("staging_mode") or ("pose_first" if has_previs else "direction_first"))
                requires_previs = True if (staging_mode == "pose_first" or pv is not None) else bool(sp.get("requires_previs", False))

                if "coupling_mode" in sp:
                    coupling_mode = str(sp["coupling_mode"])
                elif len(locked_cids) >= 2 and staging_mode == "pose_first":
                    coupling_mode = "coupled"
                else:
                    coupling_mode = "separated"

                if "previs_scope" in sp:
                    raw_scope = str(sp["previs_scope"])
                    previs_scope = "single" if raw_scope == "solo" else raw_scope
                elif not requires_previs:
                    previs_scope = "none"
                elif len(locked_cids) >= 2:
                    previs_scope = "group"
                else:
                    previs_scope = "single"

                interaction_type = str(sp.get("interaction_type") or ("intimacy" if coupling_mode == "coupled" else "dialogue"))
                line_style = str(sp.get("line_style") or ("detailed" if p_idx == panel_count - 1 else default_line))

                dir_hint = str(sp.get("direction_request") or sp.get("direction_hint") or "感情の機微と視線の交錯を描く").strip()
                panel_obj: Dict[str, Any] = {
                    "id": pid,
                    "staging_mode": staging_mode,
                    "coupling_mode": coupling_mode,
                    "previs_scope": previs_scope,
                    "interaction_type": interaction_type,
                    "direction": dir_hint,
                    "direction_note": f"{staging_mode}/{coupling_mode}モードで視線と呼吸の間合いを演出",
                    "requires_previs": requires_previs,
                    "line_style": line_style,
                    "background": {
                        "type": "night" if line_style == "detailed" else "white",
                        "prompt": "dimly lit interior room, subtle indirect lamp light, no people, no text"
                        if line_style == "detailed"
                        else "",
                    },
                    "dialogue": [],
                    "sfx": [],
                }

                if not no_figures:
                    main_cid = locked_cids[0]
                    main_tags = char_by_id[main_cid]["appearance_fixed_tags"]
                    if coupling_mode == "coupled" and len(locked_cids) >= 2:
                        other_cid = locked_cids[1]
                        other_tags = char_by_id[other_cid]["appearance_fixed_tags"]
                        vis_prompt = (
                            f"Two figures in close contact: {main_tags} leaning over {other_tags}, "
                            "weight shifted forward, gripping collar gently, tense intimacy, "
                            "white background, clean cutout, no text, no balloons, no panel borders"
                        )
                    else:
                        vis_prompt = (
                            f"Japanese manga character {main_tags}, tense subtle gaze, natural posture, "
                            "white background, clean cutout, no text, no balloons, no panel borders"
                        )
                    panel_obj["visual"] = {
                        "character": main_cid,
                        "shot": "close_up" if line_style == "detailed" else "medium",
                        "pose": "leaning forward closely" if coupling_mode == "coupled" else "standing with restrained tension",
                        "expression": "half-closed eyes, subtle flush, guarded breath",
                        "prompt": vis_prompt[:1100],
                    }
                    layer_prompts: Dict[str, str] = {}
                    for cid in locked_cids:
                        ctags = char_by_id[cid]["appearance_fixed_tags"]
                        style_tok = "detailed monochrome manga lineart" if line_style == "detailed" else "clean monochrome manga lineart"
                        layer_prompts[cid] = (
                            f"Solo character {ctags}, restrained expression, {style_tok}, "
                            "white background, clean cutout, no text, no balloons, no panel borders"
                        )[:1100]
                    panel_obj["layer_prompts"] = layer_prompts

                    panel_obj["dialogue"].append(
                        {
                            "speaker": main_cid,
                            "text": "……ねえ、今の間だけは見落とさないで",
                            "type": "speech" if p_idx % 2 == 0 else "thought",
                            "balloon_shape": "wavy" if p_idx % 2 == 0 else "thought",
                        }
                    )
                    if line_style == "detailed":
                        panel_obj["sfx"].append(
                            {"text": "スッ…", "strength": "soft", "font_family": "gothic"}
                        )
                else:
                    panel_obj["no_figures"] = True

                panels_out.append(panel_obj)
                last_panel_summary = f"最終コマ {pid}: {staging_mode}/{coupling_mode} / 緊張を保ったまま次チャンクへ接続"

            pages_out.append(
                {
                    "id": pg_id,
                    "scene_id": sc_id,
                    "layout_id": layout_id,
                    "panels": panels_out,
                }
            )

        out: Dict[str, Any] = {
            "baton_id": inp["baton_id"],
            "insert_after_page_id": inp.get("insert_after_page_id"),
            "pages": pages_out,
        }
        if inp.get("inherit_state_required"):
            out["next_state"] = last_panel_summary or "体勢・服装を維持し、二人の距離を詰めた状態で次チャンクへ接続"
        return out


class LiveGemma4V12DirectorClient(Gemma4DirectorClient):
    """Guarded OpenRouter client calling Gemma 4 (`google/gemma-4-31b-it` / Crusoe BF16 + ZDR) for v1.2 Baton."""

    def __init__(
        self,
        *,
        policy_path: Path = DEFAULT_POLICY_PATH,
        skill_path: Path = DEFAULT_V12_SKILL_PATH,
        output_schema_path: Path = BATON_OUTPUT_SCHEMA_PATH,
        allow_live_api: bool = False,
        env: Optional[Dict[str, str]] = None,
        client_override: Optional[GuardedOpenRouterClient] = None,
    ):
        self.policy = load_policy(policy_path)
        self.skill_text = skill_path.read_text(encoding="utf-8")
        self.output_schema_text = output_schema_path.read_text(encoding="utf-8")
        self.client = client_override or GuardedOpenRouterClient(
            self.policy, allow_live_api_flag=allow_live_api, env=env
        )

    def generate_chunk(
        self,
        input_payload: Dict[str, Any],
        *,
        previs_image_bytes: Optional[Dict[str, bytes]] = None,
    ) -> Dict[str, Any]:
        gen_spec = self.policy["models"]["generator"]
        dynamic_rules = format_approved_skill_rules_section(input_payload)
        parts = [self.skill_text.strip()]
        if dynamic_rules:
            parts.append(dynamic_rules)
        parts.append("## 出力JSON Schema（厳守・純粋JSONのみ出力）\n" + self.output_schema_text.strip())
        system_prompt = "\n\n".join(parts)

        user_text = (
            "以下のBATON_HANDOFF入力JSONに従い、gemma4_baton_output.schema.json (v1.2) に厳密準拠した"
            "純粋なJSONオブジェクト1つのみを出力してください（コードフェンスや解説文は禁止）。\n\n"
            + json.dumps(input_payload, ensure_ascii=False, indent=2)
        )

        if previs_image_bytes:
            content_blocks: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
            ordered_attachments: List[Tuple[str, str]] = []
            seen_refs: set[str] = set()
            for pv in input_payload.get("previs_assets") or []:
                pid = str(pv.get("panel_id") or "")
                cmap = pv.get("color_mapping") or {}
                cmap_note = f" color_mapping={json.dumps(cmap, ensure_ascii=False)}" if cmap else ""
                assets = pv.get("assets") or []
                has_all = any(a.get("kind") == "previs_3d_all" for a in assets)
                sorted_assets = sorted(
                    assets,
                    key=lambda a: (0 if a.get("kind") == "previs_3d_all" else (1 if a.get("kind") in ("merged_ref", "rough_sketch", "line_guide") else 2)),
                )
                for asset in sorted_assets:
                    rid = str(asset.get("ref_id") or "")
                    if not rid or rid not in previs_image_bytes or rid in seen_refs:
                        continue
                    seen_refs.add(rid)
                    kind = str(asset.get("kind") or "")
                    cid = str(asset.get("character_id") or "")
                    char_tag = f" char={cid}" if cid else ""
                    if kind == "previs_3d_all":
                        label = (
                            f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind}{cmap_note} "
                            "priority=PRIMARY_COMPOSITION_AUTHORITY (構図の正・最優先参照)]"
                        )
                    elif has_all:
                        label = (
                            f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind}{char_tag} "
                            "priority=AUXILIARY_CHARACTER_INFO (補助情報: 配置・重なり・視線・カメラはprevis_3d_all優先)]"
                        )
                    else:
                        label = f"[Previs Attachment ref_id={rid} panel_id={pid} kind={kind}{char_tag}{cmap_note} priority=CHARACTER_PREVIS]"
                    ordered_attachments.append((rid, label))
            for rid in previs_image_bytes:
                if rid not in seen_refs:
                    seen_refs.add(rid)
                    ordered_attachments.append((rid, f"[Previs Attachment ref_id={rid}]"))

            for rid, label in ordered_attachments:
                b64 = base64.b64encode(previs_image_bytes[rid]).decode("ascii")
                content_blocks.append({"type": "text", "text": label})
                content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
            user_content: Any = content_blocks
        else:
            user_content = user_text

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        resp = self.client.chat_completion(model_spec=gen_spec, messages=messages, response_format_json=True)
        return {
            "raw_text": resp.content,
            "finish_reason": resp.finish_reason or "stop",
            "model": resp.model,
            "provider": resp.provider,
            "token_usage": resp.token_usage.to_dict(),
            "estimated_cost_usd": resp.estimated_cost_usd,
        }


def run_gemma4_v12_chunk_pipeline(
    *,
    master: Dict[str, Any],
    request_id: str,
    baton_id: str,
    baton_handoff: Optional[Dict[str, Any]] = None,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
    skill_rows: Sequence[Dict[str, Any]] = (),
    queue_rows: Optional[Sequence[Dict[str, Any]]] = None,
    previs_assets: Optional[List[Dict[str, Any]]] = None,
    previs_image_bytes: Optional[Dict[str, bytes]] = None,
    gemma4_state_store: Optional[Gemma4StateStore] = None,
    director_client: Optional[Gemma4DirectorClient] = None,
    qa_log_path: Optional[Path] = None,
    previous_input_output: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build v1.2 BATON_HANDOFF input -> invoke Gemma 4 -> validate Layer 1 -> log QA -> return validated output."""
    resolved_scene_id = scene_id
    if not resolved_scene_id and isinstance(baton_handoff, dict):
        tps = baton_handoff.get("target_pages") or []
        if tps:
            resolved_scene_id = str(tps[0].get("scene_id") or "").strip() or None
    if not resolved_scene_id:
        scene_obj, _ = _find_panels_for_scene(master, scene_id=scene_id, panel_ids=panel_ids)
        resolved_scene_id = str(scene_obj["id"])

    previous_state = (
        gemma4_state_store.get_previous_state(resolved_scene_id) if gemma4_state_store is not None else None
    )

    try:
        input_payload = build_baton_input_from_master(
            master=master,
            baton_id=baton_id,
            skill_rows=skill_rows,
            baton_handoff=baton_handoff,
            scene_id=resolved_scene_id,
            panel_ids=panel_ids,
            previous_state=previous_state,
            previs_assets=previs_assets,
            queue_rows=queue_rows,
        )
    except CompilerContractError as exc:
        raise Gemma4ContractError(str(exc), error_codes=exc.error_codes) from exc

    client = director_client or MockGemma4V12DirectorClient()
    mode = "mock" if isinstance(client, (MockGemma4DirectorClient, MockGemma4V12DirectorClient)) else "live_api"
    try:
        gen_result = client.generate_chunk(input_payload, previs_image_bytes=previs_image_bytes)
    except OpenRouterPolicyError as exc:
        raise Gemma4ContractError(f"[{exc.error_code}] {exc}", error_codes=[exc.error_code]) from exc

    raw_text = str(gen_result.get("raw_text") or "")
    finish_reason = gen_result.get("finish_reason")
    validation = validate_v12_pair(input_payload, raw_text, finish_reason=finish_reason)

    parsed_output: Optional[Dict[str, Any]] = None
    if validation.passed:
        parsed_output = json.loads(raw_text)
        if previous_input_output is not None:
            seq_val = validate_v12_chunk_sequence([previous_input_output, (input_payload, parsed_output)])
            if not seq_val.passed:
                validation = seq_val

    if qa_log_path is not None:
        _write_sanitized_qa_log(
            log_path=qa_log_path,
            request_id=request_id,
            input_payload=input_payload,
            raw_output_text=raw_text,
            validation=validation,
            gen_result=gen_result,
            mode=mode,
        )

    if not validation.passed or parsed_output is None:
        detail = "; ".join(f"{f.code}@{f.json_path}: {f.summary}" for f in validation.findings)
        raise Gemma4ContractError(
            f"Gemma 4 v1.2 output failed deterministic validation ({validation.primary_error_code}): {detail}",
            error_codes=validation.error_codes,
        )

    out_panel_ids = [
        str(p["id"])
        for pg in (parsed_output.get("pages") or [])
        for p in (pg.get("panels") or [])
        if p.get("id")
    ]

    return {
        "contract_version": "1.2.0",
        "scene_id": resolved_scene_id,
        "baton_id": input_payload["baton_id"],
        "chunk_id": input_payload["baton_id"],
        "panel_ids": out_panel_ids,
        "input_payload": input_payload,
        "gemma4_output": parsed_output,
        "next_state": parsed_output.get("next_state"),
        "validation": validation.to_dict(),
        "gen_meta": {
            "model": gen_result.get("model"),
            "provider": gen_result.get("provider"),
            "token_usage": gen_result.get("token_usage"),
            "estimated_cost_usd": gen_result.get("estimated_cost_usd"),
        },
    }
