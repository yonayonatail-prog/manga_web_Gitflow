"""5-tab Spreadsheet & Drive abstraction + deterministic Mock implementation.

Implements the AppSheet-backed workbook schema:
  1_Queue            - panel_id, page_id, character_ids, character_names,
                       direction_note, direction_request, preview_image,
                       requires_previs, previs_mode, previs_all,
                       status, active_job_id, updated_at
  1_Queue_Characters - entry_id, panel_id, character_id, character_name,
                       previs_image, updated_at
  2_Review           - panel_id, page_id, target_character_id, preview_image, decision,
                       revision_instruction, reason_why, target_skill, applied_revision,
                       applied_job_id, updated_at
  3_Skill_Gemma4     - rule_id, enabled, approval_status, category, rule_body,
                       target_skill, added_date, source_panel_id, source_job_id
  4_Control          - control_id, request_id, action_trigger, job_status, error_code,
                       retry_count, error_log, progress_message, last_updated_at
"""
from __future__ import annotations

import abc
import copy
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from worker.state_store import atomic_write_json, read_json_file, utc_now_iso


TAB_QUEUE = "1_Queue"
TAB_QUEUE_CHARACTERS = "1_Queue_Characters"
TAB_REVIEW = "2_Review"
TAB_SKILL_GEMMA4 = "3_Skill_Gemma4"
TAB_CONTROL = "4_Control"

CONTROL_ID_MAIN = "MAIN"

PREVIS_MODE_NONE = "none"
PREVIS_MODE_SINGLE = "single"
PREVIS_MODE_GROUP = "group"
VALID_PREVIS_MODES = {PREVIS_MODE_NONE, PREVIS_MODE_SINGLE, PREVIS_MODE_GROUP}

QUEUE_HEADERS = [
    "panel_id",
    "page_id",
    "character_ids",
    "character_names",
    "direction_note",
    "direction_request",
    "preview_image",
    "requires_previs",
    "previs_mode",
    "previs_all",
    "staging_mode",
    "coupling_mode",
    "previs_scope",
    "interaction_type",
    "status",
    "active_job_id",
    "updated_at",
]

QUEUE_CHAR_HEADERS = [
    "entry_id",
    "panel_id",
    "character_id",
    "character_name",
    "previs_image",
    "updated_at",
]

REVIEW_HEADERS = [
    "panel_id",
    "page_id",
    "target_character_id",
    "preview_image",
    "decision",
    "revision_instruction",
    "reason_why",
    "target_skill",
    "applied_revision",
    "applied_job_id",
    "updated_at",
]

SKILL_HEADERS = [
    "rule_id",
    "enabled",
    "approval_status",
    "category",
    "rule_body",
    "target_skill",
    "added_date",
    "source_panel_id",
    "source_job_id",
    "rule_scope",
    "scene_tone",
]

CONTROL_HEADERS = [
    "control_id",
    "request_id",
    "action_trigger",
    "job_status",
    "error_code",
    "retry_count",
    "error_log",
    "progress_message",
    "last_updated_at",
]

TRIGGER_IDLE = "IDLE"
TRIGGER_RUN_ENDPOINT = "RUN_ENDPOINT"
TRIGGER_RUN_REBUILD = "RUN_REBUILD"
TRIGGER_RUN_GEMMA4 = "RUN_GEMMA4"
TRIGGER_RUN_GEMMA4_REVISION = "RUN_GEMMA4_REVISION"
TRIGGER_APPROVE_DRAFT = "APPROVE_DRAFT"
TRIGGER_REJECT_DRAFT = "REJECT_DRAFT"
TRIGGER_SYNC_MASTER = "SYNC_MASTER"
TRIGGER_EXTRACT_SKILLS = "EXTRACT_SKILLS"

SKILL_SCOPE_AGNOSTIC = "model_agnostic"
SKILL_SCOPE_QWEN_EDIT = "qwen_edit"
SKILL_SCOPE_COMFY_SDXL = "comfy_sdxl"
SKILL_SCOPE_GEMINI = "gemini"
SKILL_SCOPE_SPECIFIC = "model_specific"
VALID_SKILL_SCOPES = {
    SKILL_SCOPE_AGNOSTIC,
    SKILL_SCOPE_QWEN_EDIT,
    SKILL_SCOPE_COMFY_SDXL,
    SKILL_SCOPE_GEMINI,
    SKILL_SCOPE_SPECIFIC,
}

SKILL_TONE_ALL = "all"
SKILL_TONE_GAG = "gag"
SKILL_TONE_BATTLE = "battle"
SKILL_TONE_ROMANCE = "romance"
SKILL_TONE_SERIOUS = "serious"
SKILL_TONE_EXPLICIT = "explicit"
VALID_SKILL_TONES = {
    SKILL_TONE_ALL,
    SKILL_TONE_GAG,
    SKILL_TONE_BATTLE,
    SKILL_TONE_ROMANCE,
    SKILL_TONE_SERIOUS,
    SKILL_TONE_EXPLICIT,
}

STATUS_IDLE = "IDLE"
STATUS_QUEUED = "QUEUED"
STATUS_PROCESSING = "PROCESSING"
STATUS_AWAITING_APPROVAL = "AWAITING_APPROVAL"
STATUS_COMPLETED = "COMPLETED"
STATUS_FAILED = "FAILED"

QUEUE_PENDING = "Pending"
QUEUE_READY = "Ready"
QUEUE_PROCESSING = "Processing"
QUEUE_DONE = "Done"
QUEUE_FAILED = "Failed"

