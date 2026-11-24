"""Phase 4 pipeline executor: Runpod (bounded parallel) -> SAM (strict serial) ->
MangaGitFlow asset/layer integration -> differential page composition -> Drive upload.

Enforces:
- External generation runs via ExternalCallDispatcher (durable outbox; no duplicate sends).
- Local SAM runs strictly serially (concurrency = 1) to keep the living-room PC quiet.
- Every character layer asset is uploaded through MangaGitFlow HTTP API (/api/asset)
  with filled RGBA PNG + separate mask PNG + saved provenance metadata.
- Canonical master edits happen strictly through MgfBridge.commit_via_working_draft().
- Only pages containing modified panels are composed to PNG and uploaded to Drive.
"""
from __future__ import annotations

import base64
import concurrent.futures
import copy
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from worker.external_api import ExternalCallDispatcher, make_minimal_rgba_png
from worker.gemma4_compiler import build_generation_contracts_for_panel, is_layer_asset_locked
from worker.mgf_bridge import MgfBridge
from worker.page_renderer import BasePageRenderer, MockPageRenderer, export_panel_psds
from worker.runpod_client import build_panel_generation_payload
from worker.sam_segmenter import BasePanelSegmenter, MockSamSegmenter, SegmentationResult
from worker.sheets_client import (
    SheetsClient,
    collect_panel_character_previs,
    parse_character_ids_csv,
    resolve_previs_mode,
)
from worker.state_store import atomic_write_json, utc_now_iso


def _sanitize_asset_token(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "").strip())
    return cleaned.strip("_") or "item"


class LockedAssetProtectionError(ValueError):
    """Raised when an operation would overwrite locked character assets outside target scope."""


def resolve_panel_character_ids(
    row: Dict[str, Any],
    panel: Dict[str, Any],
    char_rows: Sequence[Dict[str, Any]] = (),
) -> List[str]:
    """Resolve ordered N character IDs for a panel from 1_Queue_Characters, 1_Queue, and master panel."""
    if panel.get("no_figures"):
        return []
    out: List[str] = []

    def _add(raw: Any) -> None:
        cid = str(raw or "").strip()
        if cid and cid not in out:
            out.append(cid)

    for entry in collect_panel_character_previs(row, char_rows):
        _add(entry.get("character_id"))
    for cid in parse_character_ids_csv(row.get("character_ids")):
        _add(cid)
    for key in ("charA_id", "charB_id"):
        _add(row.get(key))
    for cid in panel.get("character_ids") or []:
        _add(cid)
    _add((panel.get("visual") or {}).get("character"))
    for layer in panel.get("layers") or []:
        if isinstance(layer, dict) and layer.get("type") == "character":
            _add(layer.get("character_id"))
    return out or ["character_01"]


def decode_generated_png_bytes(output: Dict[str, Any]) -> bytes:
    b64 = output.get("image_b64")
    if isinstance(b64, str) and b64:
        clean = b64.split(",", 1)[1] if "," in b64 else b64
        return base64.b64decode(clean)
    return make_minimal_rgba_png(32, 32)


