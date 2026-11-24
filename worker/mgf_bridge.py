"""HTTP API bridge to MangaGitFlow Studio (server/index.mjs).

Enforces the boundary rule: Python worker NEVER modifies master/script.json or
.manga/working-draft.json directly. All reads/writes go strictly through the
existing HTTP endpoints of server/index.mjs.
"""
from __future__ import annotations

import copy
import json
import time
from typing import Any, Callable, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request

from worker.sheets_client import ERR_DRAFT_CONFLICT, ERR_MGF_API_ERROR, ERR_MGF_BUSY
from worker.state_store import stable_digest


class MgfBridgeError(RuntimeError):
    """Base error for MangaGitFlow HTTP API failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: str = ERR_MGF_API_ERROR,
        retryable: bool = False,
        response_body: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.retryable = retryable
        self.response_body = response_body or {}


class DraftConflictError(MgfBridgeError):
    """Raised when an existing Working Draft or HEAD advancement conflicts.

    Never auto-retried; existing Working Draft MUST remain untouched.
    """

    def __init__(self, message: str, *, status_code: Optional[int] = 409, response_body: Optional[Dict[str, Any]] = None):
        super().__init__(
            message,
            status_code=status_code,
            error_code=ERR_DRAFT_CONFLICT,
            retryable=False,
            response_body=response_body,
        )


class MgfBusyError(MgfBridgeError):
    """Raised when MangaGitFlow server is currently executing a build."""

    def __init__(self, message: str, *, status_code: Optional[int] = 409, response_body: Optional[Dict[str, Any]] = None):
        super().__init__(
            message,
            status_code=status_code,
            error_code=ERR_MGF_BUSY,
            retryable=True,
            response_body=response_body,
        )


class MgfApiError(MgfBridgeError):
    """Raised on HTTP / network errors from MangaGitFlow Studio."""


class MgfBridge:
    """Client for MangaGitFlow Studio HTTP API (server/index.mjs)."""

    def __init__(self, base_url: str = "http://127.0.0.1:4173", *, timeout_seconds: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = float(timeout_seconds)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        raw_body: Optional[bytes] = None,
        content_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        url = self.base_url + path
        headers: Dict[str, str] = {}
        data: Optional[bytes] = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        elif raw_body is not None:
            data = raw_body
            headers["Content-Type"] = content_type or "application/octet-stream"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                body_bytes = resp.read()
                return json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
        except urllib.error.HTTPError as exc:
            try:
                raw_text = exc.read().decode("utf-8", errors="replace")
            finally:
                exc.close()
            parsed: Dict[str, Any] = {}
            try:
                maybe = json.loads(raw_text)
                if isinstance(maybe, dict):
                    parsed = maybe
            except json.JSONDecodeError:
                pass
            msg = str(parsed.get("error") or raw_text or f"HTTP {exc.code}")
            if exc.code == 409:
                err_code = str(parsed.get("code") or "")
                if err_code in (
                    "DRAFT_CONFLICT",
                    "APPROVAL_REQUIRED",
                    "DRAFT_ALREADY_APPROVED",
                    "DRAFT_ALREADY_REJECTED",
                    "SYNC_PENDING",
                ):
                    raise DraftConflictError(msg, status_code=409, response_body=parsed) from exc
                if "ビルド中" in msg or "接続設定を保存中" in msg:
                    raise MgfBusyError(msg, status_code=409, response_body=parsed) from exc
                raise MgfApiError(msg, status_code=409, error_code=ERR_MGF_API_ERROR, retryable=False, response_body=parsed) from exc
            retryable = exc.code >= 500 or exc.code == 429
            raise MgfApiError(
                f"MangaGitFlow API エラー ({exc.code}): {msg}",
                status_code=exc.code,
                error_code=ERR_MGF_API_ERROR,
                retryable=retryable,
                response_body=parsed,
            ) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise MgfApiError(
                f"MangaGitFlow API 通信エラー ({url}): {exc}",
                status_code=None,
                error_code=ERR_MGF_API_ERROR,
                retryable=True,
            ) from exc

    def get_state(self) -> Dict[str, Any]:
        return self._request("GET", "/api/state")

    def get_draft(self) -> Optional[Dict[str, Any]]:
        res = self._request("GET", "/api/draft")
        draft = res.get("working_draft")
        return draft if isinstance(draft, dict) else None

    def save_draft(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/draft", json_body=payload)

    def commit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/commit", json_body=payload)

    def upload_reference_asset(
        self,
        panel_id: str,
        image_bytes: bytes,
        *,
        ref_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        query = {"panel": panel_id}
        if ref_id:
            query["ref_id"] = ref_id
        qs = urllib.parse.urlencode(query)
        return self._request(
            "POST",
            f"/api/reference-asset?{qs}",
            raw_body=image_bytes,
            content_type="application/octet-stream",
        )

    def upload_asset(
        self,
        image_bytes: bytes,
        *,
        name: Optional[str] = None,
        role: str = "character",
    ) -> Dict[str, Any]:
        query: Dict[str, str] = {"role": role}
        if name:
            query["name"] = name
        qs = urllib.parse.urlencode(query)
        return self._request(
            "POST",
            f"/api/asset?{qs}",
            raw_body=image_bytes,
            content_type="image/png",
        )

    def start_build(
        self,
        *,
        operation: str = "rebuild",
        panel: Optional[str] = None,
        from_stage: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"operation": operation}
        if panel:
            body["panel"] = panel
        if from_stage:
            body["from"] = from_stage
        if force:
            body["force"] = True
        return self._request("POST", "/api/build", json_body=body)

    def wait_for_build(self, *, timeout_seconds: float = 120.0, poll_interval: float = 0.2) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        while True:
            st = self.get_state()
            job = st.get("job") or {}
            if not job.get("running"):
                outcome = job.get("outcome")
                if outcome in ("failed", "rejected", "blocked"):
                    raise MgfApiError(
                        f"MangaGitFlow ビルドが失敗しました ({outcome}): {job.get('error') or 'unknown error'}",
                        error_code=ERR_MGF_API_ERROR,
                        retryable=False,
                        response_body=job,
                    )
                return job
            if time.monotonic() >= deadline:
                raise MgfApiError(
                    f"MangaGitFlow ビルドがタイムアウトしました ({timeout_seconds}s)",
                    error_code=ERR_MGF_API_ERROR,
                    retryable=True,
                )
            time.sleep(poll_interval)

    def get_build_logs(self, target: str = "build") -> Dict[str, Any]:
        qs = urllib.parse.urlencode({"target": target})
        return self._request("GET", f"/api/logs?{qs}")

    def stage_working_draft(
        self,
        mutator: Callable[[Dict[str, Any]], Dict[str, Any]],
        *,
        panel_reasons: Optional[Dict[str, Dict[str, str]]] = None,
        overall_reason: str = "",
    ) -> Dict[str, Any]:
        """Stage proposed edits into Working Draft WITHOUT advancing HEAD or touching master/script.json."""
        state = self.get_state()
        if (state.get("job") or {}).get("running"):
            raise MgfBusyError("MangaGitFlow で別ビルドが実行中です")

        existing_draft = self.get_draft()
        if existing_draft is not None:
            raise DraftConflictError(
                f"未確定の Working Draft (version={existing_draft.get('version')}) が存在するため安全停止しました。"
                "既存Draftは上書きしていません。"
            )

        current_master = state.get("master")
        source_base = state.get("source_base") or {}
        base_revision = source_base.get("base_revision")
        base_source_hash = source_base.get("base_source_hash")
        if not current_master or not base_revision or not base_source_hash:
            raise MgfApiError(
                "MangaGitFlow の現在状態 (master / source_base) を取得できませんでした",
                error_code=ERR_MGF_API_ERROR,
                retryable=False,
            )

        next_master = mutator(copy.deepcopy(current_master))
        if stable_digest(next_master) == stable_digest(current_master):
            return {
                "changed": False,
                "head": state.get("head"),
                "draft_version": None,
                "base_revision": base_revision,
                "base_source_hash": base_source_hash,
                "master": current_master,
            }

        draft_payload = {
            "base_revision": base_revision,
            "base_source_hash": base_source_hash,
            "expected_version": None,
            "master": next_master,
            "panel_reasons": panel_reasons or {},
            "overall_reason": overall_reason,
        }
        saved = self.save_draft(draft_payload)
        draft_version = saved.get("version")
        if not draft_version:
            raise MgfApiError("POST /api/draft が version を返しませんでした", retryable=False)

        return {
            "changed": True,
            "head": state.get("head"),
            "draft_version": draft_version,
            "saved_at": saved.get("saved_at"),
            "base_revision": base_revision,
            "base_source_hash": base_source_hash,
            "master": next_master,
        }

    def approve_working_draft(
        self,
        *,
        expected_version: Optional[str] = None,
        message: str = "Working Draft を承認して正本へ反映",
        edits: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Commit an existing human-approved Working Draft to canonical master."""
        state = self.get_state()
        if (state.get("job") or {}).get("running"):
            raise MgfBusyError("MangaGitFlow で別ビルドが実行中です")

        saved_draft = self.get_draft()
        if saved_draft is None:
            raise MgfApiError(
                "承認待ちの Working Draft が見つかりません（既にStudioで確定または破棄された可能性があります）",
                error_code=ERR_MGF_API_ERROR,
                retryable=False,
            )

        draft_version = saved_draft.get("version")
        if expected_version is not None and draft_version != expected_version:
            raise DraftConflictError(
                f"承認対象の Working Draft バージョンが一致しません (expected={expected_version}, actual={draft_version})"
            )

        source_base = state.get("source_base") or {}
        if (
            saved_draft.get("base_revision") != source_base.get("base_revision")
            or saved_draft.get("base_source_hash") != source_base.get("base_source_hash")
        ):
            raise DraftConflictError("正本が先に更新されたため Working Draft を確定できません")

        commit_payload = {
            "master": saved_draft["master"],
            "message": message,
            "working_draft": {
                "base_revision": saved_draft["base_revision"],
                "base_source_hash": saved_draft["base_source_hash"],
                "version": draft_version,
            },
            "edits": edits or [],
        }
        committed = self.commit(commit_payload)
        return {
            "changed": True,
            "head": committed.get("head"),
            "draft_cleared": committed.get("draft_cleared"),
            "plan": committed.get("plan"),
            "draft_version": draft_version,
            "master": committed.get("master"),
        }

    def reject_working_draft(
        self,
        *,
        expected_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Archive an active or stale Working Draft without updating canonical master."""
        saved_draft = self.get_draft()
        if saved_draft is None:
            return {"archived": False, "archive": None, "draft_version": None}

        draft_version = saved_draft.get("version")
        if expected_version is not None and draft_version != expected_version:
            raise DraftConflictError(
                f"退避対象の Working Draft バージョンが一致しません (expected={expected_version}, actual={draft_version})"
            )

        res = self._request(
            "POST",
            "/api/draft/archive",
            json_body={"version": draft_version, "allow_active": True},
        )
        return {
            "archived": True,
            "archive": res.get("archive"),
            "draft_version": draft_version,
        }

    def approve_pending(
        self,
        *,
        expected_version: Optional[str] = None,
        approval_id: Optional[str] = None,
        actor: str = "appsheet",
        action_request_id: Optional[str] = None,
        allow_edited_draft: bool = False,
        message: Optional[str] = None,
        edits: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Approve a pending Working Draft via the unified Studio approval gate (/api/approval/approve)."""
        payload: Dict[str, Any] = {
            "actor": actor,
            "allow_edited_draft": bool(allow_edited_draft),
        }
        if approval_id:
            payload["approval_id"] = approval_id
        if expected_version:
            payload["expected_version"] = expected_version
        if action_request_id:
            payload["action_request_id"] = action_request_id
        if message:
            payload["message"] = message
        if edits:
            payload["edits"] = edits
        return self._request("POST", "/api/approval/approve", json_body=payload)

    def reject_pending(
        self,
        *,
        expected_version: Optional[str] = None,
        approval_id: Optional[str] = None,
        actor: str = "appsheet",
        action_request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Reject/archive a pending Working Draft via the unified Studio approval gate (/api/approval/reject)."""
        payload: Dict[str, Any] = {"actor": actor}
        if approval_id:
            payload["approval_id"] = approval_id
        if expected_version:
            payload["expected_version"] = expected_version
        if action_request_id:
            payload["action_request_id"] = action_request_id
        return self._request("POST", "/api/approval/reject", json_body=payload)

    def list_approval_sync(self, *, pending_only: bool = True) -> List[Dict[str, Any]]:
        """List committed approval-sync outbox records from Studio (/api/approval/sync)."""
        qs = "?status=pending" if pending_only else ""
        res = self._request("GET", f"/api/approval/sync{qs}")
        items = res.get("items")
        return list(items) if isinstance(items, list) else []

    def update_approval_sync(
        self,
        approval_id: str,
        *,
        sync_status: str,
        completed_steps: Optional[List[str]] = None,
        sync_attempts: Optional[int] = None,
        last_error: Optional[str] = None,
        gemma4_state_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Persist Phase 2 sync progress/failure/completion back to Studio's serialized outbox store."""
        payload: Dict[str, Any] = {
            "approval_id": approval_id,
            "sync_status": sync_status,
            "last_error": last_error,
        }
        if completed_steps is not None:
            payload["completed_steps"] = list(completed_steps)
        if sync_attempts is not None:
            payload["sync_attempts"] = int(sync_attempts)
        if gemma4_state_result is not None:
            payload["gemma4_state_result"] = gemma4_state_result
        return self._request("POST", "/api/approval/sync", json_body=payload)

    def commit_via_working_draft(
        self,
        mutator: Callable[[Dict[str, Any]], Dict[str, Any]],
        *,
        message: str,
        edits: Optional[List[Dict[str, Any]]] = None,
        panel_reasons: Optional[Dict[str, Dict[str, str]]] = None,
        overall_reason: str = "",
    ) -> Dict[str, Any]:
        """Safely integrate edits into canonical master via Working Draft + Commit API.

        Contract:
        - Never modifies master/script.json or .manga/working-draft.json directly.
        - If an existing Working Draft is already present, immediately raises
          DraftConflictError without touching or overwriting the existing draft.
        - If POST /api/draft or POST /api/commit returns 409 DRAFT_CONFLICT,
          raises DraftConflictError immediately (no auto-retry).
        """
        staged = self.stage_working_draft(
            mutator,
            panel_reasons=panel_reasons,
            overall_reason=overall_reason or message,
        )
        if not staged.get("changed"):
            return {
                "changed": False,
                "head": staged.get("head"),
                "draft_cleared": True,
                "plan": self.get_state().get("plan"),
            }

        draft_version = staged["draft_version"]
        commit_payload = {
            "master": staged["master"],
            "message": message,
            "working_draft": {
                "base_revision": staged["base_revision"],
                "base_source_hash": staged["base_source_hash"],
                "version": draft_version,
            },
            "edits": edits or [],
        }
        committed = self.commit(commit_payload)
        return {
            "changed": True,
            "head": committed.get("head"),
            "draft_cleared": committed.get("draft_cleared"),
            "plan": committed.get("plan"),
            "draft_version": draft_version,
        }
