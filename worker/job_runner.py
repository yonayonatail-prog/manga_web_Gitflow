"""Headless Sheets-polling job runner for MangaGitFlow.

Enforces:
- Single active worker via cross-process WorkerLock (.manga/worker.lock).
- Strict HTTP-API-only writes to MangaGitFlow (no direct file edits to master/script.json
  or .manga/working-draft.json).
- Safe stop with FAILED + error_code='DRAFT_CONFLICT' (no auto-retry, no overwrite)
  whenever a Working Draft conflict occurs.
- Explicit character_id validation (1_Queue_Characters + panel character_ids) for character
  previs images to prevent accidental mis-assignment across arbitrary cast sizes.
- Idempotency by unique request_id (4_Control.request_id) backed by WorkerStateStore.
- Durable external API outbox recording dispatch state and request_id, forbidding
  unconditional resubmission of uncertain jobs across restarts.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from worker.external_api import (
    ExternalApiClient,
    ExternalApiDefiniteError,
    ExternalApiUncertainError,
    ExternalCallDispatcher,
    MockExternalApiClient,
    make_minimal_rgba_png,
)
from worker.gemma4_compiler import is_layer_asset_locked
from worker.mgf_bridge import DraftConflictError, MgfApiError, MgfBridge, MgfBridgeError, MgfBusyError
from worker.page_renderer import BasePageRenderer, HeadlessChromePageRenderer, MockPageRenderer, PageRenderError
from worker.pipeline_executor import (
    LockedAssetProtectionError,
    Phase4PipelineExecutor,
    apply_segmented_panel_to_master,
    resolve_panel_character_ids,
)
from worker.sam_segmenter import BasePanelSegmenter, LocalSamSegmenter, MockSamSegmenter, SegmentationError
from worker.sheets_client import (
    AuthExpiredError,
    DECISION_LAYOUT_ONLY,
    DECISION_OK,
    DECISION_PREVIS,
    DECISION_REGEN,
    ERR_AUTH_EXPIRED,
    ERR_DRAFT_CONFLICT,
    ERR_EXTERNAL_API_FAILED,
    ERR_EXTERNAL_API_UNCERTAIN,
    ERR_INVALID_TRIGGER,
    ERR_MGF_API_ERROR,
    ERR_MGF_BUSY,
    ERR_MISSING_REQUEST_ID,
    ERR_PAGE_RENDER_ERROR,
    ERR_PREVIS_NOT_FOUND,
    ERR_SAM_SEGMENTATION_ERROR,
    ERR_SHEETS_API_ERROR,
    ERR_VALIDATION_ERROR,
    ERR_WORKER_CRASHED,
    MockSheetsClient,
    PrevisNotFoundError,
    QUEUE_DONE,
    QUEUE_FAILED,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    QUEUE_READY,
    STATUS_AWAITING_APPROVAL,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_IDLE,
    STATUS_PROCESSING,
    STATUS_QUEUED,
    SheetsApiError,
    SheetsClient,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_EXTRACT_SKILLS,
    TRIGGER_IDLE,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_GEMMA4,
    TRIGGER_RUN_GEMMA4_REVISION,
    TRIGGER_RUN_REBUILD,
    TRIGGER_SYNC_MASTER,
    build_queue_bundle_from_master,
    build_queue_rows_from_master,
    collect_panel_character_previs,
    evaluate_queue_ready,
    format_character_ids_csv,
    format_character_names_display,
    format_panel_direction_note,
    parse_character_ids_csv,
    parse_review_target_characters,
    resolve_panel_characters_from_master,
    resolve_previs_mode,
    resolve_queue_preview_image,
)
from worker.state_store import (
    WorkerAlreadyRunningError,
    WorkerLock,
    WorkerStateStore,
    atomic_write_json,
    read_json_file,
    stable_digest,
    utc_now_iso,
)


SUPPORTED_TRIGGERS = {
    TRIGGER_RUN_ENDPOINT,
    TRIGGER_RUN_REBUILD,
    TRIGGER_RUN_GEMMA4,
    TRIGGER_RUN_GEMMA4_REVISION,
    TRIGGER_APPROVE_DRAFT,
    TRIGGER_REJECT_DRAFT,
    TRIGGER_SYNC_MASTER,
    TRIGGER_EXTRACT_SKILLS,
}

REVIEW_SKILL_MAP = {
    "今回のみ": "none",
    "Gemma4_Skill": "prompt_generation",
    "Neon_Skill": "name_layout",
    "Shared_Neon_Gemma4": "visual_direction",
}


def _derive_revision_seed(base_seed: int, job_id: str, panel_id: str) -> int:
    """Derive a deterministic varied seed for regeneration requests so retries don't clone identical pixels."""
    digest = hashlib.sha256(f"{base_seed}:{job_id}:{panel_id}".encode("utf-8")).hexdigest()
    offset = (int(digest[:8], 16) % 900000) + 1
    return (int(base_seed) + offset) % 2147483647


class ValidationError(RuntimeError):
    """Non-retryable input/data validation error."""

    def __init__(self, message: str):
        super().__init__(message)
        self.error_code = ERR_VALIDATION_ERROR
        self.retryable = False