DECISION_OK = "OK"
DECISION_REGEN = "再生成"
DECISION_PREVIS = "プリビズ"
DECISION_LAYOUT_ONLY = "組版のみ"

SKILL_CANDIDATE = "Candidate"
SKILL_APPROVED = "Approved"
SKILL_REJECTED = "Rejected"

ERR_DRAFT_CONFLICT = "DRAFT_CONFLICT"
ERR_MGF_BUSY = "MGF_BUSY"
ERR_MGF_API_ERROR = "MGF_API_ERROR"
ERR_EXTERNAL_API_FAILED = "EXTERNAL_API_FAILED"
ERR_EXTERNAL_API_UNCERTAIN = "EXTERNAL_API_UNCERTAIN"
ERR_PREVIS_NOT_FOUND = "PREVIS_NOT_FOUND"
ERR_VALIDATION_ERROR = "VALIDATION_ERROR"
ERR_MISSING_REQUEST_ID = "MISSING_REQUEST_ID"
ERR_INVALID_TRIGGER = "INVALID_TRIGGER"
ERR_WORKER_CRASHED = "WORKER_CRASHED"
ERR_SHEETS_API_ERROR = "SHEETS_API_ERROR"
ERR_AUTH_EXPIRED = "AUTH_EXPIRED"
ERR_SAM_SEGMENTATION_ERROR = "SAM_SEGMENTATION_ERROR"
ERR_PAGE_RENDER_ERROR = "PAGE_RENDER_ERROR"


class SheetsApiError(RuntimeError):
    """Error raised when reading/writing Google Sheets or Drive fails."""

    def __init__(self, message: str, *, retryable: bool = True, error_code: str = ERR_SHEETS_API_ERROR):
        super().__init__(message)
        self.retryable = retryable
        self.error_code = error_code


class AuthExpiredError(SheetsApiError):
    """Raised when Google OAuth token is missing, revoked, or expired."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False, error_code=ERR_AUTH_EXPIRED)


class PrevisNotFoundError(FileNotFoundError):
    """Raised when an AppSheet Image relative path cannot be resolved."""


def default_control_row() -> Dict[str, Any]:
    return {
        "control_id": CONTROL_ID_MAIN,
        "request_id": "",
        "job_id": "",
        "action_trigger": TRIGGER_IDLE,
        "job_status": STATUS_IDLE,
        "error_code": "",
        "retry_count": 0,
        "error_log": "",
        "progress_message": "",
        "last_updated_at": "",
    }


def default_workbook() -> Dict[str, Any]:
    return {
        "schema_version": 1,
        TAB_QUEUE: [],
        TAB_QUEUE_CHARACTERS: [],
        TAB_REVIEW: [],
        TAB_SKILL_GEMMA4: [],
        TAB_CONTROL: default_control_row(),
    }


def build_character_name_map(master: Dict[str, Any]) -> Dict[str, str]:
    """Build {character_id: display_name} lookup from canonical master.characters."""
    out: Dict[str, str] = {}
    for ch in master.get("characters") or []:
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or "").strip()
        if not cid:
            continue
        cname = str(ch.get("name") or cid).strip() or cid
        out[cid] = cname
    return out


def parse_character_ids_csv(raw: Any) -> List[str]:
    """Parse comma-separated or list character_ids while preserving order and uniqueness."""
    items: List[str] = []
    if isinstance(raw, (list, tuple)):
        candidates = [str(x or "").strip() for x in raw]
    else:
        candidates = [tok.strip() for tok in re.split(r"[,、\s]+", str(raw or ""))]
    for cid in candidates:
        if cid and cid not in items:
            items.append(cid)
    return items


def parse_review_target_characters(review_row: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Parse 2_Review character target scope (`target_character_id` / `target_character_ids`).

    Returns `(mode, character_ids)` where `mode` is one of:
    - `"default"`: blank / unspecified
    - `"all"`: explicit panel-wide unlock (`ALL`, `*`, `全員`)
    - `"ids"`: explicit character_id list (protects all other locked characters in the panel)
    """
    raw = review_row.get("target_character_id")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = review_row.get("target_character_ids")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = review_row.get("character_id")
    if isinstance(raw, str):
        tok = raw.strip()
        if not tok:
            return "default", []
        if tok.upper() in ("ALL", "*", "全員"):
            return "all", []
    cids = parse_character_ids_csv(raw)
    if not cids:
        return "default", []
    if len(cids) == 1 and cids[0].upper() in ("ALL", "*", "全員"):
        return "all", []
    return "ids", cids


def format_character_ids_csv(character_ids: Sequence[str]) -> str:
    return ",".join(parse_character_ids_csv(list(character_ids)))


def format_character_names_display(characters: Sequence[Dict[str, str]]) -> str:
    """Format resolved character display names as 'エミ・凪・澪' for AppSheet."""
    names: List[str] = []
    for ch in characters:
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("name") or ch.get("character_name") or ch.get("character_id") or "").strip()
        if name:
            names.append(name)
    return "・".join(names)


def make_queue_character_entry_id(panel_id: str, character_id: str) -> str:
    return f"{str(panel_id or '').strip()}__{str(character_id or '').strip()}"


