"""Process lock, persistent job state, and external API dispatch outbox.

Stores worker-owned runtime state exclusively under:
  - <project_dir>/.manga/worker.lock
  - <project_dir>/.manga/worker_state.json

Never touches master/script.json or .manga/working-draft.json.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional
import uuid


WORKER_STATE_SCHEMA = 1


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def stable_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def atomic_write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 7:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.01 * (2 ** attempt))


def read_json_file(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return copy.deepcopy(default)


def is_process_alive(pid: int) -> bool:
    """Check whether a process ID is currently alive on Windows or POSIX."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED:
                return True
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class WorkerAlreadyRunningError(RuntimeError):
    """Raised when another active worker instance holds the process lock."""

    def __init__(self, message: str, holder: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.holder = holder or {}


class WorkerLock:
    """Atomic cross-process lock file with stale/dead-PID recovery."""

    def __init__(
        self,
        lock_path: Path,
        *,
        stale_timeout_seconds: float = 120.0,
        worker_id: Optional[str] = None,
        pid_checker=is_process_alive,
    ):
        self.lock_path = Path(lock_path)
        self.stale_timeout_seconds = float(stale_timeout_seconds)
        self.worker_id = worker_id or f"worker_{uuid.uuid4().hex[:12]}"
        self._pid_checker = pid_checker
        self._acquired = False

    def _read_holder(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self.lock_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            return {"corrupt": True}

    def _is_holder_stale(self, holder: Optional[Dict[str, Any]]) -> bool:
        if not holder:
            return True
        if holder.get("corrupt"):
            try:
                age = time.time() - self.lock_path.stat().st_mtime
                return age >= self.stale_timeout_seconds
            except FileNotFoundError:
                return True
        pid = holder.get("pid")
        heartbeat = holder.get("heartbeat_ts")
        now = time.time()
        if isinstance(heartbeat, (int, float)) and (now - heartbeat) >= self.stale_timeout_seconds:
            return True
        if isinstance(pid, int) and not self._pid_checker(pid):
            return True
        return False

    def _payload(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "worker_id": self.worker_id,
            "pid": os.getpid(),
            "started_at": utc_now_iso(),
            "heartbeat_at": utc_now_iso(),
            "heartbeat_ts": now,
        }

    def acquire(self) -> Dict[str, Any]:
        if self._acquired:
            return self._read_holder() or self._payload()

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                holder = self._read_holder()
                if self._is_holder_stale(holder):
                    try:
                        self.lock_path.unlink()
                    except FileNotFoundError:
                        pass
                    continue
                raise WorkerAlreadyRunningError(
                    f"別のワーカーが稼働中です (pid={holder.get('pid')}, worker_id={holder.get('worker_id')}): {self.lock_path}",
                    holder=holder,
                )
            else:
                payload = self._payload()
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
                except Exception:
                    self.lock_path.unlink(missing_ok=True)
                    raise
                self._acquired = True
                return payload

        holder = self._read_holder() or {}
        raise WorkerAlreadyRunningError(
            f"ワーカーロックの取得に失敗しました（競合）: {self.lock_path}",
            holder=holder,
        )

    def heartbeat(self) -> None:
        if not self._acquired:
            return
        holder = self._read_holder()
        if holder and holder.get("worker_id") != self.worker_id:
            raise WorkerAlreadyRunningError(
                f"ワーカーロックの所有権が失われました (current={holder.get('worker_id')})",
                holder=holder,
            )
        payload = {
            **(holder or {}),
            "worker_id": self.worker_id,
            "pid": os.getpid(),
            "heartbeat_at": utc_now_iso(),
            "heartbeat_ts": time.time(),
        }
        atomic_write_json(self.lock_path, payload)

    def release(self) -> None:
        if not self._acquired:
            return
        try:
            holder = self._read_holder()
            if holder is None or holder.get("worker_id") == self.worker_id:
                self.lock_path.unlink(missing_ok=True)
        finally:
            self._acquired = False

    def __enter__(self) -> "WorkerLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class WorkerStateStore:
    """Atomic JSON persistence for job execution history and external API outbox."""

    def __init__(self, state_path: Path):
        self.state_path = Path(state_path)
        self._lock = threading.RLock()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            data = read_json_file(
                self.state_path,
                default={
                    "schema_version": WORKER_STATE_SCHEMA,
                    "jobs": {},
                    "draft_resolutions": {},
                    "last_resolved_draft": None,
                },
            )
            if not isinstance(data, dict):
                return {
                    "schema_version": WORKER_STATE_SCHEMA,
                    "jobs": {},
                    "draft_resolutions": {},
                    "last_resolved_draft": None,
                }
            data.setdefault("schema_version", WORKER_STATE_SCHEMA)
            if not isinstance(data.get("jobs"), dict):
                data["jobs"] = {}
            if not isinstance(data.get("draft_resolutions"), dict):
                data["draft_resolutions"] = {}
            if "last_resolved_draft" not in data:
                data["last_resolved_draft"] = None
            return data

    def save(self, data: Dict[str, Any]) -> None:
        with self._lock:
            atomic_write_json(self.state_path, data)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            data = self.load()
            job = data["jobs"].get(job_id)
            return copy.deepcopy(job) if isinstance(job, dict) else None

    def list_jobs(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.load()["jobs"])

    def upsert_job(self, job_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            data = self.load()
            now = utc_now_iso()
            existing = data["jobs"].get(job_id)
            if not isinstance(existing, dict):
                existing = {
                    "job_id": job_id,
                    "action_trigger": updates.get("action_trigger", ""),
                    "status": "QUEUED",
                    "error_code": None,
                    "error_message": None,
                    "retryable": False,
                    "retry_count": 0,
                    "started_at": now,
                    "updated_at": now,
                    "completed_at": None,
                    "committed_revision_id": None,
                    "external_calls": {},
                }
            merged = {**existing, **updates, "job_id": job_id, "updated_at": now}
            merged.setdefault("external_calls", {})
            data["jobs"][job_id] = merged
            self.save(data)
            return copy.deepcopy(merged)

    def get_external_call(self, job_id: str, call_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self.get_job(job_id)
            if not job:
                return None
            call = (job.get("external_calls") or {}).get(call_key)
            return copy.deepcopy(call) if isinstance(call, dict) else None

    def record_external_call(self, job_id: str, call_key: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            data = self.load()
            now = utc_now_iso()
            job = data["jobs"].get(job_id)
            if not isinstance(job, dict):
                job = {
                    "job_id": job_id,
                    "action_trigger": "",
                    "status": "PROCESSING",
                    "error_code": None,
                    "error_message": None,
                    "retryable": False,
                    "retry_count": 0,
                    "started_at": now,
                    "updated_at": now,
                    "completed_at": None,
                    "committed_revision_id": None,
                    "external_calls": {},
                }
                data["jobs"][job_id] = job
            calls = job.setdefault("external_calls", {})
            existing = calls.get(call_key)
            if not isinstance(existing, dict):
                existing = {
                    "call_key": call_key,
                    "idempotency_key": f"{job_id}:{call_key}",
                    "provider": updates.get("provider", "unknown"),
                    "panel_id": updates.get("panel_id"),
                    "state": "DISPATCHING",
                    "request_id": None,
                    "payload_digest": None,
                    "attempt_count": 0,
                    "result": None,
                    "error": None,
                    "created_at": now,
                    "updated_at": now,
                }
            merged = {**existing, **updates, "call_key": call_key, "updated_at": now}
            calls[call_key] = merged
            job["updated_at"] = now
            self.save(data)
            return copy.deepcopy(merged)

    def record_draft_resolution(
        self,
        draft_version: str,
        *,
        status: str,
        request_id: str,
        revision_id: Optional[str] = None,
        trigger: str = "",
    ) -> Dict[str, Any]:
        """Persist approved/rejected draft version so duplicate approvals never re-commit."""
        ver = str(draft_version or "").strip()
        with self._lock:
            data = self.load()
            now = utc_now_iso()
            rec = {
                "draft_version": ver,
                "status": str(status),
                "request_id": str(request_id),
                "revision_id": revision_id,
                "trigger": str(trigger),
                "resolved_at": now,
            }
            if ver:
                data["draft_resolutions"][ver] = rec
                # Keep bounded history of resolved drafts
                if len(data["draft_resolutions"]) > 200:
                    oldest = list(data["draft_resolutions"].keys())[: len(data["draft_resolutions"]) - 200]
                    for k in oldest:
                        data["draft_resolutions"].pop(k, None)
            data["last_resolved_draft"] = rec
            self.save(data)
            return copy.deepcopy(rec)

    def get_draft_resolution(self, draft_version: Optional[str]) -> Optional[Dict[str, Any]]:
        ver = str(draft_version or "").strip()
        if not ver:
            return None
        with self._lock:
            data = self.load()
            rec = data["draft_resolutions"].get(ver)
            return copy.deepcopy(rec) if isinstance(rec, dict) else None

    def get_last_resolved_draft(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            data = self.load()
            rec = data.get("last_resolved_draft")
            return copy.deepcopy(rec) if isinstance(rec, dict) else None

    def get_last_synced_master(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            data = self.load()
            rec = data.get("last_synced_master")
            return copy.deepcopy(rec) if isinstance(rec, dict) else None

    def set_last_synced_master(self, fingerprint: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            data = self.load()
            rec = copy.deepcopy(fingerprint)
            rec["synced_at"] = utc_now_iso()
            data["last_synced_master"] = rec
            self.save(data)
            return copy.deepcopy(rec)