def apply_segmented_panel_to_master(
    panel: Dict[str, Any],
    *,
    uploaded_refs: Sequence[Dict[str, Any]],
    uploaded_char_layers: Sequence[Dict[str, Any]],
    primary_asset_file: Optional[str],
    upsert_ref_fn: Callable[[Dict[str, Any], Dict[str, Any]], None],
    allow_locked_regen: bool = False,
    allow_locked_character_ids: Optional[Sequence[str]] = None,
) -> None:
    """Apply reference assets, locked character asset, and segmented character layers to a panel dict.

    When `allow_locked_regen=False`, any existing `locked: True` asset or character layer is strictly
    preserved unless its `character_id` is explicitly listed in `allow_locked_character_ids`.
    """
    for ref in uploaded_refs:
        upsert_ref_fn(panel, ref)

    if panel.get("no_figures"):
        return

    allow_cids = {str(c).strip() for c in (allow_locked_character_ids or ()) if str(c).strip()}
    existing_panel_asset = panel.get("asset") if isinstance(panel.get("asset"), dict) else {}
    panel_asset_locked = bool(existing_panel_asset.get("locked") is True and existing_panel_asset.get("file"))
    primary_cid = str((panel.get("visual") or {}).get("character") or "").strip()

    existing_layers = panel.get("layers") if isinstance(panel.get("layers"), list) else []
    preserved_bg_layers = [l for l in existing_layers if isinstance(l, dict) and l.get("type") == "background"]
    if not preserved_bg_layers:
        bg_transform = (panel.get("background") or {}).get("transform") or {
            "x": 0.0,
            "y": 0.0,
            "scale": 1.0,
            "flip": False,
            "z": 0,
        }
        preserved_bg_layers = [
            {
                "id": "background",
                "type": "background",
                "transform": dict(bg_transform),
                "clip": "panel",
            }
        ]

    if not uploaded_char_layers and not primary_asset_file:
        return

    existing_char_layers = [l for l in existing_layers if isinstance(l, dict) and l.get("type") == "character"]
    existing_by_cid = {
        str(l.get("character_id") or "").strip(): copy.deepcopy(l)
        for l in existing_char_layers
        if str(l.get("character_id") or "").strip()
    }
    generated_by_cid: Dict[str, Dict[str, Any]] = {}
    for cl in uploaded_char_layers:
        cid = str(cl["character_id"]).strip()
        if cid:
            generated_by_cid[cid] = cl

    primary_generated = bool(primary_cid and primary_cid in generated_by_cid)
    can_update_panel_asset = (
        not panel_asset_locked
        or allow_locked_regen
        or (bool(primary_cid) and primary_cid in allow_cids and (primary_generated or not existing_char_layers))
    )
    if primary_asset_file and can_update_panel_asset:
        panel["asset"] = {
            "source": "manual",
            "locked": True,
            "file": primary_asset_file,
        }

    char_layer_entries: List[Dict[str, Any]] = []
    used_ids = {str(l.get("id") or "") for l in preserved_bg_layers}

    # Preserve ordering of existing kept/locked layers while merging newly generated layers
    ordered_merge_cids: List[str] = []
    for ex_layer in existing_char_layers:
        ex_cid = str(ex_layer.get("character_id") or "").strip()
        if not ex_cid or ex_cid in ordered_merge_cids:
            continue
        is_locked = is_layer_asset_locked(panel, ex_layer)
        if is_locked or ex_cid in generated_by_cid:
            ordered_merge_cids.append(ex_cid)
    for cl in uploaded_char_layers:
        cid = str(cl["character_id"]).strip()
        if cid and cid not in ordered_merge_cids:
            ordered_merge_cids.append(cid)

    for idx, cid in enumerate(ordered_merge_cids):
        existing_layer = existing_by_cid.get(cid)
        cid_allowed = allow_locked_regen or (cid in allow_cids)
        if (
            not cid_allowed
            and existing_layer is not None
            and is_layer_asset_locked(panel, existing_layer)
        ):
            kept = copy.deepcopy(existing_layer)
            kept["asset_locked"] = True
            lid = str(kept.get("id") or f"character_{_sanitize_asset_token(cid)}")[:80]
            base_id = lid
            suffix = 2
            while lid in used_ids:
                lid = f"{base_id[:72]}_{suffix}"
                suffix += 1
            used_ids.add(lid)
            kept["id"] = lid
            char_layer_entries.append(kept)
            continue

        cl = generated_by_cid.get(cid)
        if cl is None:
            if existing_layer is not None and is_layer_asset_locked(panel, existing_layer):
                kept = copy.deepcopy(existing_layer)
                kept["asset_locked"] = True
                lid = str(kept.get("id") or f"character_{_sanitize_asset_token(cid)}")[:80]
                used_ids.add(lid)
                kept["id"] = lid
                char_layer_entries.append(kept)
            continue
        base_id = _sanitize_asset_token(cl.get("layer_id") or f"character_{cid}")[:80]
        lid = base_id
        suffix = 2
        while lid in used_ids:
            lid = f"{base_id[:72]}_{suffix}"
            suffix += 1
        used_ids.add(lid)

        default_z = (existing_layer.get("transform") or {}).get("z") if existing_layer else None
        transform = dict(
            cl.get("transform")
            or (existing_layer.get("transform") if isinstance((existing_layer or {}).get("transform"), dict) else None)
            or {"x": 0.5, "y": 0.0, "scale": 1.0, "flip": False, "z": default_z or (idx + 1)}
        )
        if default_z is not None:
            transform["z"] = default_z
        elif "z" not in transform:
            transform["z"] = idx + 1

        entry: Dict[str, Any] = {
            "id": lid,
            "type": "character",
            "character_id": cid,
            "source": "primary" if (existing_layer and existing_layer.get("source") == "primary") else "manual",
            "asset": cl["asset_file"],
            "transform": transform,
            "clip": "panel",
            "locked": bool((existing_layer or {}).get("locked", False)),
            "asset_locked": True,
            "frame_aligned": bool(cl.get("frame_aligned", True)),
        }
        if cl.get("has_occlusion"):
            entry["has_occlusion"] = True
            if cl.get("group_id"):
                entry["group_id"] = _sanitize_asset_token(str(cl["group_id"]))[:80]
        char_layer_entries.append(entry)

    if char_layer_entries:
        panel["layers"] = preserved_bg_layers + char_layer_entries


