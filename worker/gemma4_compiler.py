"""Python Compiler for Gemma 4 v1.2 Lightweight Baton Output -> MangaGitFlow Master (schema 1.1).

Implements Section 3 auto-completion mapping rules:
- line_style ("normal" -> 1.2, "detailed" -> 0.85) -> panel.line
- panel.segment -> {"target": "person", "invert": false, "feather": 1.2}
- panel.layout -> slot + rect from page.layout_id presets + defaults (x=0.5, y=0.0, scale=1.5, flip=false)
- panel.visual -> deterministic seed, model="workflow_default", width=768, height=1024
- panel.asset -> preserved if locked, else {"source": "generated", "locked": false, "file": null}
- panel.layers[] -> background + character entries from layer_prompts (preserving locked layers)
- panel.reference_assets[] & panel.pose_control -> coupled (previs_all/merged_ref) vs separated (previs_char)
- panel.dialogue[] -> p004_01_d01 IDs, direction="vertical", auto balloon + tail placement
- panel.sfx[] -> p004_01_sfx01 IDs, font_size from strength (soft:26, medium:34, impact:44), auto coords
- page.composition -> omitted (layout_id only)
- pages integration -> updates existing pages in place or inserts right after `insert_after_page_id`
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from worker.sheets_client import SKILL_APPROVED, normalize_skill_row


# Must stay identical to shared/model.mjs LAYOUTS
LAYOUT_SLOTS: Dict[str, List[Dict[str, float]]] = {
    "3step_emphasis": [
        {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.27},
        {"x": 0.0, "y": 0.285, "w": 1.0, "h": 0.27},
        {"x": 0.0, "y": 0.57, "w": 1.0, "h": 0.43},
    ],
    "3_vertical_focus": [
        {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.323},
        {"x": 0.0, "y": 0.338, "w": 1.0, "h": 0.323},
        {"x": 0.0, "y": 0.676, "w": 1.0, "h": 0.324},
    ],
    "2_columns": [
        {"x": 0.51, "y": 0.0, "w": 0.49, "h": 1.0},
        {"x": 0.0, "y": 0.0, "w": 0.49, "h": 1.0},
    ],
    "3_columns": [
        {"x": 0.68, "y": 0.0, "w": 0.32, "h": 1.0},
        {"x": 0.34, "y": 0.0, "w": 0.32, "h": 1.0},
        {"x": 0.0, "y": 0.0, "w": 0.32, "h": 1.0},
    ],
    "4_grid": [
        {"x": 0.51, "y": 0.0, "w": 0.49, "h": 0.493},
        {"x": 0.0, "y": 0.0, "w": 0.49, "h": 0.493},
        {"x": 0.51, "y": 0.507, "w": 0.49, "h": 0.493},
        {"x": 0.0, "y": 0.507, "w": 0.49, "h": 0.493},
    ],
    "2A": [
        {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.35},
        {"x": 0.0, "y": 0.365, "w": 1.0, "h": 0.635},
    ],
    "full": [
        {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
    ],
}

LINE_STYLE_WIDTHS: Dict[str, float] = {
    "normal": 1.2,
    "detailed": 0.85,
}

SFX_STRENGTH_FONT_SIZES: Dict[str, int] = {
    "soft": 26,
    "medium": 34,
    "impact": 44,
}

VALID_SKILL_CATEGORIES = {"general", "dialogue", "camera", "acting", "composition", "prompt", "continuity"}


class CompilerContractError(RuntimeError):
    """Non-retryable error raised when v1.2 baton input or output fails compiler contracts."""

    def __init__(self, message: str, *, error_codes: Optional[List[str]] = None):
        super().__init__(message)
        self.error_codes = error_codes or []
        self.retryable = False


def _sanitize_id(raw: str, fallback: str = "id_01") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "").strip())
    cleaned = cleaned[:80].strip("_")
    return cleaned or fallback


def is_layer_asset_locked(panel: Dict[str, Any], layer: Dict[str, Any]) -> bool:
    """Return True if a character layer is protected from AI regeneration.

    Responsibility separation contract (P0.5):
    - `layer.locked` is strictly the Studio UI position/click-through lock.
    - `layer.asset_locked` is the AI regeneration protection flag.
    - Legacy migration fallback: ONLY when `layer.asset_locked` is absent (`None`/missing),
      existing data with `layer.locked is True` (or primary `panel.asset.locked is True`)
      and a backing asset is conservatively treated as protected so legacy assets are
      never silently unlocked on upgrade.
    """
    if not isinstance(layer, dict) or layer.get("type") != "character":
        return False
    panel_asset = panel.get("asset") if isinstance(panel.get("asset"), dict) else {}
    has_asset = bool(layer.get("asset")) or (
        layer.get("source") == "primary" and bool(panel_asset.get("file"))
    )
    if not has_asset:
        return False
    if "asset_locked" in layer and layer.get("asset_locked") is not None:
        return bool(layer.get("asset_locked"))
    if layer.get("source") == "primary" and panel_asset.get("locked") is True:
        return True
    return layer.get("locked") is True


def migrate_master_layer_locks(master: Dict[str, Any]) -> int:
    """Explicitly materialize `asset_locked` on character layers lacking it without altering UI `locked`."""
    migrated = 0
    for page in master.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for panel in page.get("panels") or []:
            if not isinstance(panel, dict) or not isinstance(panel.get("layers"), list):
                continue
            for layer in panel["layers"]:
                if not isinstance(layer, dict) or layer.get("type") != "character":
                    continue
                if "asset_locked" not in layer or layer.get("asset_locked") is None:
                    layer["asset_locked"] = is_layer_asset_locked(panel, layer)
                    migrated += 1
    return migrated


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


def _deterministic_seed(baton_id: str, panel_id: str) -> int:
    digest = hashlib.sha256(f"{baton_id}:{panel_id}".encode("utf-8")).hexdigest()
    return (int(digest[:8], 16) % 2_147_483_000) + 1000


def resolve_slot_rect(
    layout_id: str,
    slot_index: int,
    total_panels: int,
    existing_rect: Optional[Dict[str, Any]] = None,
) -> Dict[str, float]:
    """Resolve normalized [0..1] panel rect from preset layout_id or custom fallback."""
    if layout_id in LAYOUT_SLOTS:
        slots = LAYOUT_SLOTS[layout_id]
        if 1 <= slot_index <= len(slots):
            return dict(slots[slot_index - 1])
    if (
        isinstance(existing_rect, dict)
        and all(k in existing_rect for k in ("x", "y", "w", "h"))
    ):
        return {k: float(existing_rect[k]) for k in ("x", "y", "w", "h")}
    count = max(1, int(total_panels))
    gap = 0.015 if count > 1 else 0.0
    h = round((1.0 - gap * (count - 1)) / count, 4)
    y = round((slot_index - 1) * (h + gap), 4)
    if slot_index == count:
        h = round(max(0.05, 1.0 - y), 4)
    return {"x": 0.0, "y": y, "w": 1.0, "h": h}


def _tail_style_for_balloon_shape(shape: str) -> str:
    if shape == "thought":
        return "dots"
    if shape in ("jagged", "flash", "burst"):
        return "zigzag"
    if shape in ("none", "box", "double_box"):
        return "none"
    return "triangle"


def extract_v12_skill_context(
    skill_rows: Sequence[Dict[str, Any]],
    *,
    skill_id: str = "gemma4_intimate_director",
    skill_version: str = "1.2.0",
) -> Dict[str, Any]:
    """Filter Sheets `3_Skill_Gemma4` rows (EN/JA keys) so ONLY Approved+enabled rules enter Gemma 4."""
    approved_rules: List[Dict[str, Any]] = []
    blocked_rule_ids: List[str] = []
    seen_approved: set[str] = set()
    seen_blocked: set[str] = set()

    for idx, raw_row in enumerate(skill_rows or []):
        if not isinstance(raw_row, dict):
            continue
        row = normalize_skill_row(raw_row)
        rid = _sanitize_id(str(row.get("rule_id") or f"skill_row_{idx + 1}"), fallback=f"skill_row_{idx + 1}")
        target = str(row.get("target_skill") or "Gemma4_Skill").strip()
        if target and target not in ("Gemma4_Skill", skill_id, "gemma4_manga_director"):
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
            rule_obj: Dict[str, Any] = {
                "rule_id": rid,
                "category": category,
                "rule_body": body[:1000],
                "approval_status": "Approved",
                "enabled": True,
                "target_skill": target or "Gemma4_Skill",
            }
            if row.get("category_ja"):
                rule_obj["category_ja"] = str(row["category_ja"])[:80]
            added_date = str(row.get("added_date") or "").strip()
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


def _normalize_previs_assets_for_v12(
    previs_assets: Sequence[Dict[str, Any]],
    *,
    color_mapping_by_panel: Optional[Dict[str, Dict[str, str]]] = None,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    cmap_all = color_mapping_by_panel or {}
    for pv in previs_assets or []:
        if not isinstance(pv, dict):
            continue
        item = copy.deepcopy(pv)
        pid = str(item.get("panel_id") or "")
        if pid in cmap_all and not item.get("color_mapping"):
            item["color_mapping"] = dict(cmap_all[pid])
        out.append(item)
    return out


def build_baton_input_from_master(
    *,
    master: Dict[str, Any],
    baton_id: str,
    skill_rows: Sequence[Dict[str, Any]] = (),
    baton_handoff: Optional[Dict[str, Any]] = None,
    scene_id: Optional[str] = None,
    panel_ids: Optional[Sequence[str]] = None,
    previous_state: Optional[Any] = None,
    previs_assets: Optional[Sequence[Dict[str, Any]]] = None,
    queue_rows: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build and validate a `gemma4_baton_input.schema.json` (v1.2) payload from master + BATON_HANDOFF."""
    handoff = copy.deepcopy(baton_handoff) if isinstance(baton_handoff, dict) else {}
    queue_by_panel = {
        str(r.get("panel_id") or "").strip(): r
        for r in (queue_rows or [])
        if isinstance(r, dict) and str(r.get("panel_id") or "").strip()
    }
    previs_by_panel = {
        str(pv.get("panel_id") or "").strip(): pv
        for pv in (previs_assets or [])
        if isinstance(pv, dict) and str(pv.get("panel_id") or "").strip()
    }

    chars_out: List[Dict[str, Any]] = []
    if handoff.get("characters"):
        for ch in handoff["characters"]:
            cid = str(ch.get("character_id") or ch.get("id") or "").strip()
            if not cid:
                continue
            chars_out.append(
                {
                    "character_id": cid,
                    "display_name": str(ch.get("display_name") or ch.get("name") or cid)[:80],
                    "appearance_fixed_tags": str(
                        ch.get("appearance_fixed_tags") or ch.get("prompt") or ch.get("name") or cid
                    )[:1000],
                    "outfit_default": str(ch.get("outfit_default") or ch.get("prompt") or "")[:500],
                    "personality": str(ch.get("personality") or "")[:1000],
                }
            )
    else:
        for ch in master.get("characters") or []:
            cid = str(ch.get("id") or "").strip()
            if not cid:
                continue
            cname = str(ch.get("name") or cid).strip()
            cprompt = str(ch.get("prompt") or cname).strip()
            chars_out.append(
                {
                    "character_id": cid,
                    "display_name": cname[:80],
                    "appearance_fixed_tags": cprompt[:1000],
                    "outfit_default": cprompt[:500],
                    "personality": f"{cname}のキャラクター設定に従う",
                }
            )

    target_pages_out: List[Dict[str, Any]] = []
    color_mapping_by_panel: Dict[str, Dict[str, str]] = {}

    if handoff.get("target_pages"):
        for tp in handoff["target_pages"]:
            tp_copy = copy.deepcopy(tp)
            if "id" in tp_copy and "page_id" not in tp_copy:
                tp_copy["page_id"] = tp_copy.pop("id")
            for sp in tp_copy.get("panels") or []:
                if "id" in sp and "panel_id" not in sp:
                    sp["panel_id"] = sp.pop("id")
                pid = str(sp.get("panel_id") or "")
                if sp.get("color_mapping"):
                    color_mapping_by_panel[pid] = dict(sp["color_mapping"])
                qrow = queue_by_panel.get(pid)
                if qrow:
                    for col in ("staging_mode", "coupling_mode", "previs_scope", "interaction_type"):
                        if col not in sp and str(qrow.get(col) or "").strip():
                            sp[col] = str(qrow[col]).strip()
                    if "direction_request" not in sp and str(qrow.get("direction_request") or "").strip():
                        sp["direction_request"] = str(qrow["direction_request"]).strip()
            target_pages_out.append(tp_copy)
    else:
        target_set = set(panel_ids) if panel_ids else None
        for page in master.get("pages") or []:
            if scene_id and str(page.get("scene_id") or "") != scene_id:
                continue
            page_panels = page.get("panels") or []
            if target_set is not None:
                matched_panels = [p for p in page_panels if str(p.get("id") or "") in target_set]
                if not matched_panels:
                    continue
            else:
                matched_panels = list(page_panels)
            spec_panels: List[Dict[str, Any]] = []
            for p in matched_panels:
                pid = str(p.get("id") or "")
                qrow = queue_by_panel.get(pid) or {}
                pv = previs_by_panel.get(pid)
                sp: Dict[str, Any] = {"panel_id": pid}
                for col in ("staging_mode", "coupling_mode", "previs_scope", "interaction_type"):
                    val = str(p.get(col) or qrow.get(col) or "").strip()
                    if val:
                        sp[col] = val
                if pv is not None:
                    sp.setdefault("requires_previs", True)
                    if pv.get("locked_character_ids"):
                        sp["locked_character_ids"] = list(pv["locked_character_ids"])
                elif p.get("requires_previs") is not None:
                    sp["requires_previs"] = bool(p["requires_previs"])
                if p.get("no_figures"):
                    sp["no_figures"] = True
                dir_req = str(qrow.get("direction_request") or p.get("direction_request") or "").strip()
                if dir_req:
                    sp["direction_request"] = dir_req
                spec_panels.append(sp)
            layout_id = str(page.get("layout_id") or "custom")
            tp_entry: Dict[str, Any] = {
                "page_id": str(page.get("id") or ""),
                "scene_id": str(page.get("scene_id") or scene_id or ""),
                "layout_id": layout_id,
                "panel_count": len(spec_panels),
                "panels": spec_panels,
            }
            target_pages_out.append(tp_entry)

    if not target_pages_out:
        raise CompilerContractError(
            "No target_pages could be resolved for v1.2 BATON_HANDOFF input.",
            error_codes=["ERR_PAGE_ID_MISMATCH"],
        )

    first_scene_id = target_pages_out[0]["scene_id"]
    scene_obj = next((s for s in (master.get("scenes") or []) if s.get("id") == first_scene_id), None)
    default_dir = str((scene_obj or {}).get("direction") or (scene_obj or {}).get("name") or "シーン進行")

    prev_bridge = handoff.get("prev_bridge")
    if prev_bridge is None:
        prev_bridge = {"summary": default_dir}
    next_bridge = handoff.get("next_bridge")
    if next_bridge is None:
        next_bridge = {"summary": default_dir}

    resolved_prev_state: Any = handoff.get("previous_state")
    if resolved_prev_state is None and previous_state is not None:
        if isinstance(previous_state, dict):
            resolved_prev_state = previous_state.get("summary") or previous_state
        else:
            resolved_prev_state = str(previous_state)

    payload: Dict[str, Any] = {
        "schema_version": "1.2.0",
        "baton_id": _sanitize_id(str(handoff.get("baton_id") or baton_id), "baton_01"),
        "insert_after_page_id": handoff.get("insert_after_page_id"),
        "prev_bridge": prev_bridge,
        "next_bridge": next_bridge,
        "inherit_state_required": bool(handoff.get("inherit_state_required", True)),
        "previous_state": resolved_prev_state,
        "style_mode_shift": handoff.get("style_mode_shift"),
        "characters": chars_out,
        "target_pages": target_pages_out,
        "previs_assets": _normalize_previs_assets_for_v12(
            previs_assets or [], color_mapping_by_panel=color_mapping_by_panel
        ),
        "skill_context": extract_v12_skill_context(skill_rows),
    }

    from gemma4_module.scripts.validate_gemma4_v12 import validate_v12_input_contract

    findings = validate_v12_input_contract(payload)
    if findings:
        codes = [f.code for f in findings]
        detail = "; ".join(f"{f.json_path}: {f.summary}" for f in findings)
        raise CompilerContractError(
            f"Generated v1.2 baton input failed contract validation: {detail}",
            error_codes=codes,
        )
    return payload