def resolve_panel_characters_from_master(master: Dict[str, Any], panel: Dict[str, Any]) -> List[Dict[str, str]]:
    """Resolve appearing characters ({character_id, name}) for a panel from canonical master.

    Distinguishes characters registered globally in master.characters from those actually
    appearing in the panel (checking character_ids, visual.character, character layers,
    and character-scoped reference_assets).
    """
    if panel.get("no_figures"):
        return []
    name_map = build_character_name_map(master)
    cids: List[str] = []

    def _add(raw_cid: Any) -> None:
        cid = str(raw_cid or "").strip()
        if cid and cid not in cids:
            cids.append(cid)

    for raw_cid in panel.get("character_ids") or []:
        _add(raw_cid)
    vis_char = (panel.get("visual") or {}).get("character")
    _add(vis_char)
    for layer in panel.get("layers") or []:
        if isinstance(layer, dict) and layer.get("type") == "character":
            _add(layer.get("character_id") or vis_char)
    for ref in panel.get("reference_assets") or []:
        if isinstance(ref, dict) and ref.get("enabled", True) is not False and ref.get("character_id"):
            _add(ref.get("character_id"))

    return [{"character_id": cid, "name": name_map.get(cid, cid)} for cid in cids]


def parse_sheet_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().upper() in ("TRUE", "1", "YES")


SKILL_CATEGORY_JA_MAP: Dict[str, str] = {
    "前後接続": "continuity",
    "チャンク維持": "continuity",
    "3D構図固定": "camera",
    "小ゴマ設計": "composition",
    "レイヤー分離": "prompt",
    "密度維持": "prompt",
    "セリフ演出": "dialogue",
    "画風切替": "prompt",
    "スキーマ適合": "general",
    "責務分離": "prompt",
    "生成順序分岐": "camera",
    "接触結合分岐": "prompt",
    "レイアウト": "layout",
    "効果音": "sfx",
    "組版のみ": "layout",
}


def normalize_skill_scope(raw_scope: Any) -> str:
    val = str(raw_scope or "").strip().lower()
    if val in VALID_SKILL_SCOPES:
        return val
    if val in ("agnostic", "universal", "common", "all", "演出共通", ""):
        return SKILL_SCOPE_AGNOSTIC
    if "qwen" in val:
        return SKILL_SCOPE_QWEN_EDIT
    if "comfy" in val or "sdxl" in val or "animagine" in val:
        return SKILL_SCOPE_COMFY_SDXL
    if "gemini" in val:
        return SKILL_SCOPE_GEMINI
    return SKILL_SCOPE_SPECIFIC


def normalize_skill_tone(raw_tone: Any) -> str:
    val = str(raw_tone or "").strip().lower()
    if val in VALID_SKILL_TONES:
        return val
    if val in ("", "共通", "全般", "general", "any"):
        return SKILL_TONE_ALL
    if val in ("ギャグ", "コメディ", "comedy"):
        return SKILL_TONE_GAG
    if val in ("バトル", "アクション", "action"):
        return SKILL_TONE_BATTLE
    if val in ("恋愛", "ラブコメ", "love"):
        return SKILL_TONE_ROMANCE
    if val in ("シリアス", "サスペンス", "drama"):
        return SKILL_TONE_SERIOUS
    if val in ("エロ", "官能", "成人", "nsfw", "adult", "erotic"):
        return SKILL_TONE_EXPLICIT
    return SKILL_TONE_ALL


