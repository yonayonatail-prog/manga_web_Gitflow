"""External generation API abstraction, durable outbox dispatcher, and Mock client.

Guarantees:
1. Before calling any external API (Runpod Serverless / OpenRouter), the dispatch
   intent is atomically persisted to WorkerStateStore with state='DISPATCHING'.
2. Once a remote request_id is returned, state='SUBMITTED' + request_id is persisted
   immediately so crashes during polling resume via poll_request(request_id) without
   resubmitting.
3. If an API call fails ambiguously (timeout/disconnect/crash before receiving
   request_id), state='UNCERTAIN' is persisted and unconditional resubmission is
   strictly forbidden (raises ExternalApiUncertainError).
"""
from __future__ import annotations

import abc
import base64
from dataclasses import dataclass, field
import struct
import time
from typing import Any, Callable, Dict, List, Optional
import uuid
import zlib

from worker.sheets_client import ERR_EXTERNAL_API_FAILED, ERR_EXTERNAL_API_UNCERTAIN
from worker.state_store import WorkerStateStore, stable_digest


def make_minimal_rgba_png(width: int = 8, height: int = 8, rgba: tuple[int, int, int, int] = (40, 40, 40, 255)) -> bytes:
    """Create a valid 8-bit RGBA PNG using only Python stdlib (passes server/png.mjs inspectPNG)."""
    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixel = bytes(rgba)
    row = b"\x00" + (pixel * width)
    raw = row * height
    idat = zlib.compress(raw)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


@dataclass
class ExternalDispatchResponse:
    request_id: str
    status: str  # "SUBMITTED" | "COMPLETED" | "FAILED"
    output: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


class ExternalApiError(RuntimeError):
    """Base error for external API calls."""

    def __init__(self, message: str, *, error_code: str, retryable: bool):
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


class ExternalApiUncertainError(ExternalApiError):
    """Raised when dispatch outcome is unknown; unconditional resend is forbidden."""

    def __init__(self, message: str):
        super().__init__(message, error_code=ERR_EXTERNAL_API_UNCERTAIN, retryable=False)