def _upsert_ref(panel: Dict[str, Any], ref_record: Dict[str, Any]) -> None:
    refs = panel.setdefault("reference_assets", [])
    rid = str(ref_record.get("id") or "")
    for idx, existing in enumerate(refs):
        if isinstance(existing, dict) and str(existing.get("id") or "") == rid:
            refs[idx] = copy.deepcopy(ref_record)
            return
    refs.append(copy.deepcopy(ref_record))


def compile_v12_output_to_master(
    master: Dict[str, Any],
    v12_output: Dict[str, Any],
    *,
    baton_input: Optional[Dict[str, Any]] = None,
    uploaded_refs_by_panel: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    pose_controls_by_panel: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Compile validated Gemma 4 v1.2 lightweight output into a MangaGitFlow master (1.1) copy."""
    from gemma4_module.scripts.validate_gemma4 import _load_validator, canonical_json_sha256
    from gemma4_module.scripts.validate_gemma4_v12 import (
        BATON_OUTPUT_SCHEMA_PATH,
        LAYOUT_SLOT_COUNTS,
        validate_v12_pair,
    )

    if baton_input is not None:
        val_res = validate_v12_pair(baton_input, v12_output)
        if not val_res.passed:
            detail = "; ".join(f"{f.code}@{f.json_path}: {f.summary}" for f in val_res.findings)
            raise CompilerContractError(
                f"v1.2 output failed validation before compilation ({val_res.primary_error_code}): {detail}",
                error_codes=val_res.error_codes,
            )
    else:
        schema_validator = _load_validator(BATON_OUTPUT_SCHEMA_PATH)
        errs = list(schema_validator.iter_errors(v12_output))
        if errs:
            raise CompilerContractError(
                f"v1.2 output failed schema validation: {errs[0].message}",
                error_codes=["ERR_SCHEMA_OUTPUT_INVALID"],
            )

    next_master = copy.deepcopy(master)
    next_master["schema_version"] = "1.1"
    used_ids = _collect_all_master_ids(next_master)

    char_ids_set = {str(c["id"]) for c in (next_master.get("characters") or []) if c.get("id")}
    scene_ids_set = {str(s["id"]) for s in (next_master.get("scenes") or []) if s.get("id")}

    existing_pages_by_id: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    existing_panels_by_id: Dict[str, Dict[str, Any]] = {}
    for pg_idx, page in enumerate(next_master.get("pages") or []):
        pg_id = str(page.get("id") or "")
        if pg_id:
            existing_pages_by_id[pg_id] = (pg_idx, page)
        for p in page.get("panels") or []:
            pid = str(p.get("id") or "")
            if pid:
                existing_panels_by_id[pid] = p

    baton_id = str(v12_output.get("baton_id") or "baton_01")
    refs_map = uploaded_refs_by_panel or {}
    pose_map = pose_controls_by_panel or {}

    compiled_pages_new: List[Dict[str, Any]] = []

    for out_page in v12_output.get("pages") or []:
        pg_id = str(out_page["id"])
        sc_id = str(out_page["scene_id"])
        layout_id = str(out_page["layout_id"])

        if sc_id not in scene_ids_set:
            raise CompilerContractError(
                f"Compiled page '{pg_id}' references unknown scene_id '{sc_id}' in master.scenes.",
                error_codes=["ERR_SCENE_ID_MISMATCH"],
            )

        out_panels = out_page.get("panels") or []
        if layout_id in LAYOUT_SLOT_COUNTS and len(out_panels) != LAYOUT_SLOT_COUNTS[layout_id]:
            raise CompilerContractError(
                f"Page '{pg_id}' layout '{layout_id}' requires {LAYOUT_SLOT_COUNTS[layout_id]} panels, got {len(out_panels)}.",
                error_codes=["ERR_PANEL_COUNT_MISMATCH"],
            )

        compiled_panels: List[Dict[str, Any]] = []
        total_panels = len(out_panels)

        for slot_idx, p_out in enumerate(out_panels, start=1):
            pid = str(p_out["id"])
            existing_panel = existing_panels_by_id.get(pid)
            base_panel = copy.deepcopy(existing_panel) if existing_panel is not None else {}

            # Release old dialogue/sfx IDs for existing panel before reallocating cleanly
            for old_d in base_panel.get("dialogue") or []:
                if old_d.get("id"):
                    used_ids.discard(str(old_d["id"]))
            for old_s in base_panel.get("sfx") or []:
                if old_s.get("id"):
                    used_ids.discard(str(old_s["id"]))
            used_ids.add(pid)

            no_figures = bool(p_out.get("no_figures", False))
            staging_mode = str(p_out["staging_mode"])
            coupling_mode = str(p_out["coupling_mode"])
            previs_scope = str(p_out["previs_scope"])
            interaction_type = str(p_out["interaction_type"])
            requires_previs = bool(p_out["requires_previs"])
            line_style = str(p_out["line_style"])

            compiled_panel: Dict[str, Any] = {
                **base_panel,
                "id": pid,
                "direction": str(p_out["direction"])[:1000],
                "staging_mode": staging_mode,
                "coupling_mode": coupling_mode,
                "previs_scope": previs_scope,
                "interaction_type": interaction_type,
                "requires_previs": requires_previs,
                "line_style": line_style,
            }

            if p_out.get("direction_note"):
                compiled_panel["direction_note"] = str(p_out["direction_note"])[:2000]
            elif "direction_note" not in compiled_panel:
                compiled_panel["direction_note"] = f"[Gemma4 v1.2] staging={staging_mode} | coupling={coupling_mode}"

            # Layout auto-completion (preserve user transform on existing panel if present, always sync slot & rect)
            existing_layout = base_panel.get("layout") if isinstance(base_panel.get("layout"), dict) else {}
            rect = resolve_slot_rect(
                layout_id,
                slot_idx,
                total_panels,
                existing_rect=existing_layout.get("rect"),
            )
            compiled_panel["layout"] = {
                "slot": slot_idx,
                "rect": rect,
                "x": float(existing_layout.get("x", 0.5)),
                "y": float(existing_layout.get("y", 0.0)),
                "scale": float(existing_layout.get("scale", 1.5)),
                "flip": bool(existing_layout.get("flip", False)),
            }

            # Background
            bg_in = p_out["background"]
            bg_out: Dict[str, Any] = {"type": str(bg_in["type"])}
            if bg_in.get("prompt"):
                bg_out["prompt"] = str(bg_in["prompt"])
            if isinstance(base_panel.get("background"), dict):
                for preserve_k in ("file", "composite", "transform", "options", "scene"):
                    if preserve_k in base_panel["background"] and preserve_k not in bg_out and bg_out["type"] != "scene3d":
                        if preserve_k in ("file", "composite") and bg_out["type"] != "image":
                            continue
                        bg_out[preserve_k] = copy.deepcopy(base_panel["background"][preserve_k])
            compiled_panel["background"] = bg_out

            # Dialogue auto-completion
            new_dialogue: List[Dict[str, Any]] = []
            for d_idx, dlg in enumerate(p_out.get("dialogue") or [], start=1):
                spk = str(dlg["speaker"])
                if spk not in char_ids_set:
                    raise CompilerContractError(
                        f"Panel '{pid}' dialogue speaker '{spk}' is not defined in master.characters.",
                        error_codes=["ERR_CHARACTER_ID_UNKNOWN"],
                    )
                did = _allocate_unique_id(f"{pid}_d{d_idx:02d}", used_ids, f"d_{pid}_{d_idx}")
                shape = str(dlg["balloon_shape"])
                bx = round(max(0.04, 0.72 - (d_idx - 1) * 0.25), 3)
                by = round(min(0.68, 0.06 + (d_idx - 1) * 0.12), 3)
                d_entry: Dict[str, Any] = {
                    "id": did,
                    "speaker": spk,
                    "text": str(dlg["text"])[:2000],
                    "direction": "vertical",
                    "type": str(dlg["type"]),
                    "balloon": {
                        "x": bx,
                        "y": by,
                        "w": 0.24,
                        "h": 0.26,
                        "shape": shape,
                        "tail": {"x": 0.5, "y": 1.0, "style": _tail_style_for_balloon_shape(shape)},
                    },
                }
                if dlg.get("direction_note"):
                    d_entry["direction_note"] = str(dlg["direction_note"])[:2000]
                new_dialogue.append(d_entry)
            compiled_panel["dialogue"] = new_dialogue

            # SFX auto-completion
            new_sfx: List[Dict[str, Any]] = []
            for s_idx, sfx_in in enumerate(p_out.get("sfx") or [], start=1):
                sid = _allocate_unique_id(f"{pid}_sfx{s_idx:02d}", used_ids, f"sfx_{pid}_{s_idx}")
                strength = str(sfx_in["strength"])
                font_size = SFX_STRENGTH_FONT_SIZES.get(strength, 34)
                new_sfx.append(
                    {
                        "id": sid,
                        "text": str(sfx_in["text"])[:200],
                        "image": None,
                        "x": round(min(0.72, 0.08 + (s_idx - 1) * 0.16), 3),
                        "y": round(min(0.78, 0.56 + (s_idx - 1) * 0.08), 3),
                        "w": 0.24,
                        "h": 0.14,
                        "rotation": -8,
                        "font_family": str(sfx_in["font_family"]),
                        "font_size": font_size,
                    }
                )
            if new_sfx:
                compiled_panel["sfx"] = new_sfx
            elif "sfx" in compiled_panel:
                compiled_panel.pop("sfx", None)

            # Visual / line / segment / asset / layers (skip character generation fields when no_figures=True)
            if no_figures:
                compiled_panel["no_figures"] = True
                compiled_panel["character_ids"] = []
                compiled_panel.pop("visual", None)
                compiled_panel.pop("line", None)
                compiled_panel.pop("segment", None)
                compiled_panel.pop("asset", None)
                compiled_panel.pop("layer_prompts", None)
                bg_transform = bg_out.get("transform") or {"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}
                compiled_panel["layers"] = [
                    {"id": "background", "type": "background", "transform": dict(bg_transform), "clip": "panel"}
                ]
            else:
                compiled_panel.pop("no_figures", None)
                vis_in = p_out["visual"]
                main_cid = str(vis_in["character"])
                if main_cid not in char_ids_set:
                    raise CompilerContractError(
                        f"Panel '{pid}' visual.character '{main_cid}' not in master.characters.",
                        error_codes=["ERR_CHARACTER_ID_UNKNOWN"],
                    )
                existing_vis = base_panel.get("visual") if isinstance(base_panel.get("visual"), dict) else {}
                compiled_panel["visual"] = {
                    "character": main_cid,
                    "shot": str(vis_in["shot"]),
                    "pose": str(vis_in["pose"]),
                    "expression": str(vis_in["expression"]),
                    "prompt": str(vis_in["prompt"]),
                    "seed": int(existing_vis.get("seed", _deterministic_seed(baton_id, pid))),
                    "model": str(existing_vis.get("model") or "workflow_default"),
                    "width": int(existing_vis.get("width", 768)),
                    "height": int(existing_vis.get("height", 1024)),
                }

                compiled_panel["line"] = {"width": LINE_STYLE_WIDTHS.get(line_style, 1.2)}
                compiled_panel["segment"] = {"target": "person", "invert": False, "feather": 1.2}

                # Preserve locked panel.asset!
                existing_asset = base_panel.get("asset") if isinstance(base_panel.get("asset"), dict) else None
                if existing_asset and existing_asset.get("locked") is True:
                    compiled_panel["asset"] = copy.deepcopy(existing_asset)
                else:
                    compiled_panel["asset"] = {"source": "generated", "locked": False, "file": None}

                layer_prompts = dict(p_out.get("layer_prompts") or {})
                for cid in layer_prompts:
                    if cid not in char_ids_set:
                        raise CompilerContractError(
                            f"Panel '{pid}' layer_prompts character '{cid}' not in master.characters.",
                            error_codes=["ERR_CHARACTER_ID_UNKNOWN"],
                        )
                compiled_panel["layer_prompts"] = layer_prompts

                ordered_cids: List[str] = [main_cid]
                for cid in layer_prompts:
                    if cid not in ordered_cids:
                        ordered_cids.append(cid)
                compiled_panel["character_ids"] = ordered_cids

                existing_layers = base_panel.get("layers") if isinstance(base_panel.get("layers"), list) else []
                bg_layers = [copy.deepcopy(l) for l in existing_layers if isinstance(l, dict) and l.get("type") == "background"]
                if not bg_layers:
                    bg_transform = bg_out.get("transform") or {"x": 0.0, "y": 0.0, "scale": 1.0, "flip": False, "z": 0}
                    bg_layers = [{"id": "background", "type": "background", "transform": dict(bg_transform), "clip": "panel"}]

                existing_char_by_cid = {
                    str(l.get("character_id")): l
                    for l in existing_layers
                    if isinstance(l, dict) and l.get("type") == "character" and l.get("character_id")
                }

                char_layers: List[Dict[str, Any]] = []
                group_id = f"grp_{_sanitize_id(pid)}" if (coupling_mode == "coupled" and len(ordered_cids) >= 2) else None

                for idx, cid in enumerate(ordered_cids):
                    lprompt = layer_prompts.get(cid, vis_in["prompt"])
                    prev_layer = existing_char_by_cid.get(cid)
                    if prev_layer is not None:
                        layer_obj = copy.deepcopy(prev_layer)
                    else:
                        layer_obj = {
                            "id": "character_primary" if idx == 0 else f"char_{_sanitize_id(cid)}",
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
                    if idx == 0:
                        layer_obj["source"] = "primary"
                    if group_id:
                        layer_obj["group_id"] = group_id
                    layer_obj["pose_assets"] = {
                        "gemma4_prompt": lprompt,
                        "gemma4_prompt_sha256": canonical_json_sha256(lprompt),
                        "staging_mode": staging_mode,
                        "coupling_mode": coupling_mode,
                    }
                    char_layers.append(layer_obj)

                seen_char_cids = {str(l.get("character_id")) for l in char_layers if l.get("character_id")}
                for ex_layer in existing_layers:
                    if (
                        isinstance(ex_layer, dict)
                        and is_layer_asset_locked(compiled_panel, ex_layer)
                        and str(ex_layer.get("character_id") or "") not in seen_char_cids
                    ):
                        preserved = copy.deepcopy(ex_layer)
                        preserved["asset_locked"] = True
                        char_layers.append(preserved)

                seen_lids: set[str] = set()
                final_layers: List[Dict[str, Any]] = []
                for l in [*bg_layers, *char_layers]:
                    lid = _sanitize_id(str(l.get("id") or "layer"), "layer")
                    base_lid = lid
                    cnt = 1
                    while lid in seen_lids:
                        lid = f"{base_lid[:75]}_{cnt}"
                        cnt += 1
                    seen_lids.add(lid)
                    l["id"] = lid
                    final_layers.append(l)
                compiled_panel["layers"] = final_layers

            # Reference assets (coupled: previs_all / merged_ref, separated: previs_char)
            for ref in refs_map.get(pid, []):
                ref_copy = copy.deepcopy(ref)
                role = str(ref_copy.get("role") or "")
                if coupling_mode == "coupled" and role in ("previs_all", "merged_ref"):
                    _upsert_ref(compiled_panel, ref_copy)
                elif coupling_mode == "separated" and role == "previs_char":
                    _upsert_ref(compiled_panel, ref_copy)
                else:
                    _upsert_ref(compiled_panel, ref_copy)

            if pid in pose_map and isinstance(pose_map[pid], dict):
                compiled_panel["pose_control"] = copy.deepcopy(pose_map[pid])

            compiled_panels.append(compiled_panel)

        compiled_page = {
            "id": pg_id,
            "scene_id": sc_id,
            "layout_id": layout_id,
            "panels": compiled_panels,
        }
        if pg_id in existing_pages_by_id:
            pg_idx, _ = existing_pages_by_id[pg_id]
            next_master["pages"][pg_idx] = compiled_page
        else:
            compiled_pages_new.append(compiled_page)

    if compiled_pages_new:
        insert_after = v12_output.get("insert_after_page_id")
        if insert_after:
            insert_idx = next(
                (idx for idx, pg in enumerate(next_master["pages"]) if pg.get("id") == insert_after),
                None,
            )
            if insert_idx is None:
                raise CompilerContractError(
                    f"insert_after_page_id '{insert_after}' not found in master.pages.",
                    error_codes=["ERR_PAGE_ID_MISMATCH"],
                )
            next_master["pages"][insert_idx + 1 : insert_idx + 1] = compiled_pages_new
        else:
            next_master["pages"].extend(compiled_pages_new)

    return next_master


def build_generation_contracts_for_panel(
    panel: Dict[str, Any],
    *,
    previs_mode: str = "",
    coupling_mode: Optional[str] = None,
    character_ids: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Normalize a panel into unified generation contracts: (panel_id, character_id, visual_prompt, reference_assets).

    - `coupling_mode == "coupled"`: emits a single unified panel contract (`scope="panel"`) using
      `visual.prompt` and prioritizing `previs_all` / `merged_ref` reference_assets.
    - `coupling_mode == "separated"`: emits one contract per character (`scope="character"`) pairing
      character-specific `layer_prompts[cid]` (or fallback `visual.prompt`) with character-scoped
      `previs_char` reference_assets.
    - Legacy panels without explicit `coupling_mode` fall back cleanly via `previs_mode` and refs.
    """
    if panel.get("no_figures"):
        return []
    pid = str(panel.get("id") or "")
    visual = panel.get("visual") or {}
    refs = [r for r in (panel.get("reference_assets") or []) if isinstance(r, dict) and r.get("enabled", True)]
    layer_prompts = panel.get("layer_prompts") if isinstance(panel.get("layer_prompts"), dict) else {}

    ordered_cids: List[str] = []

    def _add_cid(raw: Any) -> None:
        cid = str(raw or "").strip()
        if cid and cid not in ordered_cids:
            ordered_cids.append(cid)

    for cid in (character_ids or ()):
        _add_cid(cid)
    for cid in (panel.get("character_ids") or ()):
        _add_cid(cid)
    _add_cid(visual.get("character"))
    for layer in (panel.get("layers") or ()):
        if isinstance(layer, dict) and layer.get("type") == "character":
            _add_cid(layer.get("character_id"))
    for cid in layer_prompts.keys():
        _add_cid(cid)

    existing_char_layers: Dict[str, Dict[str, Any]] = {}
    for layer in (panel.get("layers") or ()):
        if isinstance(layer, dict) and layer.get("type") == "character" and layer.get("character_id"):
            cid_key = str(layer["character_id"]).strip()
            if cid_key and cid_key not in existing_char_layers:
                existing_char_layers[cid_key] = layer

    panel_asset = panel.get("asset") if isinstance(panel.get("asset"), dict) else {}
    panel_asset_locked = bool(panel_asset.get("locked") is True and panel_asset.get("file"))
    primary_cid = str(visual.get("character") or "").strip()

    def _char_lock_state(cid: str) -> Tuple[Optional[str], Optional[str], bool]:
        layer_obj = existing_char_layers.get(cid)
        layer_id = str(layer_obj.get("id") or "") if layer_obj else None
        existing_asset = (layer_obj.get("asset") if layer_obj else None) or (
            panel_asset.get("file") if cid == primary_cid else None
        )
        is_locked = bool(
            (layer_obj is not None and is_layer_asset_locked(panel, layer_obj))
            or (not existing_char_layers and panel_asset_locked and cid == primary_cid)
        )
        return layer_id, existing_asset, is_locked

    explicit_coupling = str(coupling_mode or panel.get("coupling_mode") or "").strip().lower()
    norm_previs_mode = str(previs_mode or "").strip().lower()
    has_group_ref = any(r.get("role") in ("previs_all", "merged_ref") for r in refs)
    has_char_previs = any(r.get("role") == "previs_char" and r.get("character_id") for r in refs)

    if explicit_coupling == "coupled":
        resolved_coupling = "coupled"
        use_per_char = False
    elif explicit_coupling == "separated":
        resolved_coupling = "separated"
        use_per_char = True
    elif norm_previs_mode == "group" or has_group_ref:
        resolved_coupling = "coupled"
        use_per_char = False
    elif len(layer_prompts) >= 2 or (len(ordered_cids) >= 2 and norm_previs_mode == "single" and has_char_previs):
        resolved_coupling = "separated"
        use_per_char = True
    else:
        resolved_coupling = str(panel.get("coupling_mode") or ("separated" if len(ordered_cids) <= 1 else "coupled"))
        use_per_char = len(ordered_cids) == 1 and (bool(layer_prompts) or has_char_previs)

    staging_mode = str(panel.get("staging_mode") or "direction_first")
    previs_scope = str(panel.get("previs_scope") or ("group" if resolved_coupling == "coupled" else "single"))
    interaction_type = str(panel.get("interaction_type") or "")

    if not use_per_char:
        primary_group_refs = [r for r in refs if r.get("role") in ("previs_all", "merged_ref")]
        other_panel_refs = [r for r in refs if r.get("role") not in ("previs_all", "merged_ref")]
        coupled_refs = [*primary_group_refs, *other_panel_refs]
        all_cids = list(ordered_cids)
        if existing_char_layers:
            panel_locked = bool(
                panel_asset_locked
                and all(
                    is_layer_asset_locked(panel, existing_char_layers.get(c) or {})
                    for c in all_cids
                )
            )
        else:
            panel_locked = panel_asset_locked
        return [
            {
                "panel_id": pid,
                "scope": "panel",
                "character_id": str(primary_cid or (all_cids[0] if all_cids else "")),
                "character_ids": all_cids,
                "visual_prompt": str(visual.get("prompt") or ""),
                "reference_assets": copy.deepcopy(coupled_refs),
                "coupling_mode": resolved_coupling,
                "staging_mode": staging_mode,
                "previs_scope": previs_scope,
                "interaction_type": interaction_type,
                "layer_id": None,
                "existing_asset": panel_asset.get("file"),
                "locked": panel_locked,
            }
        ]

    target_cids = list(layer_prompts.keys()) if (not character_ids and layer_prompts and not ordered_cids) else ordered_cids
    if not target_cids:
        target_cids = [primary_cid] if primary_cid else []

    contracts: List[Dict[str, Any]] = []
    for cid in target_cids:
        prompt_text = layer_prompts.get(cid)
        if not prompt_text:
            prompt_text = str(visual.get("prompt") or "")
        char_refs = [
            r for r in refs
            if (r.get("role") == "previs_char" and r.get("character_id") == cid)
            or (r.get("role") not in ("previs_char", "previs_all", "merged_ref") and r.get("character_id") in (None, "", cid))
        ]
        layer_id, existing_asset, is_locked = _char_lock_state(cid)
        contracts.append(
            {
                "panel_id": pid,
                "scope": "character",
                "character_id": cid,
                "character_ids": [cid],
                "visual_prompt": str(prompt_text),
                "reference_assets": copy.deepcopy(char_refs),
                "coupling_mode": resolved_coupling,
                "staging_mode": staging_mode,
                "previs_scope": previs_scope,
                "interaction_type": interaction_type,
                "layer_id": layer_id,
                "existing_asset": existing_asset,
                "locked": is_locked,
            }
        )
    return contracts