def normalize_skill_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize English and Japanese `3_Skill_Gemma4` row keys into canonical dict fields."""
    if not isinstance(row, dict):
        return {}
    out = copy.deepcopy(row)
    if "enabled" not in out and "有効" in out:
        out["enabled"] = parse_sheet_bool(out.get("有効"))
    else:
        out["enabled"] = parse_sheet_bool(out.get("enabled", False))
    if not str(out.get("approval_status") or "").strip() and "承認ステータス" in out:
        out["approval_status"] = str(out.get("承認ステータス") or "").strip()
    raw_cat = str(out.get("category") or out.get("カテゴリ") or "general").strip()
    if raw_cat in SKILL_CATEGORY_JA_MAP:
        out.setdefault("category_ja", raw_cat)
        out["category"] = SKILL_CATEGORY_JA_MAP[raw_cat]
    else:
        out["category"] = raw_cat or "general"
    if not str(out.get("rule_body") or "").strip() and "ルール本文" in out:
        out["rule_body"] = str(out.get("ルール本文") or "").strip()
    if not str(out.get("added_date") or "").strip() and "追加日" in out:
        out["added_date"] = str(out.get("追加日") or "").strip()
    if not str(out.get("target_skill") or "").strip():
        out["target_skill"] = str(out.get("対象スキル") or "Gemma4_Skill").strip() or "Gemma4_Skill"
    out["rule_scope"] = normalize_skill_scope(out.get("rule_scope") or out.get("適用スコープ"))
    out["scene_tone"] = normalize_skill_tone(out.get("scene_tone") or out.get("場面トーン"))
    return out


def resolve_requires_previs(row: Dict[str, Any]) -> bool:
    """Resolve `requires_previs` with backward-compatible fallback to legacy `needs_previs`."""
    for key in ("requires_previs", "needs_previs"):
        if key in row and row[key] is not None and str(row[key]).strip() != "":
            return parse_sheet_bool(row[key])
    mode = str(row.get("previs_mode") or "").strip().lower()
    if mode in (PREVIS_MODE_SINGLE, PREVIS_MODE_GROUP):
        return True
    return False


def collect_panel_character_previs(
    row: Dict[str, Any],
    char_rows: Sequence[Dict[str, Any]] = (),
) -> List[Dict[str, str]]:
    """Collect ordered N-character previs entries for a panel from 1_Queue_Characters and legacy slots."""
    panel_id = str(row.get("panel_id") or "").strip()
    entries: List[Dict[str, str]] = []
    matching_chars = [
        cr
        for cr in (char_rows or ())
        if isinstance(cr, dict) and (not panel_id or str(cr.get("panel_id") or "").strip() == panel_id)
    ]
    for cr in matching_chars:
        cid = str(cr.get("character_id") or "").strip()
        cname = str(cr.get("character_name") or "").strip() or cid
        img = str(cr.get("previs_image") or "").strip()
        entries.append(
            {
                "entry_id": str(cr.get("entry_id") or "").strip(),
                "character_id": cid,
                "character_name": cname,
                "previs_image": img,
                "source": "queue_characters",
            }
        )

    if not matching_chars:
        for slot_tag, col_cid, col_img in (
            ("legacy_charA", "charA_id", "previs_charA"),
            ("legacy_charB", "charB_id", "previs_charB"),
        ):
            cid = str(row.get(col_cid) or "").strip()
            img = str(row.get(col_img) or "").strip()
            if cid or img:
                entries.append(
                    {
                        "entry_id": "",
                        "character_id": cid,
                        "character_name": cid,
                        "previs_image": img,
                        "source": slot_tag,
                    }
                )
    return entries


def resolve_previs_mode(row: Dict[str, Any], char_rows: Sequence[Dict[str, Any]] = ()) -> str:
    """Resolve `previs_mode` ('none' | 'single' | 'group') from row and N-character entries."""
    raw = str(row.get("previs_mode") or "").strip().lower()
    if raw:
        return raw
    if not resolve_requires_previs(row):
        return PREVIS_MODE_NONE
    unique_cids = parse_character_ids_csv(row.get("character_ids"))
    for entry in collect_panel_character_previs(row, char_rows):
        cid = str(entry.get("character_id") or "").strip()
        if cid and cid not in unique_cids:
            unique_cids.append(cid)
    if len(unique_cids) >= 2:
        return PREVIS_MODE_GROUP
    return PREVIS_MODE_SINGLE


def resolve_queue_preview_image(row: Dict[str, Any], char_rows: Sequence[Dict[str, Any]] = ()) -> str:
    """Pick primary preview image for 1_Queue card: previs_all > individual character previs."""
    previs_all = str(row.get("previs_all") or "").strip()
    if previs_all:
        return previs_all
    for entry in collect_panel_character_previs(row, char_rows):
        img = str(entry.get("previs_image") or "").strip()
        if img:
            return img
    for key in ("previs_charA", "previs_charB", "preview_image"):
        val = str(row.get(key) or "").strip()
        if val:
            return val
    return ""


def evaluate_queue_ready(
    row: Dict[str, Any],
    char_rows: Sequence[Dict[str, Any]] = (),
) -> Tuple[bool, str]:
    """Check whether a 1_Queue row (+ N character previs rows) satisfies Ready preconditions.

    Rules:
    - requires_previs == False -> Ready allowed
    - previs_mode == 'single'  -> Ready requires individual character previs (or previs_all)
    - previs_mode == 'group'   -> Ready requires previs_all (individual previs alone is NOT Ready)
    """
    panel_id = str(row.get("panel_id") or "").strip() or "(panel_id未設定)"
    requires = resolve_requires_previs(row)
    raw_mode = str(row.get("previs_mode") or "").strip().lower()
    if raw_mode and raw_mode not in VALID_PREVIS_MODES:
        return False, f"{panel_id}: previs_mode '{raw_mode}' が不正です（許可: none, single, group）"

    if not requires:
        return True, ""

    mode = resolve_previs_mode(row, char_rows=char_rows)
    previs_all = str(row.get("previs_all") or "").strip()
    char_entries = collect_panel_character_previs(row, char_rows)
    has_any_char_previs = any(bool(e.get("previs_image")) for e in char_entries)

    if mode == PREVIS_MODE_NONE:
        return False, (
            f"{panel_id}: requires_previs=true ですが previs_mode が 'none' です。"
            "single または group を指定してください。"
        )

    if mode == PREVIS_MODE_GROUP:
        if not previs_all:
            return False, (
                f"{panel_id}: 集合コマ (previs_mode=group) は構図の正となる previs_all が必須です。"
                "previs_all が未設定のため Ready にできません。"
            )
        return True, ""

    # mode == PREVIS_MODE_SINGLE
    if previs_all:
        return True, ""
    if not has_any_char_previs:
        missing_names = [
            str(e.get("character_name") or e.get("character_id") or "")
            for e in char_entries
            if str(e.get("character_id") or e.get("character_name") or "").strip()
        ]
        hint = f" ({'・'.join(missing_names)})" if missing_names else ""
        return False, (
            f"{panel_id}: 単独コマ (previs_mode=single, requires_previs=true) は"
            f"必要な個別プリビズ{hint} が未設定のため Ready にできません。"
        )
    return True, ""


def normalize_queue_row(
    row: Dict[str, Any],
    char_rows: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """Return a normalized copy of a 1_Queue row with consistent derived/compat fields."""
    out = copy.deepcopy(row)
    requires = resolve_requires_previs(out)
    out["requires_previs"] = requires
    out["needs_previs"] = requires
    out["previs_mode"] = resolve_previs_mode(out, char_rows=char_rows)
    cids = parse_character_ids_csv(out.get("character_ids"))
    for entry in collect_panel_character_previs(out, char_rows):
        cid = str(entry.get("character_id") or "").strip()
        if cid and cid not in cids:
            cids.append(cid)
    if cids:
        out["character_ids"] = format_character_ids_csv(cids)
    else:
        out["character_ids"] = str(out.get("character_ids") or "").strip()
    out["character_names"] = str(out.get("character_names") or "")
    out["direction_note"] = str(out.get("direction_note") or "")
    out["direction_request"] = str(out.get("direction_request") or "")
    out["preview_image"] = resolve_queue_preview_image(out, char_rows=char_rows)
    return out


def format_panel_direction_note(panel: Dict[str, Any]) -> str:
    """Format canonical panel direction intent for 1_Queue.direction_note display."""
    d_short = str(panel.get("direction") or "").strip()
    d_note = str(panel.get("direction_note") or "").strip()
    if d_short and d_note:
        if d_note == d_short or d_note.startswith(d_short):
            return d_note
        return f"{d_short}\n{d_note}"
    return d_note or d_short


def build_queue_bundle_from_master(
    master: Dict[str, Any],
    existing_rows: Sequence[Dict[str, Any]] = (),
    existing_char_rows: Sequence[Dict[str, Any]] = (),
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Build synchronized (1_Queue rows, 1_Queue_Characters rows) from canonical master.

    Preserves mobile edits (direction_request, status, active_job_id, previs_all,
    uploaded character previs_image) while replacing fixed charA/charB slots with
    N-character rows keyed by (panel_id, character_id) and resolved Japanese names.
    """
    existing_by_panel = {
        str(r.get("panel_id") or "").strip(): copy.deepcopy(r)
        for r in existing_rows
        if isinstance(r, dict) and str(r.get("panel_id") or "").strip()
    }
    name_map = build_character_name_map(master)

    existing_char_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    existing_extra_chars: Dict[str, List[Dict[str, Any]]] = {}
    for cr in existing_char_rows or ():
        if not isinstance(cr, dict):
            continue
        pid = str(cr.get("panel_id") or "").strip()
        cid = str(cr.get("character_id") or "").strip()
        if not pid or not cid:
            continue
        existing_char_map[(pid, cid)] = copy.deepcopy(cr)
        existing_extra_chars.setdefault(pid, []).append(copy.deepcopy(cr))

    synced_queue: List[Dict[str, Any]] = []
    synced_chars: List[Dict[str, Any]] = []
    seen_ids = set()

    for page in master.get("pages") or []:
        page_id = str(page.get("id") or "").strip()
        for panel in page.get("panels") or []:
            pid = str(panel.get("id") or "").strip()
            if not pid or pid in seen_ids:
                continue
            seen_ids.add(pid)
            prev = existing_by_panel.get(pid) or {}
            chars = resolve_panel_characters_from_master(master, panel)

            # Collect legacy charA/charB previs images during migration if present
            legacy_img_by_cid: Dict[str, str] = {}
            for col_cid, col_img in (("charA_id", "previs_charA"), ("charB_id", "previs_charB")):
                lcid = str(prev.get(col_cid) or "").strip()
                limg = str(prev.get(col_img) or "").strip()
                if lcid and limg and lcid not in legacy_img_by_cid:
                    legacy_img_by_cid[lcid] = limg

            # Merge character rows for this panel (canonical order + any uploaded non-empty leftovers)
            panel_char_rows: List[Dict[str, Any]] = []
            seen_panel_cids: set[str] = set()
            for ch in chars:
                cid = ch["character_id"]
                cname = ch["name"]
                seen_panel_cids.add(cid)
                prev_cr = existing_char_map.get((pid, cid)) or {}
                previs_img = (
                    str(prev_cr.get("previs_image") or "").strip()
                    or legacy_img_by_cid.get(cid, "")
                )
                cr_row = {
                    "entry_id": str(prev_cr.get("entry_id") or "").strip() or make_queue_character_entry_id(pid, cid),
                    "panel_id": pid,
                    "character_id": cid,
                    "character_name": cname,
                    "previs_image": previs_img,
                    "updated_at": str(prev_cr.get("updated_at") or "").strip() or utc_now_iso(),
                }
                panel_char_rows.append(cr_row)
                synced_chars.append(cr_row)

            # Preserve uploaded previs rows or legacy slots not yet in master.layers
            for prev_cr in existing_extra_chars.get(pid, []):
                cid = str(prev_cr.get("character_id") or "").strip()
                img = str(prev_cr.get("previs_image") or "").strip()
                if cid and cid not in seen_panel_cids and img:
                    seen_panel_cids.add(cid)
                    cname = name_map.get(cid, str(prev_cr.get("character_name") or cid))
                    chars.append({"character_id": cid, "name": cname})
                    cr_row = {
                        "entry_id": str(prev_cr.get("entry_id") or "").strip() or make_queue_character_entry_id(pid, cid),
                        "panel_id": pid,
                        "character_id": cid,
                        "character_name": cname,
                        "previs_image": img,
                        "updated_at": str(prev_cr.get("updated_at") or "").strip() or utc_now_iso(),
                    }
                    panel_char_rows.append(cr_row)
                    synced_chars.append(cr_row)
            for lcid, limg in legacy_img_by_cid.items():
                if lcid not in seen_panel_cids and limg:
                    seen_panel_cids.add(lcid)
                    cname = name_map.get(lcid, lcid)
                    chars.append({"character_id": lcid, "name": cname})
                    cr_row = {
                        "entry_id": make_queue_character_entry_id(pid, lcid),
                        "panel_id": pid,
                        "character_id": lcid,
                        "character_name": cname,
                        "previs_image": limg,
                        "updated_at": utc_now_iso(),
                    }
                    panel_char_rows.append(cr_row)
                    synced_chars.append(cr_row)

            has_existing_requires = any(
                k in prev and prev[k] is not None and str(prev[k]).strip() != ""
                for k in ("requires_previs", "needs_previs")
            )
            if has_existing_requires:
                requires = resolve_requires_previs(prev)
            else:
                requires = not bool(panel.get("no_figures", False))

            raw_prev_mode = str(prev.get("previs_mode") or "").strip().lower()
            if raw_prev_mode in VALID_PREVIS_MODES:
                mode = raw_prev_mode
            elif not requires:
                mode = PREVIS_MODE_NONE
            elif len(chars) >= 2:
                mode = PREVIS_MODE_GROUP
            else:
                mode = PREVIS_MODE_SINGLE

            dir_req = str(prev.get("direction_request") or "").strip() or str(panel.get("direction_request") or "").strip()

            cleaned_prev = {
                k: v
                for k, v in prev.items()
                if k not in ("charA_id", "previs_charA", "charB_id", "previs_charB")
            }
            row: Dict[str, Any] = {
                **cleaned_prev,
                "panel_id": pid,
                "page_id": page_id,
                "character_ids": format_character_ids_csv([c["character_id"] for c in chars]),
                "character_names": format_character_names_display(chars),
                "direction_note": format_panel_direction_note(panel),
                "direction_request": dir_req,
                "requires_previs": requires,
                "needs_previs": requires,
                "previs_mode": mode,
                "previs_all": str(prev.get("previs_all") or "").strip(),
                "staging_mode": str(panel.get("staging_mode") or prev.get("staging_mode") or "").strip(),
                "coupling_mode": str(panel.get("coupling_mode") or prev.get("coupling_mode") or "").strip(),
                "previs_scope": str(panel.get("previs_scope") or prev.get("previs_scope") or "").strip(),
                "interaction_type": str(panel.get("interaction_type") or prev.get("interaction_type") or "").strip(),
                "status": str(prev.get("status") or QUEUE_PENDING).strip() or QUEUE_PENDING,
                "active_job_id": str(prev.get("active_job_id") or "").strip(),
                "updated_at": str(prev.get("updated_at") or "").strip() or utc_now_iso(),
            }
            row["preview_image"] = resolve_queue_preview_image(row, char_rows=panel_char_rows)
            synced_queue.append(row)

    return synced_queue, synced_chars