class ExternalApiDefiniteError(ExternalApiError):
    """Raised when remote API explicitly rejected or failed a job."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message, error_code=ERR_EXTERNAL_API_FAILED, retryable=retryable)


class ExternalApiClient(abc.ABC):
    """Abstract interface for remote inference APIs (Runpod Serverless, etc.)."""

    @abc.abstractmethod
    def submit_panel_job(
        self,
        panel_id: str,
        payload: Dict[str, Any],
        *,
        idempotency_key: str,
    ) -> ExternalDispatchResponse:
        pass

    @abc.abstractmethod
    def poll_request(self, request_id: str) -> ExternalDispatchResponse:
        pass


class ExternalCallDispatcher:
    """Durable outbox dispatcher backed by WorkerStateStore."""

    def __init__(
        self,
        client: ExternalApiClient,
        state_store: WorkerStateStore,
        *,
        poll_interval_seconds: float = 0.05,
        max_polls: int = 20,
    ):
        self.client = client
        self.state_store = state_store
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.max_polls = int(max_polls)

    def execute_call(
        self,
        *,
        job_id: str,
        call_key: str,
        provider: str,
        panel_id: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        existing = self.state_store.get_external_call(job_id, call_key)
        if existing is not None:
            state = existing.get("state")
            request_id = existing.get("request_id")
            if state == "SUCCEEDED" and isinstance(existing.get("result"), dict):
                return existing["result"]
            if state in ("DISPATCHING", "UNCERTAIN"):
                if request_id:
                    return self._poll_existing(job_id, call_key, request_id)
                raise ExternalApiUncertainError(
                    f"外部API呼び出し ({call_key}) の送信結果が不明 (state={state}, request_id=None) のため、"
                    "二重課金・二重生成防止により無条件再送を停止しました。"
                )
            if state == "SUBMITTED":
                if not request_id:
                    raise ExternalApiUncertainError(
                        f"外部API呼び出し ({call_key}) が SUBMITTED ですが request_id が欠落しているため安全停止しました。"
                    )
                return self._poll_existing(job_id, call_key, request_id)
            if state == "FAILED":
                if request_id or not existing.get("retryable", False):
                    raise ExternalApiDefiniteError(
                        f"外部API呼び出し ({call_key}) は既に失敗済みです (request_id={request_id}): {existing.get('error')}",
                        retryable=False,
                    )

        idempotency_key = f"{job_id}:{call_key}"
        payload_digest = stable_digest(payload)
        attempt = int((existing or {}).get("attempt_count") or 0) + 1

        # Durable pre-dispatch intent record (written atomically BEFORE calling external API)
        self.state_store.record_external_call(
            job_id,
            call_key,
            {
                "idempotency_key": idempotency_key,
                "provider": provider,
                "panel_id": panel_id,
                "state": "DISPATCHING",
                "request_id": None,
                "payload_digest": payload_digest,
                "attempt_count": attempt,
                "error": None,
                "retryable": False,
            },
        )

        try:
            resp = self.client.submit_panel_job(panel_id, payload, idempotency_key=idempotency_key)
        except ExternalApiDefiniteError as exc:
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "FAILED",
                    "error": str(exc),
                    "retryable": exc.retryable,
                },
            )
            raise
        except (ExternalApiUncertainError, TimeoutError, ConnectionError, OSError) as exc:
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "UNCERTAIN",
                    "error": str(exc),
                    "retryable": False,
                },
            )
            raise ExternalApiUncertainError(
                f"外部API送信結果が不明になりました ({call_key}): {exc}"
            ) from exc
        except Exception as exc:
            # Any unexpected error during transport is treated as uncertain so we never double-send.
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "UNCERTAIN",
                    "error": str(exc),
                    "retryable": False,
                },
            )
            raise ExternalApiUncertainError(
                f"外部API送信中に予期しないエラーが発生し結果不明です ({call_key}): {exc}"
            ) from exc

        if not resp.request_id:
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "UNCERTAIN",
                    "error": "外部APIが request_id を返却しませんでした",
                    "retryable": False,
                },
            )
            raise ExternalApiUncertainError(f"外部API ({call_key}) の応答に request_id がありません")

        # Immediately persist request_id
        self.state_store.record_external_call(
            job_id,
            call_key,
            {
                "state": "SUBMITTED",
                "request_id": resp.request_id,
                "error": None,
            },
        )

        if resp.status == "COMPLETED":
            result = {
                "request_id": resp.request_id,
                "output": resp.output or {},
            }
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "SUCCEEDED",
                    "result": result,
                    "error": None,
                },
            )
            return result

        if resp.status == "FAILED":
            err_msg = resp.error or "External API reported FAILED"
            self.state_store.record_external_call(
                job_id,
                call_key,
                {
                    "state": "FAILED",
                    "error": err_msg,
                    "retryable": False,
                },
            )
            raise ExternalApiDefiniteError(err_msg, retryable=False)

        return self._poll_existing(job_id, call_key, resp.request_id)

    def _poll_existing(self, job_id: str, call_key: str, request_id: str) -> Dict[str, Any]:
        for attempt in range(self.max_polls):
            try:
                polled = self.client.poll_request(request_id)
            except ExternalApiDefiniteError as exc:
                self.state_store.record_external_call(
                    job_id,
                    call_key,
                    {"state": "FAILED", "error": str(exc), "retryable": False},
                )
                raise
            except (ExternalApiUncertainError, TimeoutError, ConnectionError, OSError) as exc:
                self.state_store.record_external_call(
                    job_id,
                    call_key,
                    {"state": "UNCERTAIN", "request_id": request_id, "error": str(exc), "retryable": False},
                )
                raise ExternalApiUncertainError(
                    f"外部API結果照会がタイムアウト/切断しました (request_id={request_id}): {exc}"
                ) from exc

            if polled.status == "COMPLETED":
                result = {
                    "request_id": request_id,
                    "output": polled.output or {},
                }
                self.state_store.record_external_call(
                    job_id,
                    call_key,
                    {"state": "SUCCEEDED", "request_id": request_id, "result": result, "error": None},
                )
                return result

            if polled.status == "FAILED":
                err_msg = polled.error or f"Remote request {request_id} failed"
                self.state_store.record_external_call(
                    job_id,
                    call_key,
                    {"state": "FAILED", "request_id": request_id, "error": err_msg, "retryable": False},
                )
                raise ExternalApiDefiniteError(err_msg, retryable=False)

            if attempt + 1 < self.max_polls:
                time.sleep(self.poll_interval_seconds)

        self.state_store.record_external_call(
            job_id,
            call_key,
            {
                "state": "UNCERTAIN",
                "request_id": request_id,
                "error": f"poll上限超過 (request_id={request_id})",
                "retryable": False,
            },
        )
        raise ExternalApiUncertainError(
            f"外部APIジョブ (request_id={request_id}) の完了待機が上限を超過しました（再送禁止）"
        )


class MockExternalApiClient(ExternalApiClient):
    """Deterministic offline external API mock for testing submit/poll/failure/uncertain paths."""

    def __init__(
        self,
        *,
        submit_behavior: Optional[Callable[[str, Dict[str, Any], str], ExternalDispatchResponse]] = None,
        poll_behavior: Optional[Callable[[str, int], ExternalDispatchResponse]] = None,
        polls_until_complete: int = 0,
    ):
        self._submit_behavior = submit_behavior
        self._poll_behavior = poll_behavior
        self.polls_until_complete = int(polls_until_complete)
        self.submit_calls: List[Dict[str, Any]] = []
        self.poll_calls: List[str] = []
        self._requests: Dict[str, Dict[str, Any]] = {}

    def _default_output(self, panel_id: str, request_id: str) -> Dict[str, Any]:
        png_bytes = make_minimal_rgba_png(16, 16, (30, 30, 35, 255))
        return {
            "panel_id": panel_id,
            "request_id": request_id,
            "image_b64": base64.b64encode(png_bytes).decode("ascii"),
            "adapter": "mock_external",
        }

    def submit_panel_job(
        self,
        panel_id: str,
        payload: Dict[str, Any],
        *,
        idempotency_key: str,
    ) -> ExternalDispatchResponse:
        self.submit_calls.append(
            {"panel_id": panel_id, "payload": payload, "idempotency_key": idempotency_key}
        )
        if self._submit_behavior is not None:
            return self._submit_behavior(panel_id, payload, idempotency_key)

        req_id = f"req_{panel_id}_{uuid.uuid4().hex[:8]}"
        self._requests[req_id] = {
            "panel_id": panel_id,
            "polls": 0,
            "output": self._default_output(panel_id, req_id),
        }
        if self.polls_until_complete <= 0:
            return ExternalDispatchResponse(
                request_id=req_id,
                status="COMPLETED",
                output=self._requests[req_id]["output"],
            )
        return ExternalDispatchResponse(request_id=req_id, status="SUBMITTED")

    def poll_request(self, request_id: str) -> ExternalDispatchResponse:
        self.poll_calls.append(request_id)
        rec = self._requests.setdefault(
            request_id,
            {
                "panel_id": "unknown",
                "polls": 0,
                "output": self._default_output("unknown", request_id),
            },
        )
        rec["polls"] += 1
        if self._poll_behavior is not None:
            return self._poll_behavior(request_id, rec["polls"])
        if rec["polls"] >= max(1, self.polls_until_complete):
            return ExternalDispatchResponse(
                request_id=request_id,
                status="COMPLETED",
                output=rec["output"],
            )
        return ExternalDispatchResponse(request_id=request_id, status="SUBMITTED")