def _find_panel(master: Dict[str, Any], panel_id: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    for page in master.get("pages") or []:
        for panel in page.get("panels") or []:
            if panel.get("id") == panel_id:
                return page, panel
    return None


def _upsert_reference_asset(panel: Dict[str, Any], ref_record: Dict[str, Any]) -> None:
    refs = panel.setdefault("reference_assets", [])
    for idx, existing in enumerate(refs):
        if existing.get("id") == ref_record["id"]:
            refs[idx] = {**existing, **ref_record}
            return
    refs.append(ref_record)


def _control_request_id(control: Dict[str, Any]) -> str:
    return str(control.get("request_id") or control.get("job_id") or "").strip()


class JobRunner:
    """Pull-based polling worker bridging 4-tab Sheets and MangaGitFlow HTTP API."""

    def __init__(
        self,
        *,
        project_dir: Path,
        sheets: SheetsClient,
        mgf: MgfBridge,
        external_api: Optional[ExternalApiClient] = None,
        gemma4_client: Optional[Any] = None,
        gemma4_revision_client: Optional[Any] = None,
        segmenter: Optional[BasePanelSegmenter] = None,
        page_renderer: Optional[BasePageRenderer] = None,
        character_sheets: Optional[Dict[str, Path]] = None,
        state_store: Optional[WorkerStateStore] = None,
        gemma4_state_store: Optional[Any] = None,
        worker_lock: Optional[WorkerLock] = None,
        max_retries: int = 2,
        poll_interval_seconds: float = 10.0,
        build_timeout_seconds: float = 120.0,
        external_poll_interval: float = 0.05,
        external_max_polls: int = 20,
        runpod_max_workers: int = 3,
        render_scale: float = 2.0,
        render_locale: str = "ja",
        export_psd: bool = False,
    ):
        self.project_dir = Path(project_dir)
        self.sheets = sheets
        self.mgf = mgf
        self.external_api = external_api or MockExternalApiClient()
        self.gemma4_client = gemma4_client
        self.gemma4_revision_client = gemma4_revision_client
        self.segmenter = segmenter or MockSamSegmenter()
        self.page_renderer = page_renderer or MockPageRenderer()
        self.character_sheets = dict(character_sheets or {})
        self.state_store = state_store or WorkerStateStore(self.project_dir / ".manga" / "worker_state.json")
        self.gemma4_state_store = gemma4_state_store
        self.worker_lock = worker_lock or WorkerLock(self.project_dir / ".manga" / "worker.lock")
        self.dispatcher = ExternalCallDispatcher(
            self.external_api,
            self.state_store,
            poll_interval_seconds=external_poll_interval,
            max_polls=external_max_polls,
        )
        self.pipeline = Phase4PipelineExecutor(
            project_dir=self.project_dir,
            sheets=self.sheets,
            mgf=self.mgf,
            dispatcher=self.dispatcher,
            segmenter=self.segmenter,
            page_renderer=self.page_renderer,
            character_sheets=self.character_sheets,
            runpod_max_workers=runpod_max_workers,
            render_scale=render_scale,
            render_locale=render_locale,
            export_psd=export_psd,
            heartbeat_fn=self.worker_lock.heartbeat,
        )
        self.max_retries = int(max_retries)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.build_timeout_seconds = float(build_timeout_seconds)

    def _safe_update_control(self, updates: Dict[str, Any]) -> None:
        try:
            self.sheets.update_control(updates)
        except Exception:
            pass

    def _recover_interrupted_jobs(self) -> List[Dict[str, Any]]:
        """Inspect persisted PROCESSING jobs on startup and safely classify/recover them.

        - If any external call is DISPATCHING or UNCERTAIN without a request_id, mark the job
          FAILED with ERR_EXTERNAL_API_UNCERTAIN and NEVER resend unconditionally.
        - If all incomplete external calls have a request_id (SUBMITTED), keep job recoverable
          so poll_request(request_id) can collect the outcome without resubmitting.
        """
        recovered: List[Dict[str, Any]] = []
        jobs = self.state_store.list_jobs()
        for job_id, job in jobs.items():
            if job.get("status") != STATUS_PROCESSING:
                continue
            calls = job.get("external_calls") or {}
            ambiguous = [
                key
                for key, rec in calls.items()
                if rec.get("state") in ("DISPATCHING", "UNCERTAIN") and not rec.get("request_id")
            ]
            if ambiguous:
                for key in ambiguous:
                    self.state_store.record_external_call(
                        job_id,
                        key,
                        {
                            "state": "UNCERTAIN",
                            "error": "ワーカー中断時に送信状態が結果不明 (DISPATCHING/UNCERTAIN, request_idなし)",
                            "retryable": False,
                        },
                    )
                msg = (
                    f"前回実行が外部API送信中に中断されたため安全停止しました "
                    f"(request_id={job_id}, uncertain_calls={','.join(ambiguous)})。無条件再送は行いません。"
                )
                updated = self.state_store.upsert_job(
                    job_id,
                    {
                        "status": STATUS_FAILED,
                        "error_code": ERR_EXTERNAL_API_UNCERTAIN,
                        "error_message": msg,
                        "retryable": False,
                    },
                )
                recovered.append(updated)
                ctrl = self.sheets.get_control()
                if _control_request_id(ctrl) == job_id:
                    self._safe_update_control(
                        {
                            "job_status": STATUS_FAILED,
                            "error_code": ERR_EXTERNAL_API_UNCERTAIN,
                            "error_log": msg,
                            "action_trigger": TRIGGER_IDLE,
                            "progress_message": "再起動検証: 結果不明の外部API呼び出しを安全停止",
                        }
                    )
                continue

            submitted_with_id = [
                key
                for key, rec in calls.items()
                if rec.get("state") in ("SUBMITTED", "UNCERTAIN") and rec.get("request_id")
            ]
            if submitted_with_id:
                updated = self.state_store.upsert_job(
                    job_id,
                    {
                        "status": STATUS_QUEUED,
                        "error_code": None,
                        "error_message": None,
                        "retryable": True,
                    },
                )
                recovered.append(updated)
                continue

            if job.get("committed_revision_id"):
                if job.get("action_trigger") == TRIGGER_APPROVE_DRAFT:
                    draft_ver = str(job.get("draft_version") or "").strip()
                    if draft_ver:
                        self.state_store.record_draft_resolution(
                            draft_ver,
                            status="approved",
                            request_id=job_id,
                            revision_id=job.get("committed_revision_id"),
                            trigger=TRIGGER_APPROVE_DRAFT,
                        )
                    self._clear_pending_approval()
                updated = self.state_store.upsert_job(
                    job_id,
                    {
                        "status": STATUS_COMPLETED,
                        "error_code": None,
                        "error_message": None,
                        "completed_at": utc_now_iso(),
                        "retryable": False,
                    },
                )
                recovered.append(updated)
                ctrl = self.sheets.get_control()
                if _control_request_id(ctrl) == job_id:
                    self._safe_update_control(
                        {
                            "job_status": STATUS_COMPLETED,
                            "error_code": "",
                            "error_log": "",
                            "action_trigger": TRIGGER_IDLE,
                            "progress_message": f"再起動検証: コミット済み ({job.get('committed_revision_id')}) を完了同期",
                        }
                    )
            else:
                pending = self._read_pending_approval()
                if pending and str(pending.get("request_id") or "") == job_id:
                    try:
                        live_draft = self.mgf.get_draft()
                    except Exception:
                        live_draft = None
                    if live_draft is not None and live_draft.get("version") == pending.get("draft_version"):
                        updated = self.state_store.upsert_job(
                            job_id,
                            {
                                "status": STATUS_AWAITING_APPROVAL,
                                "error_code": None,
                                "error_message": None,
                                "draft_version": pending.get("draft_version"),
                                "retryable": False,
                            },
                        )
                        recovered.append(updated)
                        ctrl = self.sheets.get_control()
                        if _control_request_id(ctrl) == job_id:
                            self._safe_update_control(
                                {
                                    "job_status": STATUS_AWAITING_APPROVAL,
                                    "error_code": "",
                                    "error_log": "",
                                    "action_trigger": TRIGGER_IDLE,
                                    "progress_message": f"再起動検証: 保留中の承認待ち状態 (draft={str(pending.get('draft_version') or '')[:8]}) を復元",
                                }
                            )
                        continue
                msg = f"前回実行 (request_id={job_id}) が途中で中断されました。状態を確認して必要なら新規request_idで再実行してください。"
                updated = self.state_store.upsert_job(
                    job_id,
                    {
                        "status": STATUS_FAILED,
                        "error_code": ERR_WORKER_CRASHED,
                        "error_message": msg,
                        "retryable": False,
                    },
                )
                recovered.append(updated)
                ctrl = self.sheets.get_control()
                if _control_request_id(ctrl) == job_id:
                    self._safe_update_control(
                        {
                            "job_status": STATUS_FAILED,
                            "error_code": ERR_WORKER_CRASHED,
                            "error_log": msg,
                            "action_trigger": TRIGGER_IDLE,
                            "progress_message": "再起動検証: 中断ジョブを安全停止",
                        }
                    )
        return recovered

    def run_once(self) -> Dict[str, Any]:
        """Acquire lock, recover any interrupted state, and process one control trigger if present."""
        with self.worker_lock:
            return self._run_once_locked()

    def _run_once_locked(self) -> Dict[str, Any]:
        try:
            recovered = self._recover_interrupted_jobs()
        except AuthExpiredError as exc:
            return {"action": "failed", "error_code": ERR_AUTH_EXPIRED, "error": str(exc)}
        except SheetsApiError as exc:
            return {"action": "sheets_error", "error_code": exc.error_code, "error": str(exc)}

        self.worker_lock.heartbeat()

        sync_report = self.process_pending_approval_syncs()
        self.worker_lock.heartbeat()

        studio_requests_report = self.process_pending_sheets_requests()
        self.worker_lock.heartbeat()

        try:
            control = self.sheets.get_control()
        except AuthExpiredError as exc:
            return {"action": "failed", "error_code": ERR_AUTH_EXPIRED, "error": str(exc), "recovered": recovered, "sync": sync_report, "studio_requests": studio_requests_report}
        except SheetsApiError as exc:
            return {
                "action": "sheets_error",
                "error_code": exc.error_code,
                "error": str(exc),
                "recovered": recovered,
                "sync": sync_report,
                "studio_requests": studio_requests_report,
            }

        trigger = str(control.get("action_trigger") or "").strip()
        if not trigger or trigger == TRIGGER_IDLE:
            has_sync_work = bool(
                sync_report.get("synced")
                or sync_report.get("failed")
                or studio_requests_report.get("completed")
                or studio_requests_report.get("failed")
            )
            action_name = "synced" if has_sync_work else "idle"
            return {"action": action_name, "recovered": recovered, "sync": sync_report, "studio_requests": studio_requests_report}

        # Require an explicit unique request_id (or legacy job_id) to guarantee idempotency across AppSheet re-syncs.
        job_id = _control_request_id(control)
        if not job_id:
            msg = (
                "4_Control の request_id が空のため実行を拒否しました。"
                "AppSheet の実行アクションで UNIQUEID() を設定して一意のリクエストIDを付与してください。"
            )
            self._safe_update_control(
                {
                    "job_status": STATUS_FAILED,
                    "error_code": ERR_MISSING_REQUEST_ID,
                    "error_log": msg,
                    "action_trigger": TRIGGER_IDLE,
                    "progress_message": "エラー: request_id 未設定",
                }
            )
            return {"action": "failed", "job_id": "", "error_code": ERR_MISSING_REQUEST_ID, "error": msg}

        if trigger not in SUPPORTED_TRIGGERS:
            msg = f"未対応の action_trigger です: {trigger}"
            self.state_store.upsert_job(
                job_id,
                {
                    "action_trigger": trigger,
                    "status": STATUS_FAILED,
                    "error_code": ERR_INVALID_TRIGGER,
                    "error_message": msg,
                    "retryable": False,
                },
            )
            self.sheets.update_control(
                {
                    "request_id": job_id,
                    "job_status": STATUS_FAILED,
                    "error_code": ERR_INVALID_TRIGGER,
                    "error_log": msg,
                    "action_trigger": TRIGGER_IDLE,
                    "progress_message": "トリガー検証エラー",
                }
            )
            return {"action": "failed", "job_id": job_id, "error_code": ERR_INVALID_TRIGGER, "error": msg}

        # Idempotency check by unique request_id / job_id
        existing_job = self.state_store.get_job(job_id)
        if existing_job is not None:
            ex_status = existing_job.get("status")
            if ex_status in (STATUS_COMPLETED, STATUS_AWAITING_APPROVAL):
                msg_prefix = "承認待ち継続" if ex_status == STATUS_AWAITING_APPROVAL else "冪等スキップ"
                self.sheets.update_control(
                    {
                        "request_id": job_id,
                        "job_status": ex_status,
                        "error_code": "",
                        "error_log": "",
                        "action_trigger": TRIGGER_IDLE,
                        "progress_message": f"{msg_prefix}: request_id={job_id} は既に処理済み",
                    }
                )
                return {"action": "idempotent_skip", "job_id": job_id, "status": ex_status}

            if ex_status == STATUS_FAILED:
                if not existing_job.get("retryable", False):
                    err_code = existing_job.get("error_code") or ERR_VALIDATION_ERROR
                    err_msg = existing_job.get("error_message") or "前回の非リトライ失敗によりスキップ"
                    self.sheets.update_control(
                        {
                            "request_id": job_id,
                            "job_status": STATUS_FAILED,
                            "error_code": err_code,
                            "error_log": err_msg,
                            "action_trigger": TRIGGER_IDLE,
                            "progress_message": f"再試行禁止 ({err_code}): request_id={job_id}",
                        }
                    )
                    return {
                        "action": "idempotent_skip_failed",
                        "job_id": job_id,
                        "status": STATUS_FAILED,
                        "error_code": err_code,
                    }
                if int(existing_job.get("retry_count") or 0) > self.max_retries:
                    err_code = existing_job.get("error_code") or ERR_MGF_API_ERROR
                    err_msg = existing_job.get("error_message") or "最大リトライ回数に到達しました"
                    self.sheets.update_control(
                        {
                            "request_id": job_id,
                            "job_status": STATUS_FAILED,
                            "error_code": err_code,
                            "error_log": err_msg,
                            "action_trigger": TRIGGER_IDLE,
                            "progress_message": f"リトライ上限到達 ({existing_job.get('retry_count')}/{self.max_retries})",
                        }
                    )
                    return {
                        "action": "retry_exhausted",
                        "job_id": job_id,
                        "status": STATUS_FAILED,
                        "error_code": err_code,
                    }

        retry_count = int((existing_job or {}).get("retry_count") or control.get("retry_count") or 0)
        self.state_store.upsert_job(
            job_id,
            {
                "action_trigger": trigger,
                "status": STATUS_PROCESSING,
                "error_code": None,
                "error_message": None,
                "retryable": False,
                "retry_count": retry_count,
            },
        )
        self.sheets.update_control(
            {
                "request_id": job_id,
                "job_status": STATUS_PROCESSING,
                "error_code": "",
                "error_log": "",
                "progress_message": f"{trigger} を開始しました (request_id={job_id})",
            }
        )

        try:
            if trigger == TRIGGER_RUN_ENDPOINT:
                detail = self._execute_run_endpoint(job_id)
            elif trigger == TRIGGER_RUN_GEMMA4:
                detail = self._execute_run_gemma4(job_id, control=control)
            elif trigger == TRIGGER_RUN_GEMMA4_REVISION:
                detail = self._execute_run_gemma4_revision(job_id)
            elif trigger == TRIGGER_APPROVE_DRAFT:
                detail = self._execute_approve_draft(job_id, control=control)
            elif trigger == TRIGGER_REJECT_DRAFT:
                detail = self._execute_reject_draft(job_id, control=control)
            elif trigger == TRIGGER_SYNC_MASTER:
                detail = self._execute_sync_master(job_id)
            elif trigger == TRIGGER_EXTRACT_SKILLS:
                detail = self._execute_extract_skills(job_id)
            else:
                detail = self._execute_run_rebuild(job_id)
        except DraftConflictError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_DRAFT_CONFLICT,
                message=str(exc),
                retryable=False,
                retry_count=retry_count,
            )
        except AuthExpiredError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_AUTH_EXPIRED,
                message=str(exc),
                retryable=False,
                retry_count=retry_count,
            )
        except ExternalApiUncertainError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_EXTERNAL_API_UNCERTAIN,
                message=str(exc),
                retryable=False,
                retry_count=retry_count,
            )
        except ExternalApiDefiniteError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_EXTERNAL_API_FAILED,
                message=str(exc),
                retryable=exc.retryable,
                retry_count=retry_count,
            )
        except MgfBusyError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_MGF_BUSY,
                message=str(exc),
                retryable=True,
                retry_count=retry_count,
            )
        except MgfBridgeError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=exc.error_code,
                message=str(exc),
                retryable=exc.retryable,
                retry_count=retry_count,
            )
        except PrevisNotFoundError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_PREVIS_NOT_FOUND,
                message=str(exc),
                retryable=False,
                retry_count=retry_count,
            )
        except SegmentationError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_SAM_SEGMENTATION_ERROR,
                message=str(exc),
                retryable=exc.retryable,
                retry_count=retry_count,
            )
        except PageRenderError as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_PAGE_RENDER_ERROR,
                message=str(exc),
                retryable=exc.retryable,
                retry_count=retry_count,
            )
        except (ValidationError, LockedAssetProtectionError) as exc:
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_VALIDATION_ERROR,
                message=str(exc),
                retryable=False,
                retry_count=retry_count,
            )
        except Exception as exc:
            exc_name = type(exc).__name__
            if exc_name in ("Gemma4ContractError", "RevisionGuardrailError"):
                return self._record_failure(
                    job_id=job_id,
                    error_code=ERR_VALIDATION_ERROR,
                    message=str(exc),
                    retryable=False,
                    retry_count=retry_count,
                )
            if exc_name in (
                "OpenRouterPolicyError",
                "LiveApiNotAuthorizedError",
                "ProviderCapabilityError",
                "BudgetExceededError",
                "OpenRouterRequestError",
            ):
                return self._record_failure(
                    job_id=job_id,
                    error_code=ERR_EXTERNAL_API_FAILED,
                    message=str(exc),
                    retryable=False,
                    retry_count=retry_count,
                )
            if isinstance(exc, SheetsApiError):
                return self._record_failure(
                    job_id=job_id,
                    error_code=exc.error_code,
                    message=str(exc),
                    retryable=exc.retryable,
                    retry_count=retry_count,
                )
            return self._record_failure(
                job_id=job_id,
                error_code=ERR_MGF_API_ERROR,
                message=f"予期しないワーカーエラー: {exc}",
                retryable=False,
                retry_count=retry_count,
            )

        final_status = STATUS_AWAITING_APPROVAL if detail.get("awaiting_approval") else STATUS_COMPLETED
        self.state_store.upsert_job(
            job_id,
            {
                "status": final_status,
                "error_code": None,
                "error_message": None,
                "retryable": False,
                "completed_at": utc_now_iso(),
                "committed_revision_id": detail.get("revision_id"),
                "draft_version": detail.get("draft_version"),
            },
        )
        self.sheets.update_control(
            {
                "request_id": job_id,
                "job_status": final_status,
                "error_code": "",
                "error_log": "",
                "action_trigger": TRIGGER_IDLE,
                "progress_message": detail.get("summary") or f"{trigger} 完了",
            }
        )
        return {"action": "completed", "job_id": job_id, "trigger": trigger, "detail": detail}

    def _record_failure(
        self,
        *,
        job_id: str,
        error_code: str,
        message: str,
        retryable: bool,
        retry_count: int,
    ) -> Dict[str, Any]:
        if retryable and retry_count < self.max_retries:
            next_retry = retry_count + 1
            self.state_store.upsert_job(
                job_id,
                {
                    "status": STATUS_FAILED,
                    "error_code": error_code,
                    "error_message": message,
                    "retryable": True,
                    "retry_count": next_retry,
                },
            )
            self._safe_update_control(
                {
                    "request_id": job_id,
                    "job_status": STATUS_QUEUED,
                    "error_code": error_code,
                    "retry_count": next_retry,
                    "error_log": message,
                    "progress_message": f"一時エラー ({error_code}) 再試行予定 ({next_retry}/{self.max_retries})",
                }
            )
            return {
                "action": "retry_scheduled",
                "job_id": job_id,
                "error_code": error_code,
                "retry_count": next_retry,
                "error": message,
            }

        final_retry_count = retry_count
        self.state_store.upsert_job(
            job_id,
            {
                "status": STATUS_FAILED,
                "error_code": error_code,
                "error_message": message,
                "retryable": False,
                "retry_count": final_retry_count,
            },
        )
        self._safe_update_control(
            {
                "request_id": job_id,
                "job_status": STATUS_FAILED,
                "error_code": error_code,
                "retry_count": final_retry_count,
                "error_log": message,
                "action_trigger": TRIGGER_IDLE,
                "progress_message": f"停止 ({error_code})",
            }
        )
        return {
            "action": "failed",
            "job_id": job_id,
            "error_code": error_code,
            "retry_count": final_retry_count,
            "error": message,
        }

    def _pending_approval_path(self) -> Path:
        return self.project_dir / ".manga" / "pending_approval.json"

    def _legacy_pending_gemma4_path(self) -> Path:
        return self.project_dir / ".manga" / "pending_gemma4_approval.json"

    def _read_pending_approval(self) -> Optional[Dict[str, Any]]:
        for path in (self._pending_approval_path(), self._legacy_pending_gemma4_path()):
            data = read_json_file(path, None)
            if isinstance(data, dict):
                return data
        return None

    def _write_pending_approval(self, payload: Dict[str, Any]) -> None:
        enriched = dict(payload)
        if not enriched.get("approval_id"):
            enriched["approval_id"] = f"appr_{uuid.uuid4().hex[:16]}"
        if enriched.get("draft_version") and not enriched.get("staged_draft_version"):
            enriched["staged_draft_version"] = str(enriched["draft_version"])
        atomic_write_json(self._pending_approval_path(), enriched)

    def _clear_pending_approval(self) -> None:
        self._pending_approval_path().unlink(missing_ok=True)
        self._legacy_pending_gemma4_path().unlink(missing_ok=True)

    def _preflight_draft_free(self) -> Dict[str, Any]:
        """Verify server is not busy, no pending external sync remains, and no conflicting Working Draft exists."""
        state = self.mgf.get_state()
        if (state.get("job") or {}).get("running"):
            raise MgfBusyError("MangaGitFlow で別ビルドが実行中です")
        sync_summary = state.get("approval_sync") if isinstance(state.get("approval_sync"), dict) else {}
        if int(sync_summary.get("pending_count") or 0) > 0 or int(sync_summary.get("failed_count") or 0) > 0:
            raise MgfApiError(
                "未完了の外部同期ジョブ (PENDING/FAILED) が残っているため新規生成を一時停止しました。"
                "同期完了または再試行後に実行してください。",
                error_code=ERR_SHEETS_API_ERROR,
                retryable=True,
            )
        existing = self.mgf.get_draft()
        pending = self._read_pending_approval()
        if existing is not None:
            pending_note = (
                f" (承認待ち trigger={pending.get('trigger') or TRIGGER_RUN_GEMMA4}, request_id={pending.get('request_id')})"
                if pending and pending.get("draft_version") == existing.get("version")
                else ""
            )
            raise DraftConflictError(
                f"未確定の Working Draft (version={existing.get('version')}){pending_note} が存在するため安全停止しました。"
                "既存Draftは上書きしていません。APPROVE_DRAFT または REJECT_DRAFT を先に実行してください。"
            )
        if pending is not None:
            # Working Draft was already committed or cleared manually in Studio UI: clear stale orphan
            self._clear_pending_approval()
        return state

    def _resolve_review_lock_scope(
        self,
        rev: Dict[str, Any],
        panel: Dict[str, Any],
        master: Dict[str, Any],
        *,
        panel_char_ids: Sequence[str] = (),
    ) -> Tuple[bool, List[str]]:
        """Resolve per-character lock unlock scope (`(allow_all, allow_character_ids)`) for a 2_Review row.

        Enforces ID-scoped protection: modifying one character in a multi-character panel must NOT
        unlock or regenerate other locked characters in the same panel.
        """
        pid = str(rev.get("panel_id") or panel.get("id") or "").strip()
        mode, explicit_cids = parse_review_target_characters(rev)

        locked_cids: List[str] = []
        for layer in panel.get("layers") or []:
            if isinstance(layer, dict) and is_layer_asset_locked(panel, layer):
                lcid = str(layer.get("character_id") or "").strip()
                if lcid and lcid not in locked_cids:
                    locked_cids.append(lcid)
        p_asset = panel.get("asset") if isinstance(panel.get("asset"), dict) else {}
        if p_asset.get("locked") is True and p_asset.get("file"):
            pcid = str((panel.get("visual") or {}).get("character") or "").strip()
            if pcid and pcid not in locked_cids:
                locked_cids.append(pcid)

        known_panel_cids: set[str] = {str(c).strip() for c in panel_char_ids if str(c).strip()}
        known_panel_cids.update(locked_cids)
        for ch in resolve_panel_characters_from_master(master, panel):
            if ch.get("character_id"):
                known_panel_cids.add(str(ch["character_id"]).strip())
        known_master_cids = {
            str(c.get("id") or "").strip()
            for c in (master.get("characters") or [])
            if isinstance(c, dict) and str(c.get("id") or "").strip()
        }

        if mode == "all":
            return True, []

        if mode == "ids":
            for cid in explicit_cids:
                if cid not in known_panel_cids and cid not in known_master_cids:
                    raise ValidationError(
                        f"{pid}: 2_Review の target_character_id '{cid}' が正本およびコマ登場人物に存在しません"
                    )
                if known_panel_cids and cid not in known_panel_cids:
                    raise ValidationError(
                        f"{pid}: 2_Review の target_character_id '{cid}' はこのコマに登場していません "
                        f"(候補: {sorted(known_panel_cids)})"
                    )
            return False, list(explicit_cids)

        if len(locked_cids) >= 2:
            raise ValidationError(
                f"{pid}: 同一コマ内に複数の確定済み(locked)キャラクター ({','.join(locked_cids)}) が存在します。"
                "対象外人物の上書きを防ぐため、2_Review の target_character_id に対象キャラID"
                f"（例: '{locked_cids[0]}'）または全体再生成時は 'ALL' を指定してください。"
            )
        if len(locked_cids) == 1:
            return False, [locked_cids[0]]
        return False, []

    def _assert_endpoint_commit_contract(
        self,
        before_master: Dict[str, Any],
        after_master: Dict[str, Any],
        *,
        allowed_panel_ids: Sequence[str],
    ) -> None:
        """Verify RUN_ENDPOINT only updated unlocked assets/refs and mobile direction_request on ready panels."""
        allowed_set = {str(p).strip() for p in allowed_panel_ids if str(p).strip()}
        for key in (set(before_master.keys()) | set(after_master.keys())) - {"pages"}:
            if stable_digest(before_master.get(key)) != stable_digest(after_master.get(key)):
                raise ValidationError(
                    f"RUN_ENDPOINT 契約違反: 正本トップレベル '{key}' の変更は禁止されています"
                )

        before_pages = before_master.get("pages") or []
        after_pages = after_master.get("pages") or []
        if len(before_pages) != len(after_pages):
            raise ValidationError("RUN_ENDPOINT 契約違反: ページ構成の変更は禁止されています")

        immutable_panel_keys = (
            "dialogue",
            "sfx",
            "direction_note",
            "direction",
            "visual",
            "layer_prompts",
            "layout",
            "no_figures",
            "coupling_mode",
            "staging_mode",
            "previs_scope",
            "interaction_type",
            "background",
            "line",
            "segment",
            "pose_control",
        )
        for b_pg, a_pg in zip(before_pages, after_pages):
            b_pg_meta = {k: v for k, v in b_pg.items() if k != "panels"}
            a_pg_meta = {k: v for k, v in a_pg.items() if k != "panels"}
            if stable_digest(b_pg_meta) != stable_digest(a_pg_meta):
                raise ValidationError(
                    f"RUN_ENDPOINT 契約違反: ページ '{b_pg.get('id')}' メタデータの変更は禁止されています"
                )
            b_panels = b_pg.get("panels") or []
            a_panels = a_pg.get("panels") or []
            if len(b_panels) != len(a_panels):
                raise ValidationError(
                    f"RUN_ENDPOINT 契約違反: ページ '{b_pg.get('id')}' コマ数の変更は禁止されています"
                )
            for b_p, a_p in zip(b_panels, a_panels):
                pid = str(b_p.get("id") or "")
                if pid not in allowed_set:
                    if stable_digest(b_p) != stable_digest(a_p):
                        raise ValidationError(
                            f"RUN_ENDPOINT 契約違反: 対象外コマ '{pid}' の変更は禁止されています"
                        )
                    continue
                for k in immutable_panel_keys:
                    if stable_digest(b_p.get(k)) != stable_digest(a_p.get(k)):
                        raise ValidationError(
                            f"RUN_ENDPOINT 契約違反: {pid}.{k} の変更は禁止されています"
                        )
                b_asset = b_p.get("asset") if isinstance(b_p.get("asset"), dict) else {}
                a_asset = a_p.get("asset") if isinstance(a_p.get("asset"), dict) else {}
                if b_asset.get("locked") is True and b_asset.get("file"):
                    if stable_digest(b_asset) != stable_digest(a_asset):
                        raise ValidationError(
                            f"RUN_ENDPOINT 契約違反: {pid} のロック済み panel.asset は変更できません"
                        )
                b_locked_layers = {
                    str(l.get("character_id") or l.get("id") or ""): l
                    for l in (b_p.get("layers") or [])
                    if isinstance(l, dict) and is_layer_asset_locked(b_p, l)
                }
                a_layers_by_key = {
                    str(l.get("character_id") or l.get("id") or ""): l
                    for l in (a_p.get("layers") or [])
                    if isinstance(l, dict) and l.get("type") == "character"
                }
                for l_key, b_lyr in b_locked_layers.items():
                    a_lyr = a_layers_by_key.get(l_key)
                    if a_lyr is None or a_lyr.get("asset") != b_lyr.get("asset") or not is_layer_asset_locked(a_p, a_lyr):
                        raise ValidationError(
                            f"RUN_ENDPOINT 契約違反: {pid} のロック済みキャラクター '{l_key}' レイヤーは変更できません"
                        )

    def _validate_character_slots(
        self,
        row: Dict[str, Any],
        master: Dict[str, Any],
        char_rows: Sequence[Dict[str, Any]] = (),
    ) -> List[str]:
        """Validate N character previs entries and explicit character_id bindings against master.characters."""
        panel_id = str(row.get("panel_id") or "")
        known_char_ids = {
            str(c.get("id") or "").strip()
            for c in (master.get("characters") or [])
            if isinstance(c, dict) and str(c.get("id") or "").strip()
        }
        csv_cids = parse_character_ids_csv(row.get("character_ids"))
        for cid in csv_cids:
            if cid not in known_char_ids:
                raise ValidationError(
                    f"{panel_id}: character_ids の '{cid}' は正本の characters に存在しません (許可: {sorted(known_char_ids)})"
                )

        entries = collect_panel_character_previs(row, char_rows)
        seen_cids: set[str] = set()
        validated_cids: List[str] = []
        for entry in entries:
            cid = str(entry.get("character_id") or "").strip()
            img = str(entry.get("previs_image") or "").strip()
            src = str(entry.get("source") or "queue_characters")
            if img and not cid:
                raise ValidationError(
                    f"{panel_id}: {src} にプリビズ画像が指定されていますが character_id が未指定です。"
                    "別人物への誤登録を防ぐため処理を停止しました。"
                )
            if cid and cid not in known_char_ids:
                raise ValidationError(
                    f"{panel_id}: character_id '{cid}' は正本の characters に存在しません (許可: {sorted(known_char_ids)})"
                )
            if cid:
                if cid in seen_cids:
                    raise ValidationError(
                        f"{panel_id}: 同一キャラクター '{cid}' の人物別プリビズ行が重複しています"
                    )
                seen_cids.add(cid)
                validated_cids.append(cid)
        return validated_cids

    def _validate_queue_row_ready(
        self,
        row: Dict[str, Any],
        master: Dict[str, Any],
        char_rows: Sequence[Dict[str, Any]] = (),
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Validate 1_Queue panel existence, Ready previs preconditions, and N-character previs bindings."""
        panel_id = str(row.get("panel_id") or "").strip()
        if not panel_id:
            raise ValidationError("1_Queue に panel_id が空の行があります")
        found = _find_panel(master, panel_id)
        if not found:
            raise ValidationError(f"1_Queue の panel_id が正本に存在しません: {panel_id}")
        ready_ok, ready_reason = evaluate_queue_ready(row, char_rows=char_rows)
        if not ready_ok:
            raise ValidationError(ready_reason)
        self._validate_character_slots(row, master, char_rows=char_rows)
        return found

    @staticmethod
    def _master_fingerprint(master: Dict[str, Any], head: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        project = master.get("project") if isinstance(master.get("project"), dict) else {}
        episode = master.get("episode") if isinstance(master.get("episode"), dict) else {}
        project_key = str(project.get("id") or project.get("title") or "").strip()
        episode_key = str(episode.get("id") or episode.get("title") or project.get("subtitle") or "").strip()
        panel_ids: List[str] = []
        panel_to_page: Dict[str, str] = {}
        for page in master.get("pages") or []:
            if not isinstance(page, dict):
                continue
            pg_id = str(page.get("id") or "").strip()
            for panel in page.get("panels") or []:
                if not isinstance(panel, dict):
                    continue
                pid = str(panel.get("id") or "").strip()
                if pid:
                    panel_ids.append(pid)
                    panel_to_page[pid] = pg_id
        return {
            "project_key": project_key,
            "episode_key": episode_key,
            "panel_ids": panel_ids,
            "panel_to_page": panel_to_page,
            "head_id": str((head or {}).get("id") or "").strip() or None,
        }

    def _archive_sheets_before_switch(
        self,
        *,
        previous_fingerprint: Optional[Dict[str, Any]],
        new_fingerprint: Dict[str, Any],
        existing_queue: Sequence[Dict[str, Any]],
        existing_chars: Sequence[Dict[str, Any]],
        existing_reviews: Sequence[Dict[str, Any]],
    ) -> str:
        archive_dir = self.project_dir / ".manga" / "sync-archives"
        archive_dir.mkdir(parents=True, exist_ok=True)
        stamp = utc_now_iso().replace(":", "").replace("-", "")
        archive_path = archive_dir / f"sheets_archive_{stamp}_{uuid.uuid4().hex[:6]}.json"
        atomic_write_json(
            archive_path,
            {
                "schema_version": 1,
                "archived_at": utc_now_iso(),
                "previous_fingerprint": previous_fingerprint,
                "new_fingerprint": {
                    "project_key": new_fingerprint.get("project_key"),
                    "episode_key": new_fingerprint.get("episode_key"),
                    "panel_ids": new_fingerprint.get("panel_ids"),
                    "head_id": new_fingerprint.get("head_id"),
                },
                "1_Queue": list(existing_queue),
                "1_Queue_Characters": list(existing_chars),
                "2_Review": list(existing_reviews),
            },
        )
        return str(archive_path.relative_to(self.project_dir).as_posix())

    def sync_master_to_sheets(self, *, force_archive_switch: bool = False) -> Dict[str, Any]:
        """One-way sync from canonical master (read-only) to 1_Queue / 1_Queue_Characters / 2_Review.

        - Same work/episode: diff-preserving upsert (keeps mobile previs/review inputs intact) and
          seeds missing initial 2_Review rows without overwriting existing rows.
        - Different work/episode (or zero panel overlap): archives old 1_Queue / 1_Queue_Characters /
          2_Review rows locally under .manga/sync-archives/ and cleanly replaces sheet rows.
          Never modifies 3_Skill_Gemma4 or canonical master/script.json.
        """
        state = self.mgf.get_state()
        master = state.get("master") or {}
        head = state.get("head") if isinstance(state.get("head"), dict) else {}
        fp = self._master_fingerprint(master, head=head)
        panel_ids: List[str] = list(fp["panel_ids"])
        panel_to_page: Dict[str, str] = dict(fp["panel_to_page"])

        existing_queue = self.sheets.list_queue()
        existing_chars = self.sheets.list_queue_characters()
        existing_reviews = self.sheets.list_reviews()
        prev_fp = self.state_store.get_last_synced_master()

        existing_pids = {
            str(r.get("panel_id") or "").strip()
            for r in existing_queue
            if str(r.get("panel_id") or "").strip()
        }
        new_pids = set(panel_ids)

        switched = False
        if force_archive_switch and (existing_queue or existing_chars or existing_reviews):
            switched = True
        elif existing_queue:
            if prev_fp and (
                (prev_fp.get("project_key") and fp["project_key"] and prev_fp.get("project_key") != fp["project_key"])
                or (prev_fp.get("episode_key") and fp["episode_key"] and prev_fp.get("episode_key") != fp["episode_key"])
            ):
                switched = True
            elif new_pids and existing_pids and len(existing_pids & new_pids) == 0:
                switched = True

        archive_rel: Optional[str] = None
        review_seeded_count = 0

        if switched:
            archive_rel = self._archive_sheets_before_switch(
                previous_fingerprint=prev_fp,
                new_fingerprint=fp,
                existing_queue=existing_queue,
                existing_chars=existing_chars,
                existing_reviews=existing_reviews,
            )
            synced_rows, synced_chars = build_queue_bundle_from_master(master, [], [])
            now_iso = utc_now_iso()
            fresh_reviews = [
                {
                    "panel_id": pid,
                    "page_id": panel_to_page.get(pid, ""),
                    "target_character_id": "",
                    "preview_image": "",
                    "decision": "",
                    "revision_instruction": "",
                    "reason_why": "",
                    "target_skill": "",
                    "applied_revision": "",
                    "applied_job_id": "",
                    "updated_at": now_iso,
                }
                for pid in panel_ids
            ]
            review_seeded_count = len(fresh_reviews)
            try:
                self.sheets.replace_queue_character_rows(synced_chars)
                self.sheets.replace_queue_rows(synced_rows)
                self.sheets.replace_review_rows(fresh_reviews)
            except NotImplementedError:
                for cr in synced_chars:
                    self.sheets.upsert_queue_character(
                        str(cr["panel_id"]),
                        str(cr["character_id"]),
                        {k: v for k, v in cr.items() if k != "updated_at"},
                    )
                for row in synced_rows:
                    pid = str(row["panel_id"])
                    self.sheets.update_queue_row(pid, {k: v for k, v in row.items() if k != "panel_id"})
                for rev in fresh_reviews:
                    pid = str(rev["panel_id"])
                    self.sheets.upsert_review_row(pid, {k: v for k, v in rev.items() if k != "panel_id"})
        else:
            synced_rows, synced_chars = build_queue_bundle_from_master(master, existing_queue, existing_chars)
            try:
                for cr in synced_chars:
                    self.sheets.upsert_queue_character(
                        str(cr["panel_id"]),
                        str(cr["character_id"]),
                        {k: v for k, v in cr.items() if k != "updated_at"},
                    )
            except NotImplementedError:
                pass
            for row in synced_rows:
                pid = str(row["panel_id"])
                payload = {k: v for k, v in row.items() if k != "panel_id"}
                self.sheets.update_queue_row(pid, payload)

            existing_review_pids = {
                str(r.get("panel_id") or "").strip()
                for r in existing_reviews
                if str(r.get("panel_id") or "").strip()
            }
            for pid in panel_ids:
                if pid not in existing_review_pids:
                    self.sheets.upsert_review_row(
                        pid,
                        {
                            "page_id": panel_to_page.get(pid, ""),
                            "target_character_id": "",
                            "decision": "",
                            "revision_instruction": "",
                            "reason_why": "",
                            "target_skill": "",
                            "applied_revision": "",
                            "applied_job_id": "",
                        },
                    )
                    review_seeded_count += 1

        self.state_store.set_last_synced_master(
            {
                "project_key": fp["project_key"],
                "episode_key": fp["episode_key"],
                "panel_ids": panel_ids,
                "head_id": fp["head_id"],
            }
        )
        mode_label = "別作品・話数切替（旧行退避＆入替）" if switched else "差分同期（既存入力保護）"
        summary = (
            f"SYNC_MASTER 完了・{mode_label} "
            f"(1_Queue={len(synced_rows)}件, キャラ={len(synced_chars)}件, 2_Review新規={review_seeded_count}件)"
        )
        return {
            "action": "synced_queue",
            "switched": switched,
            "archive_path": archive_rel,
            "count": len(synced_rows),
            "character_rows_count": len(synced_chars),
            "review_seeded_count": review_seeded_count,
            "panels": [str(r["panel_id"]) for r in synced_rows],
            "head_id": fp["head_id"],
            "summary": summary,
        }

    def sync_queue(self) -> Dict[str, Any]:
        """Synchronize 1_Queue, 1_Queue_Characters, and missing 2_Review rows from canonical master."""
        return self.sync_master_to_sheets(force_archive_switch=False)

    def _execute_sync_master(self, job_id: str) -> Dict[str, Any]:
        res = self.sync_master_to_sheets(force_archive_switch=False)
        res["request_id"] = job_id
        return res

    def _load_skill_extraction_state(self) -> Dict[str, Any]:
        path = self.project_dir / ".manga" / "skill_extraction_state.json"
        data = read_json_file(path, default={"schema_version": 1, "extracted_source_ids": []})
        if not isinstance(data, dict):
            data = {"schema_version": 1, "extracted_source_ids": []}
        raw_ids = data.get("extracted_source_ids")
        data["extracted_source_ids"] = [str(x) for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else []
        return data

    def _save_skill_extraction_state(self, state: Dict[str, Any]) -> None:
        path = self.project_dir / ".manga" / "skill_extraction_state.json"
        atomic_write_json(path, state)

    def extract_skills(
        self,
        *,
        job_id: str,
        include_studio_edits: bool = True,
        include_ok_reflections: bool = True,
    ) -> Dict[str, Any]:
        """Decoupled Skill extraction job (P1-02 / P1-03 / P1-04).

        Collects unextracted human revision reasons and pre-publish reflections from:
        1. Approved smartphone revisions/rebuilds (.manga/learning_sources.jsonl)
        2. PC Studio manual edit commits (history/edits.jsonl, manual reasons only)
        3. Pre-publish reflections in 2_Review (decision='OK' + human reason_why)

        Enforces mandatory human Why, deterministic explicit/policy leak quarantine,
        orthogonal rule_scope + scene_tone axes, and zero auto-promotion.
        """
        from worker.gemma4_revision import (
            MockGemma4RevisionClient,
            has_valid_human_why,
            persist_dual_track_skill_jsonl,
            read_learning_sources,
            validate_and_partition_skill_candidates,
        )

        rev_client = self.gemma4_revision_client or MockGemma4RevisionClient()
        ext_state = self._load_skill_extraction_state()
        extracted_ids = set(ext_state.get("extracted_source_ids") or [])

        try:
            mgf_state = self.mgf.get_state()
            master = mgf_state.get("master") or {}
        except Exception:
            master = {}
        fp = self._master_fingerprint(master)
        current_episode_id = fp["episode_key"] or fp["project_key"] or ""

        candidates_queue: List[Dict[str, Any]] = []
        skipped_missing_human_why: List[str] = []
        skipped_already_extracted = 0
        covered_mobile_revisions: set[Tuple[str, str]] = set()

        # 1. Approved smartphone revision/rebuild learning sources
        for rec in read_learning_sources(self.project_dir):
            if not isinstance(rec, dict):
                continue
            pid = str(rec.get("panel_id") or "").strip()
            src_job = str(rec.get("source_job_id") or "").strip()
            rev_id = str(rec.get("revision_id") or "").strip()
            if rev_id and pid:
                covered_mobile_revisions.add((rev_id, pid))
            target_skill_raw = str(rec.get("target_skill") or "今回のみ").strip()
            if target_skill_raw == "今回のみ":
                continue
            source_id = str(rec.get("source_id") or f"rev:{src_job}:{pid}").strip()
            if source_id in extracted_ids:
                skipped_already_extracted += 1
                continue
            human_why = str(rec.get("reason_why") or "").strip()
            if not has_valid_human_why(human_why):
                if pid:
                    skipped_missing_human_why.append(pid)
                continue
            candidates_queue.append(
                {
                    "source_id": source_id,
                    "source_type": str(rec.get("source_type") or "review_revision"),
                    "source_job_id": src_job or job_id,
                    "panel_id": pid,
                    "decision": str(rec.get("decision") or "再生成"),
                    "revision_instruction": str(rec.get("revision_instruction") or "").strip(),
                    "human_why": human_why,
                    "target_skill_hint": target_skill_raw,
                    "re_review_verdict": rec.get("re_review_verdict"),
                    "model_provider": str(rec.get("model_provider") or ""),
                    "tone_hint": str(rec.get("tone_hint") or ""),
                    "episode_id": str(rec.get("episode_id") or current_episode_id),
                }
            )

        # 2. PC Studio committed manual edit reasons (history/edits.jsonl)
        if include_studio_edits:
            edits_path = self.project_dir / "history" / "edits.jsonl"
            if edits_path.exists():
                studio_skill_map = {
                    "name_layout": "Shared_Neon_Gemma4",
                    "visual_direction": "Shared_Neon_Gemma4",
                    "prompt_generation": "Gemma4_Skill",
                }
                for line in edits_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(item, dict):
                        continue
                    if item.get("include_in_learning") is False:
                        continue
                    if str(item.get("reason_source") or "").strip().lower() != "manual":
                        continue
                    pid = str(item.get("panel_id") or "").strip()
                    rev_id = str(item.get("revision_id") or "").strip()
                    if rev_id and pid and (rev_id, pid) in covered_mobile_revisions:
                        continue
                    reason_text = str(item.get("reason") or item.get("intent") or "").strip()
                    if not has_valid_human_why(reason_text):
                        continue
                    digest = hashlib.sha256(reason_text.encode("utf-8")).hexdigest()[:12]
                    rev_tag = rev_id or str(item.get("revision_after") or "0")
                    source_id = f"studio:{rev_tag}:{pid}:{digest}"
                    if source_id in extracted_ids:
                        skipped_already_extracted += 1
                        continue
                    mapped_target = studio_skill_map.get(str(item.get("target_skill") or "").strip(), "Shared_Neon_Gemma4")
                    candidates_queue.append(
                        {
                            "source_id": source_id,
                            "source_type": "studio_edit",
                            "source_job_id": f"studio_{rev_tag}",
                            "panel_id": pid,
                            "decision": str(item.get("category") or "組版のみ"),
                            "revision_instruction": str(item.get("commit_message") or item.get("category") or "").strip(),
                            "human_why": reason_text,
                            "target_skill_hint": mapped_target,
                            "re_review_verdict": None,
                            "model_provider": str(item.get("backend") or ""),
                            "tone_hint": "",
                            "episode_id": current_episode_id,
                        }
                    )

        # 3. Pre-publish reflections in 2_Review (P1-04: decision='OK' + human reason_why, no image redraw)
        if include_ok_reflections:
            for rev in self.sheets.list_reviews():
                if not isinstance(rev, dict):
                    continue
                if str(rev.get("decision") or "").strip() != DECISION_OK:
                    continue
                target_skill_raw = str(rev.get("target_skill") or "").strip()
                if target_skill_raw == "今回のみ":
                    continue
                human_why = str(rev.get("reason_why") or "").strip()
                if not has_valid_human_why(human_why):
                    continue
                pid = str(rev.get("panel_id") or "").strip()
                digest = hashlib.sha256(human_why.encode("utf-8")).hexdigest()[:12]
                source_id = f"reflect:{pid}:{digest}"
                if source_id in extracted_ids:
                    skipped_already_extracted += 1
                    continue
                candidates_queue.append(
                    {
                        "source_id": source_id,
                        "source_type": "pre_publish_reflection",
                        "source_job_id": job_id,
                        "panel_id": pid,
                        "decision": DECISION_OK,
                        "revision_instruction": str(rev.get("revision_instruction") or "").strip(),
                        "human_why": human_why,
                        "target_skill_hint": target_skill_raw or "Shared_Neon_Gemma4",
                        "re_review_verdict": None,
                        "model_provider": "",
                        "tone_hint": "",
                        "episode_id": current_episode_id,
                    }
                )

        gemma4_written_total = 0
        shared_written_total = 0
        quarantined_total = 0
        sources_by_type: Dict[str, int] = {}
        newly_extracted_ids: List[str] = []

        for src in candidates_queue:
            raw_split = rev_client.split_skill_candidates(
                panel_id=src["panel_id"],
                decision=src["decision"],
                revision_instruction=src["revision_instruction"],
                human_why=src["human_why"],
                target_skill_hint=src["target_skill_hint"],
                re_review_result={"verdict": src["re_review_verdict"]} if src.get("re_review_verdict") else None,
            )
            validated_split = validate_and_partition_skill_candidates(
                raw_split=raw_split,
                job_id=src["source_job_id"],
                panel_id=src["panel_id"],
                decision=src["decision"],
                human_why=src["human_why"],
                re_review_verdict=src.get("re_review_verdict"),
                episode_id=src.get("episode_id") or "",
                model_provider=src.get("model_provider") or "",
                tone_hint=src.get("tone_hint") or "",
                source_type=src.get("source_type") or "review_revision",
            )
            persisted_split = persist_dual_track_skill_jsonl(
                project_dir=self.project_dir,
                validated_split=validated_split,
            )
            g4_written = persisted_split["gemma4_only_jsonl"]["written"]
            sh_written = persisted_split["shared_jsonl"]["written"]
            gemma4_written_total += len(g4_written)
            shared_written_total += len(sh_written)
            quarantined_total += len(persisted_split["quarantined_from_shared"])
            for rec_item in [*g4_written, *sh_written]:
                self.sheets.append_skill_candidate(
                    {
                        "category": rec_item["category"],
                        "rule_body": rec_item["rule_body"],
                        "target_skill": rec_item["target_skill"],
                        "source_panel_id": src["panel_id"],
                        "source_job_id": src["source_job_id"],
                        "rule_scope": rec_item.get("rule_scope"),
                        "scene_tone": rec_item.get("scene_tone"),
                    }
                )
            extracted_ids.add(src["source_id"])
            newly_extracted_ids.append(src["source_id"])
            stype = src["source_type"]
            sources_by_type[stype] = sources_by_type.get(stype, 0) + 1

        if newly_extracted_ids:
            ext_state["extracted_source_ids"] = sorted(extracted_ids)
            ext_state["last_extracted_at"] = utc_now_iso()
            ext_state["last_job_id"] = job_id
            self._save_skill_extraction_state(ext_state)

        summary = (
            f"EXTRACT_SKILLS 完了 (抽出ソース={len(newly_extracted_ids)}件, "
            f"Gemma4専用={gemma4_written_total}件, 共通安全={shared_written_total}件"
            + (f", 隔離={quarantined_total}件" if quarantined_total else "")
            + ")"
        )
        return {
            "request_id": job_id,
            "extracted_sources_count": len(newly_extracted_ids),
            "skipped_already_extracted": skipped_already_extracted,
            "skipped_missing_human_why": skipped_missing_human_why,
            "gemma4_only_written": gemma4_written_total,
            "shared_written": shared_written_total,
            "quarantined_count": quarantined_total,
            "sources_by_type": sources_by_type,
            "gemma4_only_path": str(self.project_dir / "learning" / "gemma4_only_skills.jsonl"),
            "shared_path": str(self.project_dir / "learning" / "shared_skills.jsonl"),
            "summary": summary,
        }

    def _execute_extract_skills(self, job_id: str) -> Dict[str, Any]:
        return self.extract_skills(job_id=job_id)

    def process_pending_sheets_requests(self) -> Dict[str, Any]:
        """Drain Studio-enqueued durable Sheets requests (.manga/sheets-sync-requests/*.json)."""
        req_dir = self.project_dir / ".manga" / "sheets-sync-requests"
        if not req_dir.exists():
            return {"completed": [], "failed": []}
        completed: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        for path in sorted(req_dir.glob("*.json")):
            rec = read_json_file(path, default=None)
            if not isinstance(rec, dict):
                continue
            status = str(rec.get("status") or "").strip().upper()
            if status != "PENDING":
                continue
            req_id = str(rec.get("request_id") or path.stem)
            action = str(rec.get("action") or "").strip().upper()
            opts = rec.get("options") if isinstance(rec.get("options"), dict) else {}
            rec["attempts"] = int(rec.get("attempts") or 0) + 1
            rec["status"] = "PROCESSING"
            rec["updated_at"] = utc_now_iso()
            atomic_write_json(path, rec)
            try:
                if action == TRIGGER_SYNC_MASTER:
                    res = self.sync_master_to_sheets(force_archive_switch=bool(opts.get("force_archive_switch")))
                elif action == TRIGGER_EXTRACT_SKILLS:
                    res = self.extract_skills(
                        job_id=req_id,
                        include_studio_edits=bool(opts.get("include_studio_edits", True)),
                        include_ok_reflections=bool(opts.get("include_ok_reflections", True)),
                    )
                else:
                    raise ValidationError(f"未対応の Studio Sheets リクエストです: {action}")
                rec["status"] = "DONE"
                rec["summary"] = res.get("summary")
                rec["result"] = res
                rec["last_error"] = None
                rec["completed_at"] = utc_now_iso()
                rec["updated_at"] = utc_now_iso()
                atomic_write_json(path, rec)
                completed.append({"request_id": req_id, "action": action, "summary": res.get("summary")})
                try:
                    ctrl = self.sheets.get_control()
                    ctrl_status = str(ctrl.get("job_status") or "").strip()
                    ctrl_trigger = str(ctrl.get("action_trigger") or "").strip()
                    if ctrl_status not in (STATUS_AWAITING_APPROVAL, STATUS_PROCESSING) and (
                        not ctrl_trigger or ctrl_trigger == TRIGGER_IDLE
                    ):
                        self.sheets.update_control(
                            {
                                "job_status": STATUS_COMPLETED,
                                "error_code": "",
                                "error_log": "",
                                "action_trigger": TRIGGER_IDLE,
                                "progress_message": f"PC Studio 実行完了: {res.get('summary')}",
                            }
                        )
                except Exception:
                    pass
            except Exception as exc:
                rec["status"] = "FAILED"
                rec["last_error"] = str(exc)
                rec["updated_at"] = utc_now_iso()
                atomic_write_json(path, rec)
                failed.append({"request_id": req_id, "action": action, "error": str(exc)})
        return {"completed": completed, "failed": failed}

    def _download_and_upload_previs_refs_for_row(
        self,
        row: Dict[str, Any],
        panel: Dict[str, Any],
        master: Dict[str, Any],
        char_rows: Sequence[Dict[str, Any]] = (),
    ) -> Tuple[List[Dict[str, Any]], List[bytes]]:
        panel_id = str(row["panel_id"])
        self._validate_character_slots(row, master, char_rows=char_rows)
        uploaded_refs: List[Dict[str, Any]] = []
        raw_bytes_list: List[bytes] = []

        # 1. Group/composition previs (panel-level, primary authority)
        previs_all = str(row.get("previs_all") or "").strip()
        if previs_all:
            img_bytes = self.sheets.download_image(previs_all)
            raw_bytes_list.append(img_bytes)
            ref_id = f"sheets_previs_all_{panel_id}"[:80]
            saved = self.mgf.upload_reference_asset(panel_id, img_bytes, ref_id=ref_id)
            uploaded_refs.append(
                {
                    "id": saved["id"],
                    "path": saved["path"],
                    "origin": "sketch",
                    "purpose": "composition",
                    "enabled": True,
                    "scope": "panel",
                    "role": "previs_all",
                    "sha256": saved["sha256"],
                    "note": f"Sheets previs_all: {previs_all}",
                    "created_at": utc_now_iso(),
                }
            )

        # 2. N-character individual previs (keyed by panel_id + character_id)
        for entry in collect_panel_character_previs(row, char_rows):
            rel_path = str(entry.get("previs_image") or "").strip()
            cid = str(entry.get("character_id") or "").strip()
            cname = str(entry.get("character_name") or cid).strip()
            src = str(entry.get("source") or "queue_characters")
            if not rel_path:
                continue
            img_bytes = self.sheets.download_image(rel_path)
            raw_bytes_list.append(img_bytes)
            if src == "legacy_charA":
                raw_ref_id = f"sheets_previs_charA_{panel_id}"
                label = f"Sheets previs_charA ({cid})"
            elif src == "legacy_charB":
                raw_ref_id = f"sheets_previs_charB_{panel_id}"
                label = f"Sheets previs_charB ({cid})"
            else:
                raw_ref_id = f"sheets_previs_{panel_id}_{cid}"
                label = f"Sheets previs ({cname})"
            saved = self.mgf.upload_reference_asset(panel_id, img_bytes, ref_id=raw_ref_id[:80])
            uploaded_refs.append(
                {
                    "id": saved["id"],
                    "path": saved["path"],
                    "origin": "sketch",
                    "purpose": "pose",
                    "enabled": True,
                    "scope": "character",
                    "role": "previs_char",
                    "character_id": cid,
                    "label": label,
                    "sha256": saved["sha256"],
                    "note": f"Sheets {src} ({cid}): {rel_path}",
                    "created_at": utc_now_iso(),
                }
            )
        return uploaded_refs, raw_bytes_list

    def _upload_previs_refs_for_row(
        self,
        row: Dict[str, Any],
        panel: Dict[str, Any],
        master: Dict[str, Any],
        char_rows: Sequence[Dict[str, Any]] = (),
    ) -> List[Dict[str, Any]]:
        uploaded_refs, _ = self._download_and_upload_previs_refs_for_row(
            row, panel, master, char_rows=char_rows
        )
        return uploaded_refs

    def _decode_generated_png(self, output: Dict[str, Any]) -> bytes:
        b64 = output.get("image_b64")
        if isinstance(b64, str) and b64:
            clean = b64.split(",", 1)[1] if "," in b64 else b64
            return base64.b64decode(clean)
        return make_minimal_rgba_png(16, 16)

    def _execute_run_endpoint(self, job_id: str) -> Dict[str, Any]:
        state = self._preflight_draft_free()
        master = state.get("master") or {}

        queue_rows = self.sheets.list_queue()
        char_rows_all = self.sheets.list_queue_characters()
        char_rows_by_panel: Dict[str, List[Dict[str, Any]]] = {}
        for cr in char_rows_all:
            if isinstance(cr, dict):
                cpid = str(cr.get("panel_id") or "").strip()
                if cpid:
                    char_rows_by_panel.setdefault(cpid, []).append(cr)

        ready_rows = [
            r
            for r in queue_rows
            if str(r.get("status") or "").strip() == QUEUE_READY
            or (
                str(r.get("status") or "").strip() == QUEUE_PROCESSING
                and str(r.get("active_job_id") or "").strip() == job_id
            )
        ]
        if not ready_rows:
            return {"processed_panels": [], "revision_id": None, "summary": "Ready コマなし (0件)"}

        # Validate all Ready rows upfront before calling any external API
        validated_pairs: List[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]] = []
        for row in ready_rows:
            cpid = str(row.get("panel_id") or "").strip()
            page, panel = self._validate_queue_row_ready(row, master, char_rows=char_rows_by_panel.get(cpid, []))
            validated_pairs.append((row, page, panel))

        # Download & upload previs references upfront before any paid external API call
        batch_items: List[Dict[str, Any]] = []
        direction_requests: Dict[str, str] = {}
        queue_rows_by_panel: Dict[str, Dict[str, Any]] = {}
        original_direction_intents: Dict[str, str] = {}
        for row, page, panel in validated_pairs:
            panel_id = str(row["panel_id"]).strip()
            panel_char_rows = char_rows_by_panel.get(panel_id, [])
            self.sheets.update_queue_row(panel_id, {"status": QUEUE_PROCESSING, "active_job_id": job_id})
            self.worker_lock.heartbeat()

            dir_req = str(row.get("direction_request") or "").strip()
            if dir_req:
                direction_requests[panel_id] = dir_req
            queue_rows_by_panel[panel_id] = row
            original_direction_intents[panel_id] = str(
                panel.get("direction_note") or panel.get("direction") or ""
            ).strip()

            uploaded_refs, ref_bytes = self._download_and_upload_previs_refs_for_row(
                row, panel, master, char_rows=panel_char_rows
            )
            batch_items.append(
                {
                    "panel_id": panel_id,
                    "page_id": str(page.get("id") or ""),
                    "panel": panel,
                    "row": row,
                    "character_ids": resolve_panel_character_ids(row, panel, char_rows=panel_char_rows),
                    "uploaded_refs": uploaded_refs,
                    "ref_image_bytes": ref_bytes,
                    "direction_request": dir_req,
                    "previs_mode": resolve_previs_mode(row, char_rows=panel_char_rows),
                }
            )

        self._safe_update_control(
            {
                "request_id": job_id,
                "progress_message": f"Runpod 生成・SAM 切り抜き実行中 ({len(batch_items)}コマ)",
            }
        )
        panel_updates = self.pipeline.generate_and_segment_batch(
            job_id=job_id,
            call_prefix="endpoint",
            master=master,
            items=batch_items,
            provider="runpod_qwen_edit",
        )

        def _apply(m: Dict[str, Any]) -> Dict[str, Any]:
            before_snapshot = copy.deepcopy(m)
            for pid, upd in panel_updates.items():
                found = _find_panel(m, pid)
                if not found:
                    continue
                _, panel = found
                apply_segmented_panel_to_master(
                    panel,
                    uploaded_refs=upd["refs"],
                    uploaded_char_layers=upd.get("character_layers") or [],
                    primary_asset_file=upd.get("asset_file"),
                    upsert_ref_fn=_upsert_reference_asset,
                )
                if pid in direction_requests:
                    # Preserve canonical panel.direction_note; commit mobile addition to direction_request
                    panel["direction_request"] = direction_requests[pid][:2000]
            self._assert_endpoint_commit_contract(
                before_snapshot,
                m,
                allowed_panel_ids=list(panel_updates.keys()),
            )
            return m

        edits: List[Dict[str, Any]] = []
        panel_reasons: Dict[str, Dict[str, str]] = {}
        for pid, upd in panel_updates.items():
            dir_req = direction_requests.get(pid, "")
            if dir_req:
                panel_reasons[pid] = {"text": dir_req, "source": "manual"}
                edits.append(
                    {
                        "panel_id": pid,
                        "category": "追加演出指示",
                        "target_skill": "prompt_generation",
                        "reason": dir_req,
                        "reason_source": "manual",
                        "direction_intent": original_direction_intents.get(pid, ""),
                        "include_in_learning": True,
                    }
                )
            else:
                edits.append(
                    {
                        "panel_id": pid,
                        "category": "画像生成",
                        "target_skill": "prompt_generation",
                        "reason": (
                            f"Sheets RUN_ENDPOINT 反映 (request_id={job_id}, ext_request_id={upd.get('request_id') or 'skipped_locked'}, "
                            f"sam={upd.get('sam_model', 'none')})"
                        ),
                        "reason_source": "manual",
                        "include_in_learning": False,
                    }
                )

        commit_res = self.mgf.commit_via_working_draft(
            _apply,
            message=f"Sheets RUN_ENDPOINT 反映 ({len(panel_updates)}コマ) [{job_id}]",
            edits=edits,
            panel_reasons=panel_reasons,
            overall_reason=f"Sheets batch RUN_ENDPOINT {job_id}",
        )
        revision_id = (commit_res.get("head") or {}).get("id")
        if commit_res.get("changed"):
            self.state_store.upsert_job(job_id, {"committed_revision_id": revision_id})

        self._safe_update_control(
            {
                "request_id": job_id,
                "progress_message": f"MangaGitFlow 差分ビルド・ページ組版中 ({len(panel_updates)}コマ)",
            }
        )
        panel_to_page: Dict[str, str] = {}
        for pid, upd in panel_updates.items():
            self.mgf.start_build(operation="rebuild", panel=pid)
            self.mgf.wait_for_build(timeout_seconds=self.build_timeout_seconds)
            panel_to_page[pid] = str(upd.get("page_id") or "")

        latest_master = (self.mgf.get_state().get("master") or master)
        render_summary = self.pipeline.render_and_upload_affected_pages(
            job_id=job_id,
            revision_id=revision_id,
            master=latest_master,
            panel_to_page=panel_to_page,
        )
        uploaded_previews: Dict[str, str] = dict(render_summary.get("uploaded_panel_previews") or {})

        for pid, upd in panel_updates.items():
            preview_path = uploaded_previews.get(pid)
            if not preview_path:
                review_rel = f"2_Review_Images/{pid}_{revision_id or job_id[-8:]}.png"
                preview_path = self.sheets.upload_image(review_rel, upd["png_bytes"])
                uploaded_previews[pid] = preview_path
            latest_found = _find_panel(latest_master, pid)
            panel_char_rows = char_rows_by_panel.get(pid, [])
            queue_updates: Dict[str, Any] = {
                "status": QUEUE_DONE,
                "active_job_id": "",
                "preview_image": resolve_queue_preview_image(
                    queue_rows_by_panel.get(pid) or {}, char_rows=panel_char_rows
                ),
            }
            if latest_found:
                queue_updates["direction_note"] = format_panel_direction_note(latest_found[1])
                resolved_chars = resolve_panel_characters_from_master(latest_master, latest_found[1])
                if resolved_chars:
                    queue_updates["character_ids"] = format_character_ids_csv([c["character_id"] for c in resolved_chars])
                    queue_updates["character_names"] = format_character_names_display(resolved_chars)
            self.sheets.update_queue_row(pid, queue_updates)
            self.sheets.upsert_review_row(
                pid,
                {
                    "panel_id": pid,
                    "page_id": upd["page_id"],
                    "preview_image": preview_path,
                    "decision": "",
                    "applied_revision": revision_id or "",
                    "applied_job_id": job_id,
                },
            )

        return {
            "processed_panels": list(panel_updates.keys()),
            "revision_id": revision_id,
            "uploaded_previews": uploaded_previews,
            "uploaded_page_files": render_summary.get("uploaded_page_files") or {},
            "psd_files": render_summary.get("psd_files") or {},
            "sam_provenance": {pid: upd.get("sam_provenance") for pid, upd in panel_updates.items()},
            "summary": f"RUN_ENDPOINT 完了 ({len(panel_updates)}コマ, rev={revision_id})",
        }

    def _execute_run_rebuild(self, job_id: str) -> Dict[str, Any]:
        state = self._preflight_draft_free()
        master = state.get("master") or {}

        reviews = self.sheets.list_reviews()
        actionable = [
            r
            for r in reviews
            if str(r.get("decision") or "").strip() in (DECISION_REGEN, DECISION_PREVIS, DECISION_LAYOUT_ONLY)
            and str(r.get("applied_job_id") or "").strip() != job_id
            and not str(r.get("applied_revision") or "").strip()
        ]
        if not actionable:
            return {"processed_panels": [], "revision_id": None, "summary": "修正対象レビューなし (0件)"}

        queue_by_panel = {str(r.get("panel_id") or ""): r for r in self.sheets.list_queue()}
        char_rows_by_panel: Dict[str, List[Dict[str, Any]]] = {}
        for cr in self.sheets.list_queue_characters():
            if isinstance(cr, dict):
                cpid = str(cr.get("panel_id") or "").strip()
                if cpid:
                    char_rows_by_panel.setdefault(cpid, []).append(cr)
        regen_items: List[Dict[str, Any]] = []
        panel_to_page: Dict[str, str] = {}
        prev_review_states: Dict[str, Dict[str, Any]] = {}

        for rev in actionable:
            panel_id = str(rev.get("panel_id") or "").strip()
            decision = str(rev.get("decision") or "").strip()
            found = _find_panel(master, panel_id)
            if not found:
                raise ValidationError(f"2_Review の panel_id が正本に存在しません: {panel_id}")
            page, panel = found
            page_id = str(page.get("id") or "")
            panel_to_page[panel_id] = page_id
            prev_review_states[panel_id] = {
                "preview_image": str(rev.get("preview_image") or ""),
                "applied_revision": str(rev.get("applied_revision") or ""),
                "applied_job_id": str(rev.get("applied_job_id") or ""),
            }

            if decision in (DECISION_REGEN, DECISION_PREVIS):
                qrow = queue_by_panel.get(panel_id) or {"panel_id": panel_id}
                panel_char_rows = char_rows_by_panel.get(panel_id, [])
                char_ids = resolve_panel_character_ids(qrow, panel, char_rows=panel_char_rows)
                allow_all, allow_cids = self._resolve_review_lock_scope(
                    rev, panel, master, panel_char_ids=char_ids
                )
                if decision == DECISION_PREVIS:
                    if panel_id in queue_by_panel:
                        ready_ok, ready_reason = evaluate_queue_ready(qrow, char_rows=panel_char_rows)
                        if not ready_ok:
                            raise ValidationError(ready_reason)
                    uploaded_refs, ref_bytes = self._download_and_upload_previs_refs_for_row(
                        qrow, panel, master, char_rows=panel_char_rows
                    )
                else:
                    self._validate_character_slots(qrow, master, char_rows=panel_char_rows)
                    has_any_previs = bool(str(qrow.get("previs_all") or "").strip()) or any(
                        bool(str(e.get("previs_image") or "").strip())
                        for e in collect_panel_character_previs(qrow, panel_char_rows)
                    )
                    if has_any_previs:
                        uploaded_refs, ref_bytes = self._download_and_upload_previs_refs_for_row(
                            qrow, panel, master, char_rows=panel_char_rows
                        )
                    else:
                        uploaded_refs, ref_bytes = [], []
                base_seed = int((panel.get("visual") or {}).get("seed") or 3829102)
                regen_items.append(
                    {
                        "panel_id": panel_id,
                        "page_id": page_id,
                        "panel": panel,
                        "row": qrow,
                        "character_ids": char_ids,
                        "uploaded_refs": uploaded_refs,
                        "ref_image_bytes": ref_bytes,
                        "decision": decision,
                        "revision_instruction": str(rev.get("revision_instruction") or ""),
                        "direction_request": str(panel.get("direction_request") or qrow.get("direction_request") or "").strip(),
                        "previs_mode": resolve_previs_mode(qrow, char_rows=panel_char_rows),
                        "seed_override": _derive_revision_seed(base_seed, job_id, panel_id),
                        "allow_locked_regen": allow_all,
                        "allow_locked_character_ids": allow_cids,
                    }
                )

        regen_results: Dict[str, Dict[str, Any]] = {}
        if regen_items:
            self._safe_update_control(
                {
                    "request_id": job_id,
                    "progress_message": f"再生成・SAM 切り抜き実行中 ({len(regen_items)}コマ)",
                }
            )
            regen_results = self.pipeline.generate_and_segment_batch(
                job_id=job_id,
                call_prefix="rebuild",
                master=master,
                items=regen_items,
                provider="runpod_qwen_edit",
                allow_locked_regen=False,
            )

        def _apply(m: Dict[str, Any]) -> Dict[str, Any]:
            for rev in actionable:
                pid = str(rev.get("panel_id") or "").strip()
                decision = str(rev.get("decision") or "").strip()
                instruction = str(rev.get("revision_instruction") or "").strip()
                found = _find_panel(m, pid)
                if not found:
                    continue
                _, panel = found
                if decision == DECISION_LAYOUT_ONLY and instruction:
                    if panel.get("dialogue"):
                        panel["dialogue"][0]["text"] = instruction
                    else:
                        panel["direction_note"] = instruction
                elif pid in regen_results:
                    upd = regen_results[pid]
                    apply_segmented_panel_to_master(
                        panel,
                        uploaded_refs=upd["refs"],
                        uploaded_char_layers=upd.get("character_layers") or [],
                        primary_asset_file=upd.get("asset_file"),
                        upsert_ref_fn=_upsert_reference_asset,
                        allow_locked_regen=bool(upd.get("allow_locked_regen", False)),
                        allow_locked_character_ids=upd.get("allow_locked_character_ids"),
                    )
            return m

        edits: List[Dict[str, Any]] = []
        panel_reasons: Dict[str, Dict[str, str]] = {}
        pending_learning_sources: List[Dict[str, Any]] = []
        fp = self._master_fingerprint(master)
        episode_id = fp["episode_key"] or fp["project_key"] or ""
        for rev in actionable:
            pid = str(rev.get("panel_id") or "").strip()
            decision = str(rev.get("decision") or "").strip()
            reason_why = str(rev.get("reason_why") or "").strip()
            instruction = str(rev.get("revision_instruction") or "").strip()
            target_skill_raw = str(rev.get("target_skill") or "今回のみ").strip()
            mapped_skill = REVIEW_SKILL_MAP.get(target_skill_raw, "none")
            text_reason = reason_why or instruction or f"レビュー修正 ({decision})"
            panel_reasons[pid] = {"text": text_reason, "source": "manual"}
            edits.append(
                {
                    "panel_id": pid,
                    "category": decision,
                    "target_skill": mapped_skill,
                    "reason": text_reason,
                    "reason_source": "manual",
                    "include_in_learning": mapped_skill != "none",
                }
            )
            if target_skill_raw != "今回のみ" and reason_why:
                pending_learning_sources.append(
                    {
                        "source_id": f"rev:{job_id}:{pid}",
                        "source_type": "review_rebuild",
                        "source_job_id": job_id,
                        "panel_id": pid,
                        "page_id": panel_to_page.get(pid, ""),
                        "decision": decision,
                        "revision_instruction": instruction,
                        "reason_why": reason_why,
                        "target_skill": target_skill_raw,
                        "target_character_id": str(rev.get("target_character_id") or "").strip(),
                        "model_provider": "qwen_edit" if decision != DECISION_LAYOUT_ONLY else "layout_only",
                        "episode_id": episode_id,
                    }
                )

        commit_message = f"Sheets RUN_REBUILD 反映 ({len(actionable)}コマ) [{job_id}]"
        staged_res = self.mgf.stage_working_draft(
            _apply,
            panel_reasons=panel_reasons,
            overall_reason=f"Sheets review rebuild {job_id}",
        )
        if not staged_res.get("changed"):
            return {
                "awaiting_approval": False,
                "processed_panels": [str(r.get("panel_id")) for r in actionable],
                "revision_id": None,
                "draft_version": None,
                "summary": f"RUN_REBUILD 完了（差分なし, {len(actionable)}コマ）",
            }

        draft_version = str(staged_res["draft_version"])
        staged_master = staged_res["master"]
        render_summary = self.pipeline.render_and_upload_affected_pages(
            job_id=job_id,
            revision_id=None,
            master=staged_master,
            panel_to_page=panel_to_page,
        )
        uploaded_previews: Dict[str, str] = dict(render_summary.get("uploaded_panel_previews") or {})

        for rev in actionable:
            pid = str(rev.get("panel_id") or "").strip()
            if pid not in uploaded_previews and pid in regen_results:
                review_rel = f"2_Review_Images/{pid}_{job_id[-8:]}.png"
                uploaded_previews[pid] = self.sheets.upload_image(review_rel, regen_results[pid]["png_bytes"])
            if pid in uploaded_previews:
                self.sheets.upsert_review_row(pid, {"preview_image": uploaded_previews[pid]})

        actionable_panel_ids = [str(r.get("panel_id") or "").strip() for r in actionable]
        self._write_pending_approval(
            {
                "request_id": job_id,
                "trigger": TRIGGER_RUN_REBUILD,
                "draft_version": draft_version,
                "panel_ids": actionable_panel_ids,
                "panel_to_page": panel_to_page,
                "uploaded_previews": uploaded_previews,
                "uploaded_page_files": render_summary.get("uploaded_page_files") or {},
                "psd_files": render_summary.get("psd_files") or {},
                "prev_review_states": prev_review_states,
                "pending_learning_sources": pending_learning_sources,
                "edits": edits,
                "commit_message": commit_message,
                "created_at": utc_now_iso(),
            }
        )

        return {
            "awaiting_approval": True,
            "processed_panels": actionable_panel_ids,
            "revision_id": None,
            "draft_version": draft_version,
            "uploaded_previews": uploaded_previews,
            "uploaded_page_files": render_summary.get("uploaded_page_files") or {},
            "psd_files": render_summary.get("psd_files") or {},
            "summary": f"RUN_REBUILD 完了・人間承認待ち ({len(actionable)}コマ, draft={draft_version[:8]})",
        }

    def _execute_run_gemma4_revision(self, job_id: str) -> Dict[str, Any]:
        """Dedicated revision job separated from initial RUN_GEMMA4 script generation.

        Enforces the P0 human approval gate:
        1. Read human editor decisions + target_character_id + revision_instruction + human reason_why from 2_Review.
        2. Enforce per-character ID lock scope (only unlocked target_character_ids may regenerate).
        3. Gemma 4 translates revision instructions + Why (+ approved 3_Skill_Gemma4 + previs)
           into clean monochrome Qwen-Image-Edit prompts -> Runpod -> serial local SAM.
        4. Stage edits into Working Draft (HEAD stays unchanged!), render Draft composed page PNG ->
           Drive upload + Gemma 4 Vision re-review.
        5. Pause in AWAITING_APPROVAL: commit + Skill JSONL/Candidate persistence occur strictly on APPROVE_DRAFT.
        """
        from worker.gemma4_revision import (
            MockGemma4RevisionClient,
            extract_approved_skill_rules,
            has_valid_human_why,
            validate_and_partition_skill_candidates,
        )

        state = self._preflight_draft_free()
        master = state.get("master") or {}

        reviews = self.sheets.list_reviews()
        actionable = [
            r
            for r in reviews
            if str(r.get("decision") or "").strip() in (DECISION_REGEN, DECISION_PREVIS, DECISION_LAYOUT_ONLY)
            and str(r.get("applied_job_id") or "").strip() != job_id
            and not str(r.get("applied_revision") or "").strip()
        ]
        if not actionable:
            return {"processed_panels": [], "revision_id": None, "summary": "Gemma4修正対象レビューなし (0件)"}

        skill_rows = self.sheets.list_skills()
        approved_rules = extract_approved_skill_rules(skill_rows, target_model="qwen_edit")
        rev_client = self.gemma4_revision_client or MockGemma4RevisionClient()

        queue_by_panel = {str(r.get("panel_id") or ""): r for r in self.sheets.list_queue()}
        char_rows_by_panel: Dict[str, List[Dict[str, Any]]] = {}
        for cr in self.sheets.list_queue_characters():
            if isinstance(cr, dict):
                cpid = str(cr.get("panel_id") or "").strip()
                if cpid:
                    char_rows_by_panel.setdefault(cpid, []).append(cr)
        regen_items: List[Dict[str, Any]] = []
        revision_plans: Dict[str, Dict[str, Any]] = {}
        panel_to_page: Dict[str, str] = {}
        prev_review_states: Dict[str, Dict[str, Any]] = {}

        # 1. Validate upfront & ask Gemma 4 to translate image revision instructions
        for rev in actionable:
            panel_id = str(rev.get("panel_id") or "").strip()
            decision = str(rev.get("decision") or "").strip()
            found = _find_panel(master, panel_id)
            if not found:
                raise ValidationError(f"2_Review の panel_id が正本に存在しません: {panel_id}")
            page, panel = found
            page_id = str(page.get("id") or "")
            panel_to_page[panel_id] = page_id
            prev_review_states[panel_id] = {
                "preview_image": str(rev.get("preview_image") or ""),
                "applied_revision": str(rev.get("applied_revision") or ""),
                "applied_job_id": str(rev.get("applied_job_id") or ""),
            }

            if decision in (DECISION_REGEN, DECISION_PREVIS):
                qrow = queue_by_panel.get(panel_id) or {"panel_id": panel_id}
                panel_char_rows = char_rows_by_panel.get(panel_id, [])
                char_ids = resolve_panel_character_ids(qrow, panel, char_rows=panel_char_rows)
                allow_all, allow_cids = self._resolve_review_lock_scope(
                    rev, panel, master, panel_char_ids=char_ids
                )
                if decision == DECISION_PREVIS:
                    if panel_id in queue_by_panel:
                        ready_ok, ready_reason = evaluate_queue_ready(qrow, char_rows=panel_char_rows)
                        if not ready_ok:
                            raise ValidationError(ready_reason)
                    uploaded_refs, ref_bytes = self._download_and_upload_previs_refs_for_row(
                        qrow, panel, master, char_rows=panel_char_rows
                    )
                else:
                    self._validate_character_slots(qrow, master, char_rows=panel_char_rows)
                    has_any_previs = bool(str(qrow.get("previs_all") or "").strip()) or any(
                        bool(str(e.get("previs_image") or "").strip())
                        for e in collect_panel_character_previs(qrow, panel_char_rows)
                    )
                    if has_any_previs:
                        uploaded_refs, ref_bytes = self._download_and_upload_previs_refs_for_row(
                            qrow, panel, master, char_rows=panel_char_rows
                        )
                    else:
                        uploaded_refs, ref_bytes = [], []

                instruction = str(rev.get("revision_instruction") or "").strip()
                human_why = str(rev.get("reason_why") or "").strip()
                panel_for_plan = panel
                if len(allow_cids) == 1 and not allow_all:
                    panel_for_plan = copy.deepcopy(panel)
                    panel_vis = panel_for_plan.setdefault("visual", {})
                    if isinstance(panel_vis, dict):
                        panel_vis["character"] = allow_cids[0]
                plan_out = rev_client.plan_panel_revision(
                    panel_id=panel_id,
                    panel=panel_for_plan,
                    master=master,
                    decision=decision,
                    revision_instruction=instruction,
                    human_why=human_why,
                    approved_skill_rules=approved_rules,
                    previs_images=ref_bytes,
                )
                revision_plans[panel_id] = plan_out
                base_seed = int((panel.get("visual") or {}).get("seed") or 3829102)
                regen_items.append(
                    {
                        "panel_id": panel_id,
                        "page_id": page_id,
                        "panel": panel,
                        "row": qrow,
                        "character_ids": char_ids,
                        "uploaded_refs": uploaded_refs,
                        "ref_image_bytes": ref_bytes,
                        "decision": decision,
                        "revision_instruction": instruction,
                        "direction_request": str(panel.get("direction_request") or qrow.get("direction_request") or "").strip(),
                        "previs_mode": resolve_previs_mode(qrow, char_rows=panel_char_rows),
                        "prompt_override": plan_out.get("qwen_prompt"),
                        "negative_prompt_override": plan_out.get("negative_prompt"),
                        "seed_override": _derive_revision_seed(base_seed, job_id, panel_id),
                        "allow_locked_regen": allow_all,
                        "allow_locked_character_ids": allow_cids,
                    }
                )

        # 2. Runpod -> Serial Local SAM -> /api/asset
        regen_results: Dict[str, Dict[str, Any]] = {}
        if regen_items:
            self._safe_update_control(
                {
                    "request_id": job_id,
                    "progress_message": f"Gemma4修正プロンプトで再生成・SAM切り抜き実行中 ({len(regen_items)}コマ)",
                }
            )
            regen_results = self.pipeline.generate_and_segment_batch(
                job_id=job_id,
                call_prefix="gemma4_rev",
                master=master,
                items=regen_items,
                provider="runpod_qwen_edit",
                allow_locked_regen=False,
            )

        # 3. Stage into Working Draft (never auto-commit canonical master before human approval)
        def _apply(m: Dict[str, Any]) -> Dict[str, Any]:
            for rev in actionable:
                pid = str(rev.get("panel_id") or "").strip()
                decision = str(rev.get("decision") or "").strip()
                instruction = str(rev.get("revision_instruction") or "").strip()
                found = _find_panel(m, pid)
                if not found:
                    continue
                _, panel = found
                if decision == DECISION_LAYOUT_ONLY and instruction:
                    if panel.get("dialogue"):
                        panel["dialogue"][0]["text"] = instruction
                    else:
                        panel["direction_note"] = instruction
                elif pid in regen_results:
                    upd = regen_results[pid]
                    apply_segmented_panel_to_master(
                        panel,
                        uploaded_refs=upd["refs"],
                        uploaded_char_layers=upd.get("character_layers") or [],
                        primary_asset_file=upd.get("asset_file"),
                        upsert_ref_fn=_upsert_reference_asset,
                        allow_locked_regen=bool(upd.get("allow_locked_regen", False)),
                        allow_locked_character_ids=upd.get("allow_locked_character_ids"),
                    )
            return m

        edits: List[Dict[str, Any]] = []
        panel_reasons: Dict[str, Dict[str, str]] = {}
        for rev in actionable:
            pid = str(rev.get("panel_id") or "").strip()
            decision = str(rev.get("decision") or "").strip()
            reason_why = str(rev.get("reason_why") or "").strip()
            instruction = str(rev.get("revision_instruction") or "").strip()
            target_skill_raw = str(rev.get("target_skill") or "今回のみ").strip()
            mapped_skill = REVIEW_SKILL_MAP.get(target_skill_raw, "none")
            text_reason = reason_why or instruction or f"Gemma4修正 ({decision})"
            panel_reasons[pid] = {"text": text_reason, "source": "manual"}
            edits.append(
                {
                    "panel_id": pid,
                    "category": f"Gemma4修正:{decision}",
                    "target_skill": mapped_skill,
                    "reason": text_reason,
                    "reason_source": "manual",
                    "include_in_learning": bool(has_valid_human_why(reason_why) and mapped_skill != "none"),
                }
            )

        commit_message = f"Sheets RUN_GEMMA4_REVISION 反映 ({len(actionable)}コマ) [{job_id}]"
        staged_res = self.mgf.stage_working_draft(
            _apply,
            panel_reasons=panel_reasons,
            overall_reason=f"Sheets Gemma4 revision {job_id}",
        )
        if not staged_res.get("changed"):
            return {
                "awaiting_approval": False,
                "processed_panels": [str(r.get("panel_id")) for r in actionable],
                "revision_id": None,
                "draft_version": None,
                "uploaded_previews": {},
                "uploaded_page_files": {},
                "psd_files": {},
                "re_reviews": {},
                "skill_jsonl": {
                    "gemma4_only_written": 0,
                    "shared_written": 0,
                    "quarantined_count": 0,
                    "skipped_missing_human_why": [],
                },
                "summary": f"RUN_GEMMA4_REVISION 完了（差分なし, {len(actionable)}コマ）",
            }

        draft_version = str(staged_res["draft_version"])
        staged_master = staged_res["master"]
        render_summary = self.pipeline.render_and_upload_affected_pages(
            job_id=job_id,
            revision_id=None,
            master=staged_master,
            panel_to_page=panel_to_page,
            return_page_bytes=True,
        )
        uploaded_previews: Dict[str, str] = dict(render_summary.get("uploaded_panel_previews") or {})
        page_png_bytes_map: Dict[str, bytes] = dict(render_summary.get("page_png_bytes") or {})

        # 4. Gemma 4 Vision Re-Review (advisory on staged Draft PNG) & queue learning sources (P1-02: Skill extraction is decoupled to EXTRACT_SKILLS)
        self._safe_update_control(
            {
                "request_id": job_id,
                "progress_message": f"Gemma4 Vision 再レビュー・承認待ち準備中 ({len(actionable)}コマ)",
            }
        )
        re_reviews: Dict[str, Dict[str, Any]] = {}
        skill_jsonl_summary: Dict[str, Any] = {
            "gemma4_only_written": 0,
            "shared_written": 0,
            "quarantined_count": 0,
            "deferred_to_extract_skills": True,
            "queued_learning_sources": 0,
            "skipped_missing_human_why": [],
            "gemma4_only_path": str(self.project_dir / "learning" / "gemma4_only_skills.jsonl"),
            "shared_path": str(self.project_dir / "learning" / "shared_skills.jsonl"),
        }
        pending_learning_sources: List[Dict[str, Any]] = []
        pending_audit_entries: List[Dict[str, Any]] = []
        fp = self._master_fingerprint(master)
        episode_id = fp["episode_key"] or fp["project_key"] or ""

        for rev in actionable:
            pid = str(rev.get("panel_id") or "").strip()
            page_id = panel_to_page.get(pid, "")
            decision = str(rev.get("decision") or "").strip()
            instruction = str(rev.get("revision_instruction") or "").strip()
            human_why = str(rev.get("reason_why") or "").strip()
            target_skill_raw = str(rev.get("target_skill") or "今回のみ").strip()

            composed_png = page_png_bytes_map.get(page_id)
            cutout_png = (regen_results.get(pid) or {}).get("png_bytes")
            re_review_out: Optional[Dict[str, Any]] = None
            if composed_png:
                re_review_out = rev_client.review_composed_page(
                    panel_id=pid,
                    page_id=page_id,
                    decision=decision,
                    revision_instruction=instruction,
                    human_why=human_why,
                    composed_page_png=composed_png,
                    panel_cutout_png=cutout_png,
                )
                re_reviews[pid] = re_review_out

            if pid not in uploaded_previews and pid in regen_results:
                review_rel = f"2_Review_Images/{pid}_{job_id[-8:]}.png"
                uploaded_previews[pid] = self.sheets.upload_image(review_rel, regen_results[pid]["png_bytes"])
            if pid in uploaded_previews:
                self.sheets.upsert_review_row(pid, {"preview_image": uploaded_previews[pid]})

            # P1-02: Do NOT split/write Skill candidates inline during work revision.
            # Record validated human Why source for later batch extraction via EXTRACT_SKILLS.
            if target_skill_raw != "今回のみ":
                if not has_valid_human_why(human_why):
                    skill_jsonl_summary["skipped_missing_human_why"].append(pid)
                else:
                    pending_learning_sources.append(
                        {
                            "source_id": f"rev:{job_id}:{pid}",
                            "source_type": "review_revision",
                            "source_job_id": job_id,
                            "panel_id": pid,
                            "page_id": page_id,
                            "decision": decision,
                            "revision_instruction": instruction,
                            "reason_why": human_why,
                            "target_skill": target_skill_raw,
                            "target_character_id": str(rev.get("target_character_id") or "").strip(),
                            "re_review_verdict": (re_review_out or {}).get("verdict"),
                            "model_provider": "qwen_edit" if decision != DECISION_LAYOUT_ONLY else "layout_only",
                            "episode_id": episode_id,
                        }
                    )
                    skill_jsonl_summary["queued_learning_sources"] += 1

            pending_audit_entries.append(
                {
                    "timestamp": utc_now_iso(),
                    "job_id": job_id,
                    "revision_id": None,
                    "panel_id": pid,
                    "page_id": page_id,
                    "decision": decision,
                    "human_why_present": has_valid_human_why(human_why),
                    "target_skill": target_skill_raw,
                    "re_review_verdict": (re_review_out or {}).get("verdict"),
                    "re_review_summary_ja": (re_review_out or {}).get("summary_ja"),
                    "skill_extraction_deferred": True,
                }
            )

        actionable_panel_ids = [str(r.get("panel_id") or "").strip() for r in actionable]
        self._write_pending_approval(
            {
                "request_id": job_id,
                "trigger": TRIGGER_RUN_GEMMA4_REVISION,
                "draft_version": draft_version,
                "panel_ids": actionable_panel_ids,
                "panel_to_page": panel_to_page,
                "uploaded_previews": uploaded_previews,
                "uploaded_page_files": render_summary.get("uploaded_page_files") or {},
                "psd_files": render_summary.get("psd_files") or {},
                "prev_review_states": prev_review_states,
                "re_reviews": re_reviews,
                "pending_learning_sources": pending_learning_sources,
                "pending_audit_entries": pending_audit_entries,
                "skipped_missing_human_why": skill_jsonl_summary["skipped_missing_human_why"],
                "edits": edits,
                "commit_message": commit_message,
                "created_at": utc_now_iso(),
            }
        )

        verdict_tags = ", ".join(f"{pid}:{r.get('verdict')}" for pid, r in re_reviews.items())
        return {
            "awaiting_approval": True,
            "processed_panels": actionable_panel_ids,
            "revision_id": None,
            "draft_version": draft_version,
            "uploaded_previews": uploaded_previews,
            "uploaded_page_files": render_summary.get("uploaded_page_files") or {},
            "psd_files": render_summary.get("psd_files") or {},
            "re_reviews": re_reviews,
            "skill_jsonl": skill_jsonl_summary,
            "summary": (
                f"RUN_GEMMA4_REVISION 完了・人間承認待ち ({len(actionable)}コマ, draft={draft_version[:8]}"
                + (f", 検収={verdict_tags}" if verdict_tags else "")
                + ")"
            ),
        }

    def _execute_run_gemma4(self, job_id: str, *, control: Dict[str, Any]) -> Dict[str, Any]:
        """Run Gemma 4 director pipeline (v1.0 or v1.2 BATON_HANDOFF) -> Layer 1 validation -> Working Draft commit."""
        from worker.gemma4_bridge import (
            Gemma4StateStore,
            LiveGemma4DirectorClient,
            LiveGemma4V12DirectorClient,
            MockGemma4DirectorClient,
            MockGemma4V12DirectorClient,
            apply_gemma4_output_to_master,
            build_previs_assets_from_queue_rows,
            compile_v12_output_to_master,
            run_gemma4_chunk_pipeline,
            run_gemma4_v12_chunk_pipeline,
        )

        state = self._preflight_draft_free()
        master = state.get("master") or {}

        raw_baton = control.get("baton_handoff")
        baton_handoff: Optional[Dict[str, Any]] = None
        if isinstance(raw_baton, str) and raw_baton.strip():
            try:
                parsed_baton = json.loads(raw_baton)
                if isinstance(parsed_baton, dict):
                    baton_handoff = parsed_baton
            except json.JSONDecodeError as exc:
                raise ValidationError(f"4_Control.baton_handoff の JSON 解析に失敗しました: {exc}") from exc
        elif isinstance(raw_baton, dict):
            baton_handoff = raw_baton

        contract_ver = str(control.get("contract_version") or "").strip()
        use_v12 = (
            baton_handoff is not None
            or contract_ver in ("1.2", "1.2.0")
            or isinstance(self.gemma4_client, (MockGemma4V12DirectorClient, LiveGemma4V12DirectorClient))
        )

        queue_rows = self.sheets.list_queue()
        char_rows_all = self.sheets.list_queue_characters()
        char_rows_by_panel: Dict[str, List[Dict[str, Any]]] = {}
        for cr in char_rows_all:
            if isinstance(cr, dict):
                cpid = str(cr.get("panel_id") or "").strip()
                if cpid:
                    char_rows_by_panel.setdefault(cpid, []).append(cr)
        skill_rows = self.sheets.list_skills()

        raw_panel_ids = control.get("panel_ids")
        target_panel_ids: Optional[List[str]] = None
        if isinstance(raw_panel_ids, list):
            target_panel_ids = [str(p).strip() for p in raw_panel_ids if str(p).strip()]
        elif isinstance(raw_panel_ids, str) and raw_panel_ids.strip():
            target_panel_ids = [p.strip() for p in raw_panel_ids.split(",") if p.strip()]

        if target_panel_ids is None and isinstance(baton_handoff, dict) and baton_handoff.get("target_pages"):
            baton_pids = [
                str(sp.get("panel_id") or sp.get("id") or "").strip()
                for tp in baton_handoff.get("target_pages") or []
                for sp in tp.get("panels") or []
                if str(sp.get("panel_id") or sp.get("id") or "").strip()
            ]
            if baton_pids:
                target_panel_ids = baton_pids

        ready_rows = [
            r
            for r in queue_rows
            if str(r.get("status") or "").strip() == QUEUE_READY
            or (
                str(r.get("status") or "").strip() == QUEUE_PROCESSING
                and str(r.get("active_job_id") or "").strip() == job_id
            )
        ]
        if target_panel_ids is None and ready_rows:
            target_panel_ids = [str(r.get("panel_id") or "").strip() for r in ready_rows if str(r.get("panel_id") or "").strip()]

        scene_id = str(control.get("scene_id") or "").strip() or None
        if not scene_id and isinstance(baton_handoff, dict):
            tps = baton_handoff.get("target_pages") or []
            if tps:
                scene_id = str(tps[0].get("scene_id") or "").strip() or None
        chunk_id = str(control.get("chunk_id") or (baton_handoff or {}).get("baton_id") or f"chunk_{job_id[-12:]}").strip()
        if not target_panel_ids and not scene_id and not (baton_handoff and baton_handoff.get("target_pages")):
            return {"processed_panels": [], "revision_id": None, "summary": "RUN_GEMMA4 対象コマなし (0件)"}

        # Validate Ready preconditions & explicit character slots on any matching 1_Queue rows before external calls
        queue_by_panel = {str(r.get("panel_id") or "").strip(): r for r in queue_rows}
        if target_panel_ids:
            for pid in target_panel_ids:
                if pid in queue_by_panel:
                    qrow = queue_by_panel[pid]
                    if use_v12 and _find_panel(master, pid) is None:
                        ready_ok, ready_reason = evaluate_queue_ready(qrow, char_rows=char_rows_by_panel.get(pid, []))
                        if not ready_ok:
                            raise ValidationError(ready_reason)
                        self._validate_character_slots(qrow, master, char_rows=char_rows_by_panel.get(pid, []))
                    else:
                        self._validate_queue_row_ready(
                            qrow, master, char_rows=char_rows_by_panel.get(pid, [])
                        )

        # Resolve panel list for previs attachment when scene_id only was specified
        previs_panel_ids = list(target_panel_ids or [])
        if not previs_panel_ids and scene_id:
            for page in master.get("pages") or []:
                if str(page.get("scene_id") or "") == scene_id:
                    for p in page.get("panels") or []:
                        if p.get("id"):
                            previs_panel_ids.append(str(p["id"]))

        direction_requests: Dict[str, str] = {}
        original_direction_intents: Dict[str, str] = {}
        for pid in previs_panel_ids:
            qrow = queue_by_panel.get(pid)
            if qrow:
                dir_req = str(qrow.get("direction_request") or "").strip()
                if dir_req:
                    direction_requests[pid] = dir_req
            found = _find_panel(master, pid)
            if found:
                _, p_obj = found
                original_direction_intents[pid] = str(
                    p_obj.get("direction_note") or p_obj.get("direction") or ""
                ).strip()

        previs_assets, previs_image_bytes = build_previs_assets_from_queue_rows(
            queue_rows=queue_rows,
            panel_ids=previs_panel_ids,
            download_image=self.sheets.download_image,
            queue_char_rows=char_rows_all,
        )

        # Remember prior queue statuses and mark active queue rows as processing
        prev_queue_states: Dict[str, Dict[str, Any]] = {}
        for pid in previs_panel_ids:
            if pid in queue_by_panel:
                prev_q = queue_by_panel[pid]
                prev_queue_states[pid] = {
                    "status": str(prev_q.get("status") or QUEUE_PENDING),
                    "active_job_id": str(prev_q.get("active_job_id") or ""),
                }
                self.sheets.update_queue_row(pid, {"status": QUEUE_PROCESSING, "active_job_id": job_id})

        qa_log_path = self.project_dir / ".manga" / "gemma4_qa_logs.jsonl"
        gemma4_state_store = self.gemma4_state_store or Gemma4StateStore(
            self.project_dir / ".manga" / "gemma4_state.json"
        )

        try:
            if use_v12:
                if isinstance(self.gemma4_client, (MockGemma4V12DirectorClient, LiveGemma4V12DirectorClient)):
                    v12_client: Any = self.gemma4_client
                elif isinstance(self.gemma4_client, LiveGemma4DirectorClient):
                    v12_client = LiveGemma4V12DirectorClient(client_override=self.gemma4_client.client)
                else:
                    v12_client = MockGemma4V12DirectorClient()
                result = run_gemma4_v12_chunk_pipeline(
                    master=master,
                    request_id=job_id,
                    baton_id=chunk_id,
                    baton_handoff=baton_handoff,
                    scene_id=scene_id,
                    panel_ids=target_panel_ids,
                    skill_rows=skill_rows,
                    queue_rows=queue_rows,
                    previs_assets=previs_assets,
                    previs_image_bytes=previs_image_bytes,
                    gemma4_state_store=gemma4_state_store,
                    director_client=v12_client,
                    qa_log_path=qa_log_path,
                )
            else:
                gemma4_client = self.gemma4_client or MockGemma4DirectorClient()
                result = run_gemma4_chunk_pipeline(
                    master=master,
                    request_id=job_id,
                    chunk_id=chunk_id,
                    scene_id=scene_id,
                    panel_ids=target_panel_ids,
                    skill_rows=skill_rows,
                    previs_assets=previs_assets,
                    previs_image_bytes=previs_image_bytes,
                    gemma4_state_store=gemma4_state_store,
                    director_client=gemma4_client,
                    qa_log_path=qa_log_path,
                    beat_summary=str(control.get("beat_summary") or "").strip() or None,
                    direction_intent=str(control.get("direction_intent") or "").strip() or None,
                    setting=str(control.get("setting") or "").strip() or None,
                    direction_requests=direction_requests,
                )

            gemma4_output = result["gemma4_output"]
            resolved_scene_id = result["scene_id"]
            resolved_panel_ids = result["panel_ids"]

            # Upload previs reference assets to MangaGitFlow if present in 1_Queue / 1_Queue_Characters
            uploaded_refs_by_panel: Dict[str, List[Dict[str, Any]]] = {}
            for pid in resolved_panel_ids:
                qrow = queue_by_panel.get(pid)
                panel_char_rows = char_rows_by_panel.get(pid, [])
                if qrow:
                    has_any_previs = bool(str(qrow.get("previs_all") or "").strip()) or any(
                        bool(str(e.get("previs_image") or "").strip())
                        for e in collect_panel_character_previs(qrow, panel_char_rows)
                    )
                    if has_any_previs:
                        found = _find_panel(master, pid)
                        panel_stub = found[1] if found else {"id": pid}
                        uploaded_refs_by_panel[pid] = self._upload_previs_refs_for_row(
                            qrow, panel_stub, master, char_rows=panel_char_rows
                        )

            def _apply(m: Dict[str, Any]) -> Dict[str, Any]:
                if use_v12:
                    updated = compile_v12_output_to_master(
                        m,
                        gemma4_output,
                        baton_input=result["input_payload"],
                        uploaded_refs_by_panel=uploaded_refs_by_panel,
                    )
                else:
                    updated = apply_gemma4_output_to_master(m, gemma4_output)
                    for pid, refs in uploaded_refs_by_panel.items():
                        found = _find_panel(updated, pid)
                        if found:
                            for ref in refs:
                                _upsert_reference_asset(found[1], ref)
                for pid, dir_req in direction_requests.items():
                    found = _find_panel(updated, pid)
                    if found:
                        found[1]["direction_request"] = dir_req[:2000]
                return updated

            edits: List[Dict[str, Any]] = []
            panel_reasons: Dict[str, Dict[str, str]] = {}
            for pid in resolved_panel_ids:
                dir_req = direction_requests.get(pid, "")
                if dir_req:
                    panel_reasons[pid] = {"text": dir_req, "source": "manual"}
                    edits.append(
                        {
                            "panel_id": pid,
                            "category": "Gemma4演出台本",
                            "target_skill": "prompt_generation",
                            "reason": dir_req,
                            "reason_source": "manual",
                            "direction_intent": original_direction_intents.get(pid, ""),
                            "include_in_learning": True,
                        }
                    )
                else:
                    panel_reasons[pid] = {"text": f"Gemma 4 chunk={chunk_id} 適用", "source": "manual"}
                    applied_ids = gemma4_output.get("applied_rule_ids") or [
                        r["rule_id"] for r in (result["input_payload"].get("skill_context") or {}).get("approved_rules", [])
                    ]
                    edits.append(
                        {
                            "panel_id": pid,
                            "category": "Gemma4演出台本",
                            "target_skill": "prompt_generation",
                            "reason": (
                                f"Gemma 4 中間JSON統合 (scene={resolved_scene_id}, chunk={chunk_id}, "
                                f"rules={','.join(applied_ids)})"
                            ),
                            "reason_source": "manual",
                            "include_in_learning": False,
                        }
                    )
            commit_message = f"Gemma 4 演出・台本・プロンプト反映 ({len(resolved_panel_ids)}コマ) [{job_id}]"
            staged_res = self.mgf.stage_working_draft(
                _apply,
                panel_reasons=panel_reasons,
                overall_reason=f"Sheets RUN_GEMMA4 {job_id} (chunk={chunk_id})",
            )
        finally:
            # Always restore prior 1_Queue statuses (Draft approval or error must not leave rows stuck in Processing)
            for pid, prev_q_state in prev_queue_states.items():
                self.sheets.update_queue_row(pid, prev_q_state)

        applied_out = gemma4_output.get("applied_rule_ids")
        if applied_out is None:
            applied_out = [
                r["rule_id"] for r in (result["input_payload"].get("skill_context") or {}).get("approved_rules", [])
            ]

        if not staged_res.get("changed"):
            return {
                "awaiting_approval": False,
                "contract_version": result.get("contract_version", "1.0.0"),
                "scene_id": resolved_scene_id,
                "chunk_id": chunk_id,
                "processed_panels": resolved_panel_ids,
                "applied_rule_ids": applied_out,
                "revision_id": None,
                "draft_version": None,
                "qa_log_path": str(qa_log_path),
                "gen_meta": result["gen_meta"],
                "summary": f"RUN_GEMMA4 完了（差分なし, chunk={chunk_id}）",
            }

        draft_version = str(staged_res["draft_version"])
        from worker.gemma4_bridge import extract_narrative_panel_snapshot

        staged_narrative_snapshot = extract_narrative_panel_snapshot(
            staged_res["master"], scene_id=resolved_scene_id, panel_ids=resolved_panel_ids
        )
        self._write_pending_approval(
            {
                "request_id": job_id,
                "trigger": TRIGGER_RUN_GEMMA4,
                "draft_version": draft_version,
                "staged_draft_version": draft_version,
                "staged_master_hash": stable_digest(staged_res["master"]),
                "staged_narrative_snapshot": staged_narrative_snapshot,
                "contract_version": result.get("contract_version", "1.0.0"),
                "scene_id": resolved_scene_id,
                "chunk_id": chunk_id,
                "next_state": result["next_state"],
                "panel_ids": resolved_panel_ids,
                "applied_rule_ids": applied_out,
                "qa_log_path": str(qa_log_path),
                "gen_meta": result["gen_meta"],
                "edits": edits,
                "commit_message": commit_message,
                "prev_queue_states": prev_queue_states,
                "created_at": utc_now_iso(),
            }
        )

        return {
            "awaiting_approval": True,
            "contract_version": result.get("contract_version", "1.0.0"),
            "scene_id": resolved_scene_id,
            "chunk_id": chunk_id,
            "processed_panels": resolved_panel_ids,
            "applied_rule_ids": applied_out,
            "revision_id": None,
            "draft_version": draft_version,
            "qa_log_path": str(qa_log_path),
            "gen_meta": result["gen_meta"],
            "summary": (
                f"RUN_GEMMA4 完了・人間承認待ち ({len(resolved_panel_ids)}コマ, "
                f"chunk={chunk_id}, draft={draft_version[:8]})"
            ),
        }

    def _execute_single_approval_sync(
        self,
        rec: Dict[str, Any],
        *,
        control_job_id: Optional[str] = None,
        persist_outbox: bool = True,
    ) -> Dict[str, Any]:
        """Execute Phase 2 external/Worker state sync for one COMMITTED approval-sync record (idempotent & retryable)."""
        approval_id = str(rec.get("approval_id") or "").strip()
        decision = str(rec.get("decision") or "").strip().upper()
        pending = rec.get("pending_payload") if isinstance(rec.get("pending_payload"), dict) else {}
        trigger = str(rec.get("trigger") or pending.get("trigger") or "")
        if not trigger and "scene_id" in pending:
            trigger = TRIGGER_RUN_GEMMA4
        revision_id = rec.get("revision_id")
        approved_ver = str(rec.get("approved_draft_version") or "")
        staged_ver = str(rec.get("staged_draft_version") or "")
        edited_after_stage = bool(rec.get("edited_after_stage"))
        actor = str(rec.get("actor") or "appsheet")
        source_job_id = str(pending.get("request_id") or rec.get("request_id") or control_job_id or approval_id)
        action_job_id = str(control_job_id or rec.get("action_request_id") or source_job_id)

        completed: set[str] = {str(s) for s in (rec.get("completed_steps") or []) if str(s).strip()}
        attempts = int(rec.get("sync_attempts") or 0) + 1
        gemma4_state_result: Optional[Dict[str, Any]] = rec.get("gemma4_state_result") if isinstance(rec.get("gemma4_state_result"), dict) else None
        out_detail: Dict[str, Any] = {
            "approval_id": approval_id,
            "decision": decision,
            "trigger": trigger,
            "actor": actor,
            "revision_id": revision_id,
            "draft_version": approved_ver or staged_ver or None,
            "edited_after_stage": edited_after_stage,
        }

        def _checkpoint(step: str, *, extra_gemma4: Optional[Dict[str, Any]] = None) -> None:
            completed.add(step)
            if persist_outbox and approval_id:
                self.mgf.update_approval_sync(
                    approval_id,
                    sync_status="PENDING",
                    completed_steps=sorted(completed),
                    sync_attempts=attempts,
                    last_error=None,
                    gemma4_state_result=extra_gemma4 if extra_gemma4 is not None else gemma4_state_result,
                )

        try:
            if decision == "APPROVED":
                resolved_panel_ids = [str(p) for p in (pending.get("panel_ids") or []) if str(p).strip()]
                out_detail["approved"] = True
                out_detail["processed_panels"] = resolved_panel_ids

                if "worker_state" not in completed:
                    for ver in [v for v in (approved_ver, staged_ver) if v]:
                        self.state_store.record_draft_resolution(
                            ver,
                            status="approved",
                            request_id=action_job_id,
                            revision_id=revision_id,
                            trigger=trigger or TRIGGER_APPROVE_DRAFT,
                        )
                    if source_job_id:
                        src_job = self.state_store.get_job(source_job_id)
                        if src_job and src_job.get("status") == STATUS_AWAITING_APPROVAL:
                            self.state_store.upsert_job(
                                source_job_id,
                                {
                                    "status": STATUS_COMPLETED,
                                    "committed_revision_id": revision_id,
                                    "completed_at": utc_now_iso(),
                                },
                            )
                    _checkpoint("worker_state")

                if "rebuild" not in completed:
                    if resolved_panel_ids:
                        for pid in resolved_panel_ids:
                            self.mgf.start_build(operation="rebuild", panel=pid)
                            self.mgf.wait_for_build(timeout_seconds=self.build_timeout_seconds)
                    else:
                        self.mgf.start_build(operation="rebuild")
                        self.mgf.wait_for_build(timeout_seconds=self.build_timeout_seconds)
                    _checkpoint("rebuild")

                latest_master = self.mgf.get_state().get("master") or {}

                if trigger == TRIGGER_RUN_GEMMA4:
                    from worker.gemma4_bridge import Gemma4StateStore, reconcile_gemma4_state_after_human_edit

                    resolved_scene_id = str(pending.get("scene_id") or "")
                    chunk_id = str(pending.get("chunk_id") or f"chunk_{source_job_id[-12:]}")
                    out_detail.update(
                        {
                            "contract_version": pending.get("contract_version", "1.0.0"),
                            "scene_id": resolved_scene_id,
                            "chunk_id": chunk_id,
                            "applied_rule_ids": pending.get("applied_rule_ids") or [],
                            "qa_log_path": pending.get("qa_log_path"),
                            "gen_meta": pending.get("gen_meta"),
                        }
                    )
                    if "gemma4_state" not in completed:
                        if resolved_scene_id and pending.get("next_state") is not None:
                            reconciled = reconcile_gemma4_state_after_human_edit(
                                staged_narrative_snapshot=pending.get("staged_narrative_snapshot"),
                                approved_master=latest_master,
                                staged_next_state=pending.get("next_state"),
                                edited_after_stage=edited_after_stage,
                                scene_id=resolved_scene_id,
                                panel_ids=resolved_panel_ids,
                                revision_id=revision_id,
                            )
                            gemma4_state_store = self.gemma4_state_store or Gemma4StateStore(
                                self.project_dir / ".manga" / "gemma4_state.json"
                            )
                            gemma4_state_store.save_scene_state(
                                resolved_scene_id,
                                chunk_id=chunk_id,
                                next_state=reconciled["next_state"],
                                last_panel_id=(reconciled.get("canonical_excerpt") or {}).get("last_panel_id")
                                or (resolved_panel_ids[-1] if resolved_panel_ids else None),
                                revision_id=revision_id,
                                job_id=action_job_id,
                                state_source=reconciled["state_source"],
                                canonical_excerpt=reconciled.get("canonical_excerpt"),
                            )
                            gemma4_state_result = {
                                "state_source": reconciled["state_source"],
                                "narrative_changed": reconciled["narrative_changed"],
                                "changed_fields": reconciled["changed_fields"],
                                "next_state_is_null": reconciled["next_state"] is None,
                            }
                        _checkpoint("gemma4_state", extra_gemma4=gemma4_state_result)
                    out_detail["gemma4_state_result"] = gemma4_state_result

                    if "sheets_queue" not in completed:
                        existing_queue = self.sheets.list_queue()
                        existing_chars = self.sheets.list_queue_characters()
                        synced_rows, synced_chars = build_queue_bundle_from_master(
                            latest_master, existing_queue, existing_chars
                        )
                        synced_by_panel = {str(r["panel_id"]): r for r in synced_rows}
                        char_rows_by_panel: Dict[str, List[Dict[str, Any]]] = {}
                        for cr in synced_chars:
                            cpid = str(cr.get("panel_id") or "").strip()
                            if cpid:
                                char_rows_by_panel.setdefault(cpid, []).append(cr)
                        try:
                            for cr in synced_chars:
                                if str(cr.get("panel_id") or "") in resolved_panel_ids:
                                    self.sheets.upsert_queue_character(
                                        str(cr["panel_id"]),
                                        str(cr["character_id"]),
                                        {k: v for k, v in cr.items() if k != "updated_at"},
                                    )
                        except NotImplementedError:
                            pass
                        for pid in resolved_panel_ids:
                            base_row = synced_by_panel.get(pid) or {}
                            panel_char_rows = char_rows_by_panel.get(pid, [])
                            q_upd = {
                                k: v
                                for k, v in base_row.items()
                                if k not in ("panel_id", "updated_at")
                            }
                            q_upd["status"] = QUEUE_DONE
                            q_upd["active_job_id"] = ""
                            q_upd["preview_image"] = resolve_queue_preview_image(base_row, char_rows=panel_char_rows)
                            self.sheets.update_queue_row(pid, q_upd)
                        _checkpoint("sheets_queue")

                    out_detail["summary"] = (
                        f"APPROVE_DRAFT 完了・正本反映 ({len(resolved_panel_ids)}コマ, "
                        f"chunk={chunk_id}, rev={revision_id})"
                    )

                elif trigger in (TRIGGER_RUN_REBUILD, TRIGGER_RUN_GEMMA4_REVISION):
                    uploaded_previews = dict(pending.get("uploaded_previews") or {})
                    out_detail.update(
                        {
                            "source_request_id": source_job_id,
                            "uploaded_previews": uploaded_previews,
                            "uploaded_page_files": pending.get("uploaded_page_files") or {},
                            "psd_files": pending.get("psd_files") or {},
                        }
                    )
                    if "sheets_review" not in completed:
                        for pid in resolved_panel_ids:
                            review_updates: Dict[str, Any] = {
                                "applied_revision": revision_id or "",
                                "applied_job_id": source_job_id,
                            }
                            if pid in uploaded_previews:
                                review_updates["preview_image"] = uploaded_previews[pid]
                            self.sheets.upsert_review_row(pid, review_updates)
                        _checkpoint("sheets_review")

                    if trigger == TRIGGER_RUN_REBUILD:
                        from worker.gemma4_revision import append_learning_source

                        recorded_sources = 0
                        if "skill_jsonl" not in completed:
                            for src in pending.get("pending_learning_sources") or []:
                                entry = dict(src)
                                entry["revision_id"] = revision_id
                                entry["human_edited_before_approval"] = edited_after_stage
                                entry["approval_actor"] = actor
                                entry["approved_at"] = utc_now_iso()
                                append_learning_source(project_dir=self.project_dir, entry=entry)
                                recorded_sources += 1
                            _checkpoint("skill_jsonl")
                        out_detail["learning_sources_recorded"] = recorded_sources
                        out_detail["summary"] = (
                            f"APPROVE_DRAFT 完了・RUN_REBUILD 正本反映 ({len(resolved_panel_ids)}コマ, rev={revision_id})"
                        )
                    else:
                        from worker.gemma4_revision import append_learning_source, append_revision_audit_log

                        skill_jsonl_summary: Dict[str, Any] = {
                            "gemma4_only_written": 0,
                            "shared_written": 0,
                            "quarantined_count": 0,
                            "deferred_to_extract_skills": True,
                            "learning_sources_recorded": 0,
                            "skipped_missing_human_why": list(pending.get("skipped_missing_human_why") or []),
                            "gemma4_only_path": str(self.project_dir / "learning" / "gemma4_only_skills.jsonl"),
                            "shared_path": str(self.project_dir / "learning" / "shared_skills.jsonl"),
                        }
                        if "skill_jsonl" not in completed:
                            for src in pending.get("pending_learning_sources") or []:
                                entry = dict(src)
                                entry["revision_id"] = revision_id
                                entry["human_edited_before_approval"] = edited_after_stage
                                entry["approval_actor"] = actor
                                entry["approved_at"] = utc_now_iso()
                                append_learning_source(project_dir=self.project_dir, entry=entry)
                                skill_jsonl_summary["learning_sources_recorded"] += 1
                            for audit_entry in pending.get("pending_audit_entries") or []:
                                entry = dict(audit_entry)
                                entry["revision_id"] = revision_id
                                entry["human_edited_before_approval"] = edited_after_stage
                                entry["approval_actor"] = actor
                                append_revision_audit_log(project_dir=self.project_dir, entry=entry)
                            _checkpoint("skill_jsonl")
                        out_detail["re_reviews"] = pending.get("re_reviews") or {}
                        out_detail["skill_jsonl"] = skill_jsonl_summary
                        out_detail["summary"] = (
                            f"APPROVE_DRAFT 完了・RUN_GEMMA4_REVISION 正本反映 ({len(resolved_panel_ids)}コマ, rev={revision_id})"
                        )
                else:
                    if "sheets_queue" not in completed:
                        sync_res = self.sync_queue()
                        out_detail["processed_panels"] = sync_res.get("panels") or []
                        _checkpoint("sheets_queue")
                    out_detail["summary"] = f"APPROVE_DRAFT 完了・正本反映 (rev={revision_id})"

                if "sheets_control" not in completed:
                    if control_job_id is None:
                        ctrl = self.sheets.get_control()
                        ctrl_req = _control_request_id(ctrl)
                        ctrl_status = str(ctrl.get("job_status") or "").strip()
                        if ctrl_status == STATUS_AWAITING_APPROVAL or ctrl_req in (source_job_id, action_job_id):
                            self.sheets.update_control(
                                {
                                    "job_status": STATUS_COMPLETED,
                                    "error_code": "",
                                    "error_log": "",
                                    "action_trigger": TRIGGER_IDLE,
                                    "progress_message": f"PC Studio 承認同期完了 (rev={revision_id})",
                                }
                            )
                    _checkpoint("sheets_control")

            elif decision == "REJECTED":
                out_detail.update(
                    {
                        "rejected": True,
                        "archived": bool(rec.get("archive")),
                        "archive": rec.get("archive"),
                        "summary": (
                            f"REJECT_DRAFT 完了・Draft退避 (正本・物語状態は不変, "
                            f"draft={approved_ver or staged_ver or 'none'})"
                        ),
                    }
                )
                if "worker_state" not in completed:
                    for ver in [v for v in (approved_ver, staged_ver) if v]:
                        self.state_store.record_draft_resolution(
                            ver,
                            status="rejected",
                            request_id=action_job_id,
                            revision_id=None,
                            trigger=trigger or TRIGGER_REJECT_DRAFT,
                        )
                    if source_job_id:
                        src_job = self.state_store.get_job(source_job_id)
                        if src_job and src_job.get("status") == STATUS_AWAITING_APPROVAL:
                            self.state_store.upsert_job(
                                source_job_id,
                                {"status": STATUS_COMPLETED, "completed_at": utc_now_iso()},
                            )
                    _checkpoint("worker_state")

                if "sheets_restore" not in completed:
                    if isinstance(pending.get("prev_queue_states"), dict):
                        for pid, prev_q_state in pending["prev_queue_states"].items():
                            self.sheets.update_queue_row(pid, prev_q_state)
                    if isinstance(pending.get("prev_review_states"), dict):
                        for pid, prev_r_state in pending["prev_review_states"].items():
                            self.sheets.upsert_review_row(pid, prev_r_state)
                    _checkpoint("sheets_restore")

                if "sheets_control" not in completed:
                    if control_job_id is None:
                        ctrl = self.sheets.get_control()
                        ctrl_req = _control_request_id(ctrl)
                        ctrl_status = str(ctrl.get("job_status") or "").strip()
                        if ctrl_status == STATUS_AWAITING_APPROVAL or ctrl_req in (source_job_id, action_job_id):
                            self.sheets.update_control(
                                {
                                    "job_status": STATUS_COMPLETED,
                                    "error_code": "",
                                    "error_log": "",
                                    "action_trigger": TRIGGER_IDLE,
                                    "progress_message": f"PC Studio 却下同期完了 (draft={(approved_ver or staged_ver)[:8]})",
                                }
                            )
                    _checkpoint("sheets_control")

            if persist_outbox and approval_id:
                self.mgf.update_approval_sync(
                    approval_id,
                    sync_status="DONE",
                    completed_steps=sorted(completed),
                    sync_attempts=attempts,
                    last_error=None,
                    gemma4_state_result=gemma4_state_result,
                )
            out_detail["sync_status"] = "DONE"
            return out_detail

        except Exception as exc:
            if persist_outbox and approval_id:
                try:
                    self.mgf.update_approval_sync(
                        approval_id,
                        sync_status="FAILED",
                        completed_steps=sorted(completed),
                        sync_attempts=attempts,
                        last_error=str(exc),
                        gemma4_state_result=gemma4_state_result,
                    )
                except Exception:
                    pass
            raise

    def process_pending_approval_syncs(
        self,
        *,
        target_approval_id: Optional[str] = None,
        control_job_id: Optional[str] = None,
        raise_on_target_error: bool = False,
    ) -> Dict[str, Any]:
        """Process COMMITTED approval-sync outbox records (PENDING / FAILED) with per-step retryability."""
        try:
            items = self.mgf.list_approval_sync(pending_only=True)
        except MgfBridgeError as exc:
            if exc.status_code == 404:
                return {"synced": [], "failed": [], "details": {}}
            return {"synced": [], "failed": [{"approval_id": target_approval_id, "error": str(exc)}], "details": {}}

        synced: List[str] = []
        failed: List[Dict[str, Any]] = []
        details: Dict[str, Dict[str, Any]] = {}
        # Process oldest committed first
        ordered = sorted(items, key=lambda r: str(r.get("committed_at") or r.get("created_at") or ""))
        for rec in ordered:
            aid = str(rec.get("approval_id") or "").strip()
            if not aid:
                continue
            if target_approval_id is not None and aid != target_approval_id:
                continue
            try:
                detail = self._execute_single_approval_sync(
                    rec,
                    control_job_id=control_job_id if aid == target_approval_id else None,
                )
                synced.append(aid)
                details[aid] = detail
            except Exception as exc:
                failed.append({"approval_id": aid, "error": str(exc)})
                if raise_on_target_error and (target_approval_id is None or aid == target_approval_id):
                    raise
        return {"synced": synced, "failed": failed, "details": details}

    def _execute_approve_draft(self, job_id: str, *, control: Dict[str, Any]) -> Dict[str, Any]:
        """Approve a staged Working Draft via unified Phase 1 gate, then execute retryable Phase 2 sync."""
        state = self.mgf.get_state()
        if (state.get("job") or {}).get("running"):
            raise MgfBusyError("MangaGitFlow で別ビルドが実行中です")

        pending = self._read_pending_approval()
        allow_edited = str(control.get("allow_edited_draft") or "").strip().lower() in ("1", "true", "yes")
        explicit_ver = str(control.get("expected_draft_version") or "").strip() or None
        pending_ver = str((pending or {}).get("staged_draft_version") or (pending or {}).get("draft_version") or "").strip() or None
        pending_approval_id = str((pending or {}).get("approval_id") or "").strip() or None
        expected_version = explicit_ver or (None if allow_edited else pending_ver)

        saved_draft = self.mgf.get_draft()
        if saved_draft is None:
            check_ver = explicit_ver or pending_ver
            res = self.state_store.get_draft_resolution(check_ver) if check_ver else None
            if res is None and check_ver is None and pending is None:
                last_res = self.state_store.get_last_resolved_draft()
                head_id = (state.get("head") or {}).get("id")
                if (
                    last_res is not None
                    and last_res.get("status") == "approved"
                    and head_id
                    and head_id == last_res.get("revision_id")
                ):
                    res = last_res
            if res is not None:
                if res.get("status") == "approved":
                    self._clear_pending_approval()
                    return {
                        "approved": True,
                        "already_approved": True,
                        "idempotent": True,
                        "revision_id": res.get("revision_id"),
                        "draft_version": res.get("draft_version"),
                        "summary": (
                            f"APPROVE_DRAFT 冪等完了・二重コミット防止 "
                            f"(draft={str(res.get('draft_version') or '')[:8]}, rev={res.get('revision_id')})"
                        ),
                    }
                if res.get("status") == "rejected":
                    raise DraftConflictError(
                        f"Working Draft (version={res.get('draft_version')}) は既に却下 (REJECT_DRAFT) 済みのため承認できません"
                    )

        commit_message = str(
            control.get("commit_message")
            or (pending or {}).get("commit_message")
            or f"Working Draft 承認コミット [{job_id}]"
        )
        edits = (pending or {}).get("edits") or []

        # Unified Phase 1 approval gate (shared identically by PC Studio and AppSheet)
        if pending is not None or saved_draft is None:
            try:
                gate_res = self.mgf.approve_pending(
                    expected_version=expected_version,
                    approval_id=pending_approval_id,
                    actor="appsheet",
                    action_request_id=job_id,
                    allow_edited_draft=allow_edited,
                    message=commit_message,
                    edits=edits,
                )
            except MgfBridgeError as exc:
                if exc.status_code != 404:
                    raise
                gate_res = None
            if gate_res is not None:
                approval_id = str(gate_res.get("approval_id") or pending_approval_id or "")
                revision_id = gate_res.get("revision_id") or (gate_res.get("head") or {}).get("id")
                resolved_ver = str(gate_res.get("draft_version") or expected_version or "")
                if revision_id:
                    self.state_store.upsert_job(
                        job_id,
                        {
                            "committed_revision_id": revision_id,
                            "draft_version": resolved_ver,
                            "approval_id": approval_id,
                        },
                    )
                if gate_res.get("idempotent") and gate_res.get("sync_status") == "DONE":
                    return {
                        "approved": True,
                        "already_approved": True,
                        "idempotent": True,
                        "approval_id": approval_id,
                        "revision_id": revision_id,
                        "draft_version": resolved_ver,
                        "edited_after_stage": bool(gate_res.get("edited_after_stage")),
                        "summary": (
                            f"APPROVE_DRAFT 冪等完了・二重コミット防止 "
                            f"(draft={resolved_ver[:8]}, rev={revision_id})"
                        ),
                    }
                sync_out = self.process_pending_approval_syncs(
                    target_approval_id=approval_id or None,
                    control_job_id=job_id,
                    raise_on_target_error=True,
                )
                detail = (sync_out.get("details") or {}).get(approval_id)
                if detail:
                    if gate_res.get("idempotent"):
                        detail["already_approved"] = True
                        detail["idempotent"] = True
                    return detail
                return {
                    "approved": True,
                    "approval_id": approval_id,
                    "revision_id": revision_id,
                    "draft_version": resolved_ver,
                    "summary": f"APPROVE_DRAFT 完了・正本反映 (rev={revision_id})",
                }

        # Fallback for servers without /api/approval/approve or non-pending plain Working Drafts
        commit_res = self.mgf.approve_working_draft(
            expected_version=expected_version,
            message=commit_message,
            edits=edits,
        )
        revision_id = (commit_res.get("head") or {}).get("id")
        resolved_ver = str(commit_res.get("draft_version") or (saved_draft or {}).get("version") or expected_version or "")
        staged_ver = str((pending or {}).get("staged_draft_version") or (pending or {}).get("draft_version") or resolved_ver)
        edited_after_stage = bool(staged_ver and resolved_ver and staged_ver != resolved_ver)
        if commit_res.get("changed"):
            self.state_store.upsert_job(
                job_id,
                {"committed_revision_id": revision_id, "draft_version": resolved_ver},
            )
        synthetic_rec = {
            "approval_id": pending_approval_id or job_id,
            "decision": "APPROVED",
            "trigger": str((pending or {}).get("trigger") or (TRIGGER_RUN_GEMMA4 if (pending and "scene_id" in pending) else "")),
            "actor": "appsheet",
            "request_id": (pending or {}).get("request_id") or job_id,
            "action_request_id": job_id,
            "revision_id": revision_id,
            "staged_draft_version": staged_ver,
            "approved_draft_version": resolved_ver,
            "edited_after_stage": edited_after_stage,
            "pending_payload": pending or {},
            "completed_steps": [],
            "sync_attempts": 0,
        }
        detail = self._execute_single_approval_sync(synthetic_rec, control_job_id=job_id, persist_outbox=False)
        self._clear_pending_approval()
        return detail

    def _execute_reject_draft(self, job_id: str, *, control: Dict[str, Any]) -> Dict[str, Any]:
        """Reject/archive a pending Working Draft via unified Phase 1 gate, then execute retryable Phase 2 sync."""
        pending = self._read_pending_approval()
        explicit_ver = str(control.get("expected_draft_version") or "").strip() or None
        pending_ver = str((pending or {}).get("staged_draft_version") or (pending or {}).get("draft_version") or "").strip() or None
        pending_approval_id = str((pending or {}).get("approval_id") or "").strip() or None
        expected_version = explicit_ver or pending_ver

        saved_draft = self.mgf.get_draft()
        if saved_draft is None:
            check_ver = expected_version
            res = self.state_store.get_draft_resolution(check_ver) if check_ver else None
            if res is None and check_ver is None and pending is None:
                last_res = self.state_store.get_last_resolved_draft()
                if last_res is not None and last_res.get("status") == "rejected":
                    res = last_res
            if res is not None:
                if res.get("status") == "approved":
                    raise DraftConflictError(
                        f"Working Draft (version={res.get('draft_version')}) は既に承認 (APPROVE_DRAFT) 済みのため却下できません"
                    )
                if res.get("status") == "rejected":
                    self._clear_pending_approval()
                    return {
                        "rejected": True,
                        "already_rejected": True,
                        "idempotent": True,
                        "archived": False,
                        "archive": None,
                        "draft_version": res.get("draft_version"),
                        "revision_id": None,
                        "summary": f"REJECT_DRAFT 冪等完了 (既に退避済み draft={str(res.get('draft_version') or '')[:8]})",
                    }

        if pending is not None or saved_draft is None:
            try:
                gate_res = self.mgf.reject_pending(
                    expected_version=expected_version,
                    approval_id=pending_approval_id,
                    actor="appsheet",
                    action_request_id=job_id,
                )
            except MgfBridgeError as exc:
                if exc.status_code != 404:
                    raise
                gate_res = None
            if gate_res is not None:
                approval_id = str(gate_res.get("approval_id") or pending_approval_id or "")
                rejected_ver = str(gate_res.get("draft_version") or expected_version or "")
                if gate_res.get("idempotent") and gate_res.get("sync_status") == "DONE":
                    return {
                        "rejected": True,
                        "already_rejected": True,
                        "idempotent": True,
                        "archived": False,
                        "archive": gate_res.get("archive"),
                        "approval_id": approval_id or None,
                        "draft_version": rejected_ver or None,
                        "revision_id": None,
                        "summary": f"REJECT_DRAFT 冪等完了 (既に退避済み draft={rejected_ver[:8]})",
                    }
                sync_out = self.process_pending_approval_syncs(
                    target_approval_id=approval_id or None,
                    control_job_id=job_id,
                    raise_on_target_error=True,
                )
                detail = (sync_out.get("details") or {}).get(approval_id)
                if detail:
                    if gate_res.get("idempotent"):
                        detail["already_rejected"] = True
                        detail["idempotent"] = True
                    return detail
                return {
                    "rejected": True,
                    "archived": gate_res.get("archived"),
                    "archive": gate_res.get("archive"),
                    "approval_id": approval_id or None,
                    "draft_version": rejected_ver or None,
                    "revision_id": None,
                    "summary": f"REJECT_DRAFT 完了・Draft退避 (正本・物語状態は不変, draft={rejected_ver or 'none'})",
                }

        reject_res = self.mgf.reject_working_draft(expected_version=expected_version)
        rejected_ver = str(reject_res.get("draft_version") or expected_version or "")
        synthetic_rec = {
            "approval_id": pending_approval_id or job_id,
            "decision": "REJECTED",
            "trigger": str((pending or {}).get("trigger") or TRIGGER_REJECT_DRAFT),
            "actor": "appsheet",
            "request_id": (pending or {}).get("request_id") or job_id,
            "action_request_id": job_id,
            "revision_id": None,
            "archive": reject_res.get("archive"),
            "staged_draft_version": str((pending or {}).get("staged_draft_version") or rejected_ver),
            "approved_draft_version": rejected_ver,
            "pending_payload": pending or {},
            "completed_steps": [],
            "sync_attempts": 0,
        }
        detail = self._execute_single_approval_sync(synthetic_rec, control_job_id=job_id, persist_outbox=False)
        detail["archived"] = reject_res.get("archived")
        self._clear_pending_approval()
        return detail

    def run_forever(self, *, max_iterations: Optional[int] = None) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        iterations = 0
        with self.worker_lock:
            while max_iterations is None or iterations < max_iterations:
                res = self._run_once_locked()
                results.append(res)
                iterations += 1
                if max_iterations is not None and iterations >= max_iterations:
                    break
                time.sleep(self.poll_interval_seconds)
        return results


def _build_sheets_client_from_args(args: argparse.Namespace) -> SheetsClient:
    if args.mock_sheets:
        return MockSheetsClient(
            state_path=Path(args.mock_sheets).resolve(),
            drive_dir=Path(args.mock_drive_dir).resolve() if args.mock_drive_dir else None,
        )
    if not args.spreadsheet_id:
        raise ValueError("--mock-sheets または --spreadsheet-id のいずれかを指定してください")
    from worker.google_auth import (
        DEFAULT_CLIENT_PATH,
        DEFAULT_TOKEN_PATH,
        GoogleOAuthProvider,
        GoogleServiceAccountProvider,
    )
    from worker.google_sheets_client import GoogleSheetsDriveClient

    oauth = GoogleOAuthProvider(
        client_path=Path(args.oauth_client or os.environ.get("MGF_GOOGLE_OAUTH_CLIENT_PATH") or DEFAULT_CLIENT_PATH),
        token_path=Path(args.oauth_token or os.environ.get("MGF_GOOGLE_OAUTH_TOKEN_PATH") or DEFAULT_TOKEN_PATH),
    )
    sa_path = args.sheets_sa_json or os.environ.get("MGF_GOOGLE_SHEETS_SA_JSON")
    sheets_auth = GoogleServiceAccountProvider(sa_json_path=Path(sa_path)) if sa_path else oauth
    return GoogleSheetsDriveClient(
        spreadsheet_id=args.spreadsheet_id,
        drive_auth=oauth,
        sheets_auth=sheets_auth,
        drive_root_folder_id=args.drive_root_folder_id or os.environ.get("MGF_DRIVE_ROOT_FOLDER_ID") or None,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="MangaGitFlow Sheets-polling headless worker")
    parser.add_argument("--project-dir", default=".", help="MangaGitFlow project root directory")
    parser.add_argument("--mgf-url", default="http://127.0.0.1:4173", help="MangaGitFlow Studio HTTP URL")
    parser.add_argument("--mock-sheets", default=None, help="Path to MockSheets JSON state file")
    parser.add_argument("--mock-drive-dir", default=None, help="Directory for Mock Drive images")
    parser.add_argument("--spreadsheet-id", default=os.environ.get("MGF_SPREADSHEET_ID"), help="Google Spreadsheet ID")
    parser.add_argument("--oauth-client", default=None, help="OAuth 2.0 Desktop App client JSON path")
    parser.add_argument("--oauth-token", default=None, help="OAuth 2.0 token JSON path")
    parser.add_argument("--sheets-sa-json", default=None, help="Optional Service Account JSON path (Sheets API only)")
    parser.add_argument("--drive-root-folder-id", default=None, help="Optional Drive base folder ID for AppSheet paths")
    parser.add_argument("--once", action="store_true", help="Run a single poll iteration and exit")
    parser.add_argument("--sync-queue", action="store_true", help="Sync 1_Queue/1_Queue_Characters/2_Review from canonical master and exit")
    parser.add_argument("--extract-skills", action="store_true", help="Run decoupled EXTRACT_SKILLS batch from recorded learning sources and exit")
    parser.add_argument("--interval", type=float, default=10.0, help="Polling interval in seconds")
    parser.add_argument("--max-retries", type=int, default=2, help="Max retries for retryable errors")
    parser.add_argument(
        "--gemma4-live",
        action="store_true",
        help="Use guarded OpenRouter Gemma 4 client for RUN_GEMMA4 (requires GEMMA4_ALLOW_LIVE_API=1 & OPENROUTER_API_KEY)",
    )
    parser.add_argument(
        "--gemma4-v12",
        action="store_true",
        help="Use Gemma 4 v1.2 BATON_HANDOFF contract by default for RUN_GEMMA4",
    )
    parser.add_argument(
        "--runpod-live",
        action="store_true",
        help="Use guarded Runpod Serverless client for RUN_ENDPOINT/RUN_REBUILD (requires RUNPOD_ALLOW_LIVE_API=1 & RUNPOD_API_KEY/RUNPOD_ENDPOINT_ID)",
    )
    parser.add_argument("--runpod-workers", type=int, default=3, help="Max concurrent Runpod Serverless calls")
    parser.add_argument("--character-sheets", default=None, help="JSON mapping {character_id: path_to_sheet_png}")
    parser.add_argument(
        "--sam-mode",
        choices=["mock", "local"],
        default="mock",
        help="Character segmentation mode: mock (GPU-free) or local (strict serial SAM/AnimeSeg)",
    )
    parser.add_argument("--sam-python", default=None, help="Python executable for isolated local SAM subprocess")
    parser.add_argument(
        "--sam-device",
        choices=["cpu", "cuda"],
        default="cpu",
        help="Device for local SAM (cpu keeps living-room PC quiet; cuda uses GPU)",
    )
    parser.add_argument(
        "--render-mode",
        choices=["mock", "headless"],
        default="mock",
        help="Page composition PNG mode: mock (offline) or headless (Chrome/Edge CDP shared/renderer.mjs)",
    )
    parser.add_argument("--render-scale", type=float, default=2.0, help="Page composition render scale (default: 2.0)")
    parser.add_argument("--chrome", default=None, help="Explicit Chrome/Edge executable path for --render-mode headless")
    parser.add_argument("--export-psd", action="store_true", help="Also export layered PSDs for modified panels")
    args = parser.parse_args(argv)

    project_dir = Path(args.project_dir).resolve()
    sheets = _build_sheets_client_from_args(args)
    mgf = MgfBridge(args.mgf_url)

    external_api: Optional[ExternalApiClient] = None
    external_poll_interval = 0.05
    external_max_polls = 20
    if args.runpod_live:
        from worker.runpod_client import RunpodQwenEditClient

        external_api = RunpodQwenEditClient(allow_live_api=True, require_env_opt_in=True)
        external_poll_interval = 2.5
        external_max_polls = 180

    character_sheets: Optional[Dict[str, Path]] = None
    if args.character_sheets:
        from worker.runpod_client import load_character_sheets_map

        character_sheets = load_character_sheets_map(Path(args.character_sheets))

    segmenter: BasePanelSegmenter
    if args.sam_mode == "local":
        segmenter = LocalSamSegmenter(
            python_executable=Path(args.sam_python) if args.sam_python else None,
            device=args.sam_device,
        )
    else:
        segmenter = MockSamSegmenter()

    page_renderer: BasePageRenderer
    if args.render_mode == "headless":
        page_renderer = HeadlessChromePageRenderer(chrome_path=args.chrome)
    else:
        page_renderer = MockPageRenderer()

    gemma4_client: Optional[Any] = None
    gemma4_revision_client: Optional[Any] = None
    if args.gemma4_live:
        from worker.gemma4_bridge import LiveGemma4DirectorClient, LiveGemma4V12DirectorClient
        from worker.gemma4_revision import LiveGemma4RevisionClient

        gemma4_client = (
            LiveGemma4V12DirectorClient(allow_live_api=True)
            if args.gemma4_v12
            else LiveGemma4DirectorClient(allow_live_api=True)
        )
        gemma4_revision_client = LiveGemma4RevisionClient(allow_live_api=True)
    elif args.gemma4_v12:
        from worker.gemma4_bridge import MockGemma4V12DirectorClient

        gemma4_client = MockGemma4V12DirectorClient()

    runner = JobRunner(
        project_dir=project_dir,
        sheets=sheets,
        mgf=mgf,
        external_api=external_api,
        gemma4_client=gemma4_client,
        gemma4_revision_client=gemma4_revision_client,
        segmenter=segmenter,
        page_renderer=page_renderer,
        character_sheets=character_sheets,
        max_retries=args.max_retries,
        poll_interval_seconds=args.interval,
        external_poll_interval=external_poll_interval,
        external_max_polls=external_max_polls,
        runpod_max_workers=args.runpod_workers,
        render_scale=args.render_scale,
        export_psd=args.export_psd,
    )
    try:
        if args.sync_queue:
            with runner.worker_lock:
                res = runner.sync_queue()
            print(json.dumps(res, ensure_ascii=False))
            return 0
        if args.extract_skills:
            with runner.worker_lock:
                res = runner.extract_skills(job_id=f"cli_extract_{uuid.uuid4().hex[:8]}")
            print(json.dumps(res, ensure_ascii=False))
            return 0
        if args.once:
            res = runner.run_once()
            print(json.dumps(res, ensure_ascii=False))
            return 0 if res.get("action") != "failed" else 2
        runner.run_forever()
        return 0
    except WorkerAlreadyRunningError as exc:
        print(json.dumps({"action": "lock_conflict", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