class Phase4PipelineExecutor:
    """Orchestrates Runpod (parallel) -> SAM (serial) -> MangaGitFlow -> Page PNG -> Drive."""

    def __init__(
        self,
        *,
        project_dir: Path,
        sheets: SheetsClient,
        mgf: MgfBridge,
        dispatcher: ExternalCallDispatcher,
        segmenter: Optional[BasePanelSegmenter] = None,
        page_renderer: Optional[BasePageRenderer] = None,
        character_sheets: Optional[Dict[str, Path]] = None,
        runpod_max_workers: int = 3,
        render_scale: float = 2.0,
        render_locale: str = "ja",
        export_psd: bool = False,
        heartbeat_fn: Optional[Callable[[], None]] = None,
    ):
        self.project_dir = Path(project_dir)
        self.sheets = sheets
        self.mgf = mgf
        self.dispatcher = dispatcher
        self.segmenter = segmenter or MockSamSegmenter()
        self.page_renderer = page_renderer or MockPageRenderer()
        self.character_sheets = dict(character_sheets or {})
        self.runpod_max_workers = max(1, int(runpod_max_workers))
        self.render_scale = float(render_scale)
        self.render_locale = str(render_locale)
        self.export_psd = bool(export_psd)
        self._heartbeat = heartbeat_fn or (lambda: None)

    def _save_sam_provenance(
        self,
        *,
        job_id: str,
        panel_id: str,
        seg: SegmentationResult,
        uploaded_layers: List[Dict[str, Any]],
        ext_request_id: Optional[str],
    ) -> str:
        prov_dir = self.project_dir / ".manga" / "sam_provenance"
        safe_job = _sanitize_asset_token(job_id[-12:])
        prov_path = prov_dir / f"{_sanitize_asset_token(panel_id)}_{safe_job}.json"
        record = {
            "panel_id": panel_id,
            "job_id": job_id,
            "ext_request_id": ext_request_id,
            "source_sha256": seg.source_sha256,
            "model": seg.model,
            "metrics": seg.metrics,
            "provenance": seg.provenance,
            "layers": uploaded_layers,
            "created_at": utc_now_iso(),
        }
        atomic_write_json(prov_path, record)
        return str(prov_path)

    def generate_and_segment_batch(
        self,
        *,
        job_id: str,
        call_prefix: str,
        master: Dict[str, Any],
        items: Sequence[Dict[str, Any]],
        provider: str = "runpod_qwen_edit",
        allow_locked_regen: bool = False,
        allow_locked_character_ids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Execute bounded-parallel Runpod generation followed by strictly serial local SAM cutout.

        Uses `build_generation_contracts_for_panel()` so:
        - `coupling_mode == "separated"` dispatches one generation + single-char SAM per character_id.
        - `coupling_mode == "coupled"` dispatches one unified panel generation + multi-char SAM split.
        - Locked panels/layers are preserved when `allow_locked_regen=False`, unless explicitly unlocked
          per character ID via `allow_locked_character_ids` or `item["allow_locked_character_ids"]`.
        """
        if not items:
            return {}

        def _ref_key(ref: Dict[str, Any]) -> str:
            return str(ref.get("id") or ref.get("path") or "")

        # Resolve per-panel generation contracts upfront
        panel_plans: List[Dict[str, Any]] = []
        dispatch_units: List[Dict[str, Any]] = []

        for item in items:
            pid = str(item["panel_id"])
            panel = item["panel"]
            row = item.get("row") or {}
            uploaded_refs = list(item.get("uploaded_refs") or [])
            ref_bytes_list = list(item.get("ref_image_bytes") or [])

            ref_bytes_map: Dict[str, bytes] = {}
            for idx, r_meta in enumerate(uploaded_refs):
                if isinstance(r_meta, dict) and idx < len(ref_bytes_list) and ref_bytes_list[idx]:
                    for key_field in ("id", "path"):
                        rk = str(r_meta.get(key_field) or "")
                        if rk:
                            ref_bytes_map[rk] = ref_bytes_list[idx]

            effective_panel = copy.deepcopy(panel)
            existing_refs = list(effective_panel.get("reference_assets") or [])
            merged_refs: List[Dict[str, Any]] = []
            seen_ref_keys: set[str] = set()
            for r in [*uploaded_refs, *existing_refs]:
                if not isinstance(r, dict):
                    continue
                rk = _ref_key(r)
                if rk and rk in seen_ref_keys:
                    continue
                if rk:
                    seen_ref_keys.add(rk)
                merged_refs.append(r)
            effective_panel["reference_assets"] = merged_refs

            previs_mode = str(item.get("previs_mode") or (resolve_previs_mode(row) if row else "")).strip()
            explicit_coupling = str(
                item.get("coupling_mode") or row.get("coupling_mode") or effective_panel.get("coupling_mode") or ""
            ).strip() or None

            if effective_panel.get("no_figures"):
                contracts = [
                    {
                        "panel_id": pid,
                        "scope": "panel",
                        "character_id": "",
                        "character_ids": [],
                        "visual_prompt": "",
                        "reference_assets": uploaded_refs,
                        "coupling_mode": explicit_coupling or "coupled",
                        "locked": False,
                    }
                ]
            else:
                contracts = build_generation_contracts_for_panel(
                    effective_panel,
                    previs_mode=previs_mode,
                    coupling_mode=explicit_coupling,
                    character_ids=item["character_ids"],
                )
                if not contracts:
                    contracts = [
                        {
                            "panel_id": pid,
                            "scope": "panel",
                            "character_id": "",
                            "character_ids": list(item["character_ids"]),
                            "visual_prompt": str((effective_panel.get("visual") or {}).get("prompt") or ""),
                            "reference_assets": uploaded_refs,
                            "coupling_mode": explicit_coupling or "coupled",
                            "locked": False,
                        }
                    ]

            is_separated_multi = (
                len(contracts) >= 2
                and all(c.get("scope") == "character" for c in contracts)
            )
            dir_req = str(
                item.get("direction_request")
                or row.get("direction_request")
                or panel.get("direction_request")
                or ""
            ).strip()

            raw_item_cids = item.get("allow_locked_character_ids")
            item_allow_all = bool(allow_locked_regen or item.get("allow_locked_regen") is True or raw_item_cids == "__ALL__")
            effective_raw_cids = raw_item_cids if (raw_item_cids is not None and raw_item_cids != "__ALL__") else allow_locked_character_ids
            item_allow_cids = {str(c).strip() for c in (effective_raw_cids or ()) if str(c).strip()}

            locked_existing_cids: List[str] = []
            for lyr in panel.get("layers") or []:
                if isinstance(lyr, dict) and is_layer_asset_locked(panel, lyr):
                    lc = str(lyr.get("character_id") or "").strip()
                    if lc and lc not in locked_existing_cids:
                        locked_existing_cids.append(lc)
            p_asset = panel.get("asset") if isinstance(panel.get("asset"), dict) else {}
            if p_asset.get("locked") is True and p_asset.get("file"):
                pcid = str((panel.get("visual") or {}).get("character") or "").strip()
                if pcid and pcid not in locked_existing_cids:
                    locked_existing_cids.append(pcid)

            unit_ids_for_panel: List[str] = []
            skipped_locked_cids: List[str] = []
            for contract in contracts:
                cid = str(contract.get("character_id") or "").strip()
                scope = str(contract.get("scope") or "panel")
                if scope == "panel":
                    protected_others = [lc for lc in locked_existing_cids if lc not in item_allow_cids]
                    if not item_allow_all and item_allow_cids and protected_others:
                        raise LockedAssetProtectionError(
                            f"{pid}: coupling_mode='{contract.get('coupling_mode', 'coupled')}' のコマで特定キャラのみ"
                            f" ({','.join(sorted(item_allow_cids))}) 指定されましたが、同一コマに保護対象の確定済み(locked)キャラ"
                            f" ({','.join(protected_others)}) がいます。他キャラの無断再生成を防ぐため停止しました。"
                            "全キャラを再生成する場合は ALL を指定するか、separated に切り替えてください。"
                        )
                    all_panel_cids = [str(c).strip() for c in (contract.get("character_ids") or ()) if str(c).strip()]
                    can_unlock_panel = item_allow_all or (
                        bool(item_allow_cids) and (not locked_existing_cids or not protected_others)
                    )
                    if contract.get("locked") and not can_unlock_panel:
                        skipped_locked_cids.extend(all_panel_cids or ([cid] if cid else [pid]))
                        continue
                else:
                    is_cid_allowed = item_allow_all or (bool(cid) and cid in item_allow_cids)
                    if contract.get("locked") and not is_cid_allowed:
                        if cid:
                            skipped_locked_cids.append(cid)
                        continue

                unit_id = f"{pid}:{cid}" if (is_separated_multi and cid) else pid
                call_key = f"{call_prefix}:{pid}:{cid}" if (is_separated_multi and cid) else f"{call_prefix}:{pid}"
                unit_refs = list(contract.get("reference_assets") or [])
                unit_ref_bytes = [
                    ref_bytes_map.get(str(r.get("id") or ""))
                    or ref_bytes_map.get(str(r.get("path") or ""))
                    or b""
                    for r in unit_refs
                ]

                # Preserve legacy fallback if contract refs had no matching bytes (e.g. non-uploaded panel refs)
                if not any(unit_ref_bytes) and ref_bytes_list and contract.get("scope") == "panel":
                    unit_refs = uploaded_refs
                    unit_ref_bytes = ref_bytes_list

                single_iso = (
                    contract.get("scope") == "character"
                    and str(contract.get("coupling_mode") or "") == "separated"
                )
                detail_override = (
                    str(contract.get("visual_prompt") or "").strip()
                    if (single_iso and contract.get("visual_prompt") and not item.get("prompt_override"))
                    else None
                )

                unit_ids_for_panel.append(unit_id)
                dispatch_units.append(
                    {
                        "unit_id": unit_id,
                        "call_key": call_key,
                        "panel_id": pid,
                        "page_id": item["page_id"],
                        "panel": panel,
                        "row": row,
                        "contract": contract,
                        "character_ids": list(contract.get("character_ids") or item["character_ids"]),
                        "uploaded_refs": unit_refs,
                        "ref_image_bytes": unit_ref_bytes,
                        "direction_request": dir_req,
                        "previs_mode": previs_mode,
                        "decision": item.get("decision"),
                        "revision_instruction": str(item.get("revision_instruction") or ""),
                        "prompt_override": item.get("prompt_override"),
                        "negative_prompt_override": item.get("negative_prompt_override"),
                        "detail_prompt_override": detail_override,
                        "single_character_isolation": single_iso,
                        "seed_override": item.get("seed_override"),
                    }
                )

            panel_plans.append(
                {
                    "item": item,
                    "panel_id": pid,
                    "unit_ids": unit_ids_for_panel,
                    "skipped_locked_cids": skipped_locked_cids,
                    "contracts": contracts,
                    "allow_locked_regen": item_allow_all,
                    "allow_locked_character_ids": sorted(item_allow_cids),
                }
            )

        # Stage 1: Bounded-parallel external generation via durable outbox
        def _dispatch_unit(unit: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
            pid = unit["panel_id"]
            payload = build_panel_generation_payload(
                master=master,
                panel=unit["panel"],
                panel_id=pid,
                character_ids=unit["character_ids"],
                uploaded_refs=unit["uploaded_refs"],
                ref_image_bytes=unit["ref_image_bytes"],
                character_sheets=self.character_sheets,
                revision_instruction=unit["revision_instruction"],
                direction_request=unit["direction_request"],
                previs_mode=unit["previs_mode"],
                decision=unit["decision"],
                prompt_override=unit["prompt_override"],
                negative_prompt_override=unit["negative_prompt_override"],
                detail_prompt_override=unit["detail_prompt_override"],
                single_character_isolation=unit["single_character_isolation"],
                seed_override=unit["seed_override"],
            )
            ext_result = self.dispatcher.execute_call(
                job_id=job_id,
                call_key=unit["call_key"],
                provider=provider,
                panel_id=pid,
                payload=payload,
            )
            return unit["unit_id"], ext_result

        ext_results: Dict[str, Dict[str, Any]] = {}
        worker_count = min(self.runpod_max_workers, max(1, len(dispatch_units)))
        if worker_count <= 1:
            for unit in dispatch_units:
                self._heartbeat()
                uid, res = _dispatch_unit(unit)
                ext_results[uid] = res
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
                future_map = {pool.submit(_dispatch_unit, unit): unit["unit_id"] for unit in dispatch_units}
                for fut in concurrent.futures.as_completed(future_map):
                    self._heartbeat()
                    uid, res = fut.result()
                    ext_results[uid] = res

        # Stage 2: Strictly serial local SAM cutout + MangaGitFlow /api/asset upload
        unit_by_id = {u["unit_id"]: u for u in dispatch_units}
        job_suffix = _sanitize_asset_token(job_id[-8:])
        unit_outputs: Dict[str, Dict[str, Any]] = {}

        for unit in dispatch_units:
            self._heartbeat()
            uid = unit["unit_id"]
            pid = unit["panel_id"]
            panel = unit["panel"]
            contract = unit["contract"]
            ext_res = ext_results[uid]
            raw_png_bytes = decode_generated_png_bytes(ext_res.get("output") or {})

            if panel.get("no_figures"):
                unit_outputs[uid] = {
                    "asset_file": None,
                    "character_layers": [],
                    "png_bytes": raw_png_bytes,
                    "request_id": ext_res.get("request_id"),
                    "sam_model": None,
                    "sam_metrics": None,
                    "seg_res": None,
                }
                continue

            seg_res = self.segmenter.segment_panel(
                raw_png_bytes,
                panel_id=pid,
                character_ids=unit["character_ids"],
            )

            uploaded_layers: List[Dict[str, Any]] = []
            is_coupled_multi = (
                str(contract.get("coupling_mode") or "") == "coupled"
                and contract.get("scope") == "panel"
                and len(seg_res.character_layers) >= 2
            )
            safe_pid = _sanitize_asset_token(pid)
            for idx, cutout in enumerate(seg_res.character_layers):
                safe_cid = _sanitize_asset_token(cutout.character_id)
                asset_name = f"worker_{safe_pid}_{safe_cid}_{job_suffix}.png"
                mask_name = f"worker_{safe_pid}_{safe_cid}_{job_suffix}_mask.png"

                uploaded_char = self.mgf.upload_asset(cutout.rgba_png_bytes, name=asset_name, role="character")
                uploaded_mask = self.mgf.upload_asset(cutout.mask_png_bytes, name=mask_name, role="background")
                has_occ = False if (contract.get("scope") == "character" and contract.get("coupling_mode") == "separated") else bool(cutout.has_occlusion or is_coupled_multi)
                uploaded_layers.append(
                    {
                        "character_id": cutout.character_id,
                        "layer_id": cutout.layer_id,
                        "asset_file": uploaded_char["file"],
                        "mask_file": uploaded_mask["file"],
                        "foreground_ratio": cutout.foreground_ratio,
                        "has_occlusion": has_occ,
                        "overlap_pixels": cutout.overlap_pixels if has_occ else 0,
                        "group_id": (cutout.group_id or f"grp_{safe_pid}") if has_occ else None,
                        "transform": cutout.transform,
                        "frame_aligned": cutout.frame_aligned,
                        "z": idx + 1,
                    }
                )

            unit_outputs[uid] = {
                "asset_file": uploaded_layers[0]["asset_file"] if uploaded_layers else None,
                "character_layers": uploaded_layers,
                "png_bytes": seg_res.character_layers[0].rgba_png_bytes if seg_res.character_layers else raw_png_bytes,
                "request_id": ext_res.get("request_id"),
                "sam_model": seg_res.model,
                "sam_metrics": seg_res.metrics,
                "seg_res": seg_res,
            }

        # Aggregate per-panel updates while preserving locked layers and layer ordering
        panel_updates: Dict[str, Dict[str, Any]] = {}
        for plan in panel_plans:
            item = plan["item"]
            pid = plan["panel_id"]
            panel = item["panel"]

            if panel.get("no_figures"):
                uout = unit_outputs[plan["unit_ids"][0]]
                panel_updates[pid] = {
                    "page_id": item["page_id"],
                    "refs": item["uploaded_refs"],
                    "asset_file": None,
                    "character_layers": [],
                    "png_bytes": uout["png_bytes"],
                    "request_id": uout["request_id"],
                    "sam_provenance": None,
                    "skipped_locked": False,
                }
                continue

            all_layers: List[Dict[str, Any]] = []
            ext_req_ids: List[str] = []
            sam_models: List[str] = []
            first_png: Optional[bytes] = None
            last_seg_res = None

            existing_z_by_cid = {
                str(l.get("character_id") or "").strip(): (l.get("transform") or {}).get("z")
                for l in (panel.get("layers") or [])
                if isinstance(l, dict) and l.get("type") == "character" and str(l.get("character_id") or "").strip()
            }

            for idx, uid in enumerate(plan["unit_ids"]):
                uout = unit_outputs[uid]
                if uout.get("request_id"):
                    ext_req_ids.append(str(uout["request_id"]))
                if uout.get("sam_model"):
                    sam_models.append(str(uout["sam_model"]))
                if first_png is None and uout.get("png_bytes"):
                    first_png = uout["png_bytes"]
                if uout.get("seg_res") is not None:
                    last_seg_res = uout["seg_res"]
                for layer_entry in uout["character_layers"]:
                    layer_copy = dict(layer_entry)
                    l_cid = str(layer_copy.get("character_id") or "").strip()
                    existing_z = existing_z_by_cid.get(l_cid)
                    layer_copy["z"] = existing_z if existing_z is not None else (len(all_layers) + 1)
                    all_layers.append(layer_copy)

            if not plan["unit_ids"] and plan["skipped_locked_cids"]:
                # Entire panel was locked and skipped
                existing_asset_file = (panel.get("asset") or {}).get("file")
                panel_updates[pid] = {
                    "page_id": item["page_id"],
                    "refs": item["uploaded_refs"],
                    "asset_file": existing_asset_file,
                    "character_layers": [],
                    "png_bytes": make_minimal_rgba_png(16, 16),
                    "request_id": None,
                    "sam_model": "skipped_locked",
                    "sam_provenance": None,
                    "skipped_locked": True,
                    "skipped_locked_cids": list(plan["skipped_locked_cids"]),
                    "allow_locked_regen": plan["allow_locked_regen"],
                    "allow_locked_character_ids": plan["allow_locked_character_ids"],
                }
                continue

            primary_asset_file = all_layers[0]["asset_file"] if all_layers else None
            prov_path = None
            if last_seg_res is not None:
                prov_path = self._save_sam_provenance(
                    job_id=job_id,
                    panel_id=pid,
                    seg=last_seg_res,
                    uploaded_layers=all_layers,
                    ext_request_id=",".join(ext_req_ids) if ext_req_ids else None,
                )

            panel_updates[pid] = {
                "page_id": item["page_id"],
                "refs": item["uploaded_refs"],
                "asset_file": primary_asset_file,
                "character_layers": all_layers,
                "png_bytes": first_png or make_minimal_rgba_png(16, 16),
                "request_id": ext_req_ids[0] if len(ext_req_ids) == 1 else ",".join(ext_req_ids),
                "ext_request_ids": ext_req_ids,
                "sam_model": sam_models[0] if sam_models else "none",
                "sam_metrics": last_seg_res.metrics if last_seg_res else {},
                "sam_provenance": prov_path,
                "skipped_locked": False,
                "skipped_locked_cids": list(plan["skipped_locked_cids"]),
                "allow_locked_regen": plan["allow_locked_regen"],
                "allow_locked_character_ids": plan["allow_locked_character_ids"],
                "generation_contracts": [
                    {
                        "scope": c.get("scope"),
                        "coupling_mode": c.get("coupling_mode"),
                        "character_id": c.get("character_id"),
                        "character_ids": c.get("character_ids"),
                        "locked": c.get("locked"),
                    }
                    for c in plan["contracts"]
                ],
            }

        return panel_updates

    def render_and_upload_affected_pages(
        self,
        *,
        job_id: str,
        revision_id: Optional[str],
        master: Dict[str, Any],
        panel_to_page: Dict[str, str],
        return_page_bytes: bool = False,
    ) -> Dict[str, Any]:
        """Compose only affected pages to PNG (and optional PSD) and upload to Drive."""
        affected_page_ids = list(dict.fromkeys(str(pg) for pg in panel_to_page.values() if str(pg).strip()))
        if not affected_page_ids:
            empty: Dict[str, Any] = {
                "rendered_pages": {},
                "uploaded_page_files": {},
                "uploaded_panel_previews": {},
                "psd_files": {},
            }
            if return_page_bytes:
                empty["page_png_bytes"] = {}
            return empty

        self._heartbeat()
        rendered_pages = self.page_renderer.render_pages(
            page_ids=affected_page_ids,
            master=master,
            project_dir=self.project_dir,
            mgf_url=self.mgf.base_url,
            scale=self.render_scale,
            locale=self.render_locale,
        )

        tag = _sanitize_asset_token(revision_id or job_id[-8:])
        uploaded_page_files: Dict[str, str] = {}
        for page_id, page_png in rendered_pages.items():
            page_rel = f"2_Review_Images/page_{_sanitize_asset_token(page_id)}_{tag}.png"
            uploaded_page_files[page_id] = self.sheets.upload_image(page_rel, page_png)

        uploaded_panel_previews: Dict[str, str] = {}
        for panel_id, page_id in panel_to_page.items():
            page_png = rendered_pages.get(page_id)
            if not page_png:
                continue
            review_rel = f"2_Review_Images/{panel_id}_{tag}.png"
            uploaded_panel_previews[panel_id] = self.sheets.upload_image(review_rel, page_png)

        psd_files: Dict[str, str] = {}
        if self.export_psd:
            psd_files = export_panel_psds(
                master=master,
                panel_ids=list(panel_to_page.keys()),
                project_dir=self.project_dir,
            )

        out: Dict[str, Any] = {
            "rendered_pages": {pid: len(buf) for pid, buf in rendered_pages.items()},
            "uploaded_page_files": uploaded_page_files,
            "uploaded_panel_previews": uploaded_panel_previews,
            "psd_files": psd_files,
        }
        if return_page_bytes:
            out["page_png_bytes"] = rendered_pages
        return out