def build_queue_rows_from_master(
    master: Dict[str, Any],
    existing_rows: Sequence[Dict[str, Any]] = (),
    existing_char_rows: Sequence[Dict[str, Any]] = (),
) -> List[Dict[str, Any]]:
    """Build synchronized 1_Queue rows from canonical master while preserving mobile edits/assets."""
    synced_queue, _ = build_queue_bundle_from_master(
        master,
        existing_rows=existing_rows,
        existing_char_rows=existing_char_rows,
    )
    return synced_queue


def _safe_rel_image_path(rel_path: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise PrevisNotFoundError("画像パスが空です")
    normalized = rel_path.strip().replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized or "\0" in normalized:
        raise ValueError(f"不正な画像相対パスです: {rel_path}")
    parts = [p for p in normalized.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"パストラバーサルは禁止されています: {rel_path}")
    return Path(*parts)


class SheetsClient(abc.ABC):
    """Abstract interface for 4-tab Sheets & Drive image resolution."""

    @abc.abstractmethod
    def get_control(self) -> Dict[str, Any]:
        pass

    @abc.abstractmethod
    def update_control(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        pass

    @abc.abstractmethod
    def list_queue(self) -> List[Dict[str, Any]]:
        pass

    @abc.abstractmethod
    def update_queue_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        pass

    def list_queue_characters(self, panel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """List N-character individual previs rows from 1_Queue_Characters (optionally filtered by panel_id)."""
        return []

    def upsert_queue_character(self, panel_id: str, character_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Insert or update a (panel_id, character_id) row in 1_Queue_Characters."""
        raise NotImplementedError("list_queue_characters / upsert_queue_character is not implemented on this SheetsClient")

    def replace_queue_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        """Replace all data rows in 1_Queue (used on project/episode switch after archival)."""
        raise NotImplementedError("replace_queue_rows is not implemented on this SheetsClient")

    def replace_queue_character_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        """Replace all data rows in 1_Queue_Characters (used on project/episode switch after archival)."""
        raise NotImplementedError("replace_queue_character_rows is not implemented on this SheetsClient")

    def replace_review_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        """Replace all data rows in 2_Review (used on project/episode switch after archival)."""
        raise NotImplementedError("replace_review_rows is not implemented on this SheetsClient")

    @abc.abstractmethod
    def list_reviews(self) -> List[Dict[str, Any]]:
        pass

    @abc.abstractmethod
    def upsert_review_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        pass

    @abc.abstractmethod
    def list_skills(self) -> List[Dict[str, Any]]:
        pass

    @abc.abstractmethod
    def append_skill_candidate(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        pass

    @abc.abstractmethod
    def download_image(self, rel_path: str) -> bytes:
        pass

    @abc.abstractmethod
    def upload_image(self, rel_path: str, content: bytes) -> str:
        pass


class MockSheetsClient(SheetsClient):
    """Offline, file-backed (or in-memory) 4-tab Sheets + Drive simulator.

    Supports restart persistence via `state_path` and local Drive image storage
    under `drive_dir`, requiring zero network access or credentials.
    """

    def __init__(
        self,
        *,
        state_path: Optional[Path] = None,
        drive_dir: Optional[Path] = None,
        initial_data: Optional[Dict[str, Any]] = None,
        fault_injector: Optional[Callable[[str], None]] = None,
    ):
        self.state_path = Path(state_path) if state_path is not None else None
        self.drive_dir = Path(drive_dir) if drive_dir is not None else None
        self._fault_injector = fault_injector
        self._memory_images: Dict[str, bytes] = {}

        if self.state_path is not None and self.state_path.exists():
            self._data = self._normalize_workbook(read_json_file(self.state_path, default_workbook()))
        else:
            base = default_workbook()
            if initial_data:
                base.update(copy.deepcopy(initial_data))
            self._data = self._normalize_workbook(base)
            if self.state_path is not None:
                atomic_write_json(self.state_path, self._data)

    def _normalize_control(self, raw_ctrl: Dict[str, Any]) -> Dict[str, Any]:
        ctrl = {**default_control_row(), **copy.deepcopy(raw_ctrl)}
        req_id = str(ctrl.get("request_id") or "").strip()
        job_id = str(ctrl.get("job_id") or "").strip()
        resolved = req_id or job_id
        ctrl["request_id"] = resolved
        ctrl["job_id"] = resolved
        ctrl["control_id"] = str(ctrl.get("control_id") or CONTROL_ID_MAIN)
        return ctrl

    def _normalize_workbook(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        wb = default_workbook()
        if isinstance(raw, dict):
            if isinstance(raw.get(TAB_QUEUE), list):
                wb[TAB_QUEUE] = copy.deepcopy(raw[TAB_QUEUE])
            if isinstance(raw.get(TAB_QUEUE_CHARACTERS), list):
                wb[TAB_QUEUE_CHARACTERS] = copy.deepcopy(raw[TAB_QUEUE_CHARACTERS])
            if isinstance(raw.get(TAB_REVIEW), list):
                wb[TAB_REVIEW] = copy.deepcopy(raw[TAB_REVIEW])
            if isinstance(raw.get(TAB_SKILL_GEMMA4), list):
                wb[TAB_SKILL_GEMMA4] = copy.deepcopy(raw[TAB_SKILL_GEMMA4])
            if isinstance(raw.get(TAB_CONTROL), dict):
                wb[TAB_CONTROL] = self._normalize_control(raw[TAB_CONTROL])
        return wb

    def _check_fault(self, op_name: str) -> None:
        if self._fault_injector is not None:
            self._fault_injector(op_name)

    def _load(self) -> Dict[str, Any]:
        if self.state_path is not None and self.state_path.exists():
            self._data = self._normalize_workbook(read_json_file(self.state_path, default_workbook()))
        return self._data

    def _persist(self) -> None:
        if self.state_path is not None:
            atomic_write_json(self.state_path, self._data)

    def snapshot(self) -> Dict[str, Any]:
        return copy.deepcopy(self._load())

    def set_queue(self, rows: List[Dict[str, Any]]) -> None:
        wb = self._load()
        wb[TAB_QUEUE] = copy.deepcopy(rows)
        self._persist()

    def set_queue_characters(self, rows: List[Dict[str, Any]]) -> None:
        wb = self._load()
        wb[TAB_QUEUE_CHARACTERS] = copy.deepcopy(rows)
        self._persist()

    def set_reviews(self, rows: List[Dict[str, Any]]) -> None:
        wb = self._load()
        wb[TAB_REVIEW] = copy.deepcopy(rows)
        self._persist()

    def replace_queue_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._check_fault("replace_queue_rows")
        wb = self._load()
        char_rows = wb.get(TAB_QUEUE_CHARACTERS) or []
        wb[TAB_QUEUE] = [normalize_queue_row(copy.deepcopy(r), char_rows=char_rows) for r in rows]
        self._persist()

    def replace_queue_character_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._check_fault("replace_queue_character_rows")
        wb = self._load()
        wb[TAB_QUEUE_CHARACTERS] = [copy.deepcopy(r) for r in rows]
        self._persist()

    def replace_review_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._check_fault("replace_review_rows")
        wb = self._load()
        wb[TAB_REVIEW] = [copy.deepcopy(r) for r in rows]
        self._persist()

    def get_control(self) -> Dict[str, Any]:
        self._check_fault("get_control")
        return copy.deepcopy(self._load()[TAB_CONTROL])

    def update_control(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._check_fault("update_control")
        wb = self._load()
        ctrl = wb[TAB_CONTROL]
        patched = copy.deepcopy(updates)
        if "request_id" in patched and "job_id" not in patched:
            patched["job_id"] = patched["request_id"]
        elif "job_id" in patched and "request_id" not in patched:
            patched["request_id"] = patched["job_id"]
        ctrl.update(patched)
        ctrl["last_updated_at"] = utc_now_iso()
        self._persist()
        return copy.deepcopy(ctrl)

    def list_queue_characters(self, panel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        self._check_fault("list_queue_characters")
        rows = copy.deepcopy(self._load().get(TAB_QUEUE_CHARACTERS) or [])
        if panel_id is None:
            return rows
        pid_clean = str(panel_id).strip()
        return [r for r in rows if str(r.get("panel_id") or "").strip() == pid_clean]

    def upsert_queue_character(self, panel_id: str, character_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._check_fault("upsert_queue_character")
        wb = self._load()
        rows = wb.setdefault(TAB_QUEUE_CHARACTERS, [])
        pid = str(panel_id).strip()
        cid = str(character_id).strip()
        entry_id = str(updates.get("entry_id") or "").strip() or make_queue_character_entry_id(pid, cid)
        patched = copy.deepcopy(updates)
        patched.setdefault("panel_id", pid)
        patched.setdefault("character_id", cid)
        patched.setdefault("entry_id", entry_id)

        for row in rows:
            row_pid = str(row.get("panel_id") or "").strip()
            row_cid = str(row.get("character_id") or "").strip()
            row_eid = str(row.get("entry_id") or "").strip()
            if (row_eid and row_eid == entry_id) or (row_pid == pid and row_cid == cid):
                row.update(patched)
                row["updated_at"] = utc_now_iso()
                self._persist()
                return copy.deepcopy(row)

        new_row = {
            "entry_id": entry_id,
            "panel_id": pid,
            "character_id": cid,
            "character_name": str(patched.get("character_name") or cid),
            "previs_image": str(patched.get("previs_image") or ""),
            **patched,
            "updated_at": utc_now_iso(),
        }
        rows.append(new_row)
        self._persist()
        return copy.deepcopy(new_row)

    def list_queue(self) -> List[Dict[str, Any]]:
        self._check_fault("list_queue")
        wb = self._load()
        char_rows = wb.get(TAB_QUEUE_CHARACTERS) or []
        return [normalize_queue_row(r, char_rows=char_rows) for r in wb[TAB_QUEUE]]

    def update_queue_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._check_fault("update_queue_row")
        wb = self._load()
        char_rows = wb.get(TAB_QUEUE_CHARACTERS) or []
        patched = copy.deepcopy(updates)
        if "requires_previs" in patched and "needs_previs" not in patched:
            patched["needs_previs"] = patched["requires_previs"]
        elif "needs_previs" in patched and "requires_previs" not in patched:
            patched["requires_previs"] = patched["needs_previs"]
        for row in wb[TAB_QUEUE]:
            if row.get("panel_id") == panel_id:
                row.update(patched)
                if "preview_image" not in patched:
                    row["preview_image"] = resolve_queue_preview_image(row, char_rows=char_rows)
                row["updated_at"] = utc_now_iso()
                self._persist()
                return normalize_queue_row(row, char_rows=char_rows)
        new_row = {"panel_id": panel_id, **patched, "updated_at": utc_now_iso()}
        if "preview_image" not in patched:
            new_row["preview_image"] = resolve_queue_preview_image(new_row, char_rows=char_rows)
        wb[TAB_QUEUE].append(new_row)
        self._persist()
        return normalize_queue_row(new_row, char_rows=char_rows)

    def list_reviews(self) -> List[Dict[str, Any]]:
        self._check_fault("list_reviews")
        return copy.deepcopy(self._load()[TAB_REVIEW])

    def upsert_review_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._check_fault("upsert_review_row")
        wb = self._load()
        for row in wb[TAB_REVIEW]:
            if row.get("panel_id") == panel_id:
                row.update(copy.deepcopy(updates))
                row["updated_at"] = utc_now_iso()
                self._persist()
                return copy.deepcopy(row)
        new_row = {"panel_id": panel_id, **copy.deepcopy(updates), "updated_at": utc_now_iso()}
        wb[TAB_REVIEW].append(new_row)
        self._persist()
        return copy.deepcopy(new_row)

    def list_skills(self) -> List[Dict[str, Any]]:
        self._check_fault("list_skills")
        return [normalize_skill_row(r) for r in self._load()[TAB_SKILL_GEMMA4]]

    def append_skill_candidate(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        self._check_fault("append_skill_candidate")
        wb = self._load()
        src_job = candidate.get("source_job_id")
        src_panel = candidate.get("source_panel_id")
        body = candidate.get("rule_body")
        for existing in wb[TAB_SKILL_GEMMA4]:
            if (
                src_job
                and existing.get("source_job_id") == src_job
                and existing.get("source_panel_id") == src_panel
                and existing.get("rule_body") == body
            ):
                return copy.deepcopy(existing)
        row = {
            "rule_id": candidate.get("rule_id") or f"skill_{len(wb[TAB_SKILL_GEMMA4]) + 1:04d}",
            "enabled": False,
            "approval_status": SKILL_CANDIDATE,
            "category": candidate.get("category", "general"),
            "rule_body": body or "",
            "target_skill": candidate.get("target_skill", "Gemma4_Skill"),
            "added_date": candidate.get("added_date") or utc_now_iso()[:10],
            "source_panel_id": src_panel or "",
            "source_job_id": src_job or "",
            "rule_scope": normalize_skill_scope(candidate.get("rule_scope")),
            "scene_tone": normalize_skill_tone(candidate.get("scene_tone")),
        }
        wb[TAB_SKILL_GEMMA4].append(row)
        self._persist()
        return copy.deepcopy(row)

    def download_image(self, rel_path: str) -> bytes:
        self._check_fault("download_image")
        safe_rel = _safe_rel_image_path(rel_path)
        key = safe_rel.as_posix()
        if self.drive_dir is not None:
            full = (self.drive_dir / safe_rel).resolve()
            root = self.drive_dir.resolve()
            try:
                full.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Driveルート外のパスです: {rel_path}") from exc
            if not full.exists() or not full.is_file():
                raise PrevisNotFoundError(f"プリビズ画像が見つかりません: {rel_path}")
            return full.read_bytes()
        if key not in self._memory_images:
            raise PrevisNotFoundError(f"プリビズ画像が見つかりません: {rel_path}")
        return self._memory_images[key]

    def upload_image(self, rel_path: str, content: bytes) -> str:
        self._check_fault("upload_image")
        safe_rel = _safe_rel_image_path(rel_path)
        key = safe_rel.as_posix()
        if self.drive_dir is not None:
            full = (self.drive_dir / safe_rel).resolve()
            root = self.drive_dir.resolve()
            try:
                full.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Driveルート外のパスです: {rel_path}") from exc
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)
            return key
        self._memory_images[key] = bytes(content)
        return key
