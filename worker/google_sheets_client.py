"""Real Google Sheets API v4 + Google Drive API v3 client implementing SheetsClient.

- Sheets API v4 handles 4-tab reads/writes using header-based column mapping and
  minimal-range updates so AppSheet formatting/validations are preserved.
- Drive API v3 resolves AppSheet Image relative paths (e.g. '1_Queue_Images/...')
  relative to the spreadsheet's parent folder and uploads review images under
  '2_Review_Images/' using the dedicated Google account's OAuth 2.0 token.
- Personal My Drive writes strictly reject Service Account providers.
"""
from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.parse
import uuid

import requests

from worker.google_auth import GoogleAuthProvider
from worker.sheets_client import (
    AuthExpiredError,
    CONTROL_HEADERS,
    CONTROL_ID_MAIN,
    PrevisNotFoundError,
    QUEUE_CHAR_HEADERS,
    QUEUE_HEADERS,
    REVIEW_HEADERS,
    SKILL_CANDIDATE,
    SKILL_HEADERS,
    SheetsApiError,
    SheetsClient,
    TAB_CONTROL,
    TAB_QUEUE,
    TAB_QUEUE_CHARACTERS,
    TAB_REVIEW,
    TAB_SKILL_GEMMA4,
    _safe_rel_image_path,
    default_control_row,
    make_queue_character_entry_id,
    normalize_queue_row,
    normalize_skill_row,
    normalize_skill_scope,
    normalize_skill_tone,
    resolve_queue_preview_image,
)
from worker.state_store import utc_now_iso


SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"


def _col_letter(zero_based_idx: int) -> str:
    n = zero_based_idx + 1
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _escape_drive_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().upper() in ("TRUE", "1", "YES")


def _parse_int(val: Any, default: int = 0) -> int:
    try:
        return int(str(val).strip())
    except Exception:
        return default


def _stringify_cell(val: Any) -> Any:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    return val


class GoogleSheetsDriveClient(SheetsClient):
    """Production Google Sheets v4 + Drive v3 implementation of SheetsClient."""

    def __init__(
        self,
        *,
        spreadsheet_id: str,
        drive_auth: GoogleAuthProvider,
        sheets_auth: Optional[GoogleAuthProvider] = None,
        drive_root_folder_id: Optional[str] = None,
        http_session: Optional[Any] = None,
        timeout_seconds: float = 30.0,
    ):
        if not spreadsheet_id or not isinstance(spreadsheet_id, str):
            raise ValueError("spreadsheet_id が必要です")
        if not getattr(drive_auth, "supports_personal_drive_write", False):
            raise ValueError(
                "Drive 読み書きには個人 My Drive 対応の OAuth 2.0 認証プロバイダーが必要です"
                "（サービスアカウント単独での Drive 書き込みは禁止されています）"
            )
        self.spreadsheet_id = spreadsheet_id.strip()
        self.drive_auth = drive_auth
        self.sheets_auth = sheets_auth or drive_auth
        self._drive_root_folder_id = drive_root_folder_id
        self._http = http_session or requests.Session()
        self.timeout_seconds = float(timeout_seconds)

    def _request(
        self,
        auth: GoogleAuthProvider,
        method: str,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        data: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        expect_json: bool = True,
    ) -> Any:
        for attempt in range(2):
            token = auth.get_access_token(force_refresh=(attempt == 1))
            req_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
            try:
                resp = self._http.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    data=data,
                    headers=req_headers,
                    timeout=self.timeout_seconds,
                )
            except Exception as exc:
                raise SheetsApiError(f"Google API 通信エラー ({method} {url}): {exc}", retryable=True) from exc

            if resp.status_code == 401 and attempt == 0:
                continue
            if resp.status_code == 401:
                raise AuthExpiredError("Google API 認証エラー (401)。OAuthトークンを再認可してください。")
            if resp.status_code >= 400:
                err_msg = ""
                try:
                    body = resp.json()
                    err_obj = body.get("error") if isinstance(body, dict) else None
                    if isinstance(err_obj, dict):
                        err_msg = str(err_obj.get("message") or err_obj)
                    else:
                        err_msg = str(body)
                except Exception:
                    err_msg = str(getattr(resp, "text", ""))[:300]
                retryable = resp.status_code in (429, 500, 502, 503, 504)
                raise SheetsApiError(
                    f"Google API エラー (HTTP {resp.status_code}): {err_msg}",
                    retryable=retryable,
                )
            if not expect_json:
                return resp.content
            return resp.json() if resp.content else {}

        raise AuthExpiredError("Google API 認証リトライ上限に達しました")

    # ---- Sheets helpers ----

    def _read_table(
        self,
        tab_name: str,
        default_headers: List[str],
        *,
        allow_missing_tab: bool = False,
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        rng = urllib.parse.quote(f"'{tab_name}'!A1:Z1000", safe="!' :")
        url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}/values/{rng}"
        try:
            payload = self._request(self.sheets_auth, "GET", url, params={"valueRenderOption": "UNFORMATTED_VALUE"})
        except SheetsApiError as exc:
            if allow_missing_tab and ("Unable to parse range" in str(exc) or "HTTP 404" in str(exc)):
                return list(default_headers), []
            raise
        values = payload.get("values") or []
        if not values:
            return list(default_headers), []
        headers = [str(h).strip() for h in values[0]]
        rows: List[Dict[str, Any]] = []
        for idx, raw_row in enumerate(values[1:], start=2):
            if not any(str(cell).strip() for cell in raw_row):
                continue
            rec: Dict[str, Any] = {"_row_number": idx}
            for col_i, header in enumerate(headers):
                if not header:
                    continue
                rec[header] = raw_row[col_i] if col_i < len(raw_row) else ""
            rows.append(rec)
        return headers, rows

    def _ensure_sheet_tab(self, tab_name: str, default_headers: List[str]) -> List[str]:
        headers, _ = self._read_table(tab_name, default_headers, allow_missing_tab=True)
        # Verify sheet existence via metadata; create if missing
        meta = self._request(
            self.sheets_auth,
            "GET",
            f"{SHEETS_API_BASE}/{self.spreadsheet_id}",
            params={"fields": "sheets.properties.title"},
        )
        titles = {str((s.get("properties") or {}).get("title") or "") for s in (meta.get("sheets") or [])}
        if tab_name not in titles:
            self._request(
                self.sheets_auth,
                "POST",
                f"{SHEETS_API_BASE}/{self.spreadsheet_id}:batchUpdate",
                json_body={"requests": [{"addSheet": {"properties": {"title": tab_name}}}]},
            )
            self._write_row_by_headers(tab_name, 1, default_headers, {h: h for h in default_headers})
            return list(default_headers)
        return headers

    def _write_row_by_headers(self, tab_name: str, row_number: int, headers: List[str], row_data: Dict[str, Any]) -> None:
        end_col = _col_letter(len(headers) - 1)
        a1 = f"'{tab_name}'!A{row_number}:{end_col}{row_number}"
        rng = urllib.parse.quote(a1, safe="!' :")
        url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}/values/{rng}"
        values = [[_stringify_cell(row_data.get(h, "")) for h in headers]]
        self._request(
            self.sheets_auth,
            "PUT",
            url,
            params={"valueInputOption": "RAW"},
            json_body={"range": a1, "majorDimension": "ROWS", "values": values},
        )

    def _append_row_by_headers(self, tab_name: str, headers: List[str], row_data: Dict[str, Any]) -> None:
        end_col = _col_letter(len(headers) - 1)
        a1 = f"'{tab_name}'!A1:{end_col}1"
        rng = urllib.parse.quote(a1, safe="!' :")
        url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}/values/{rng}:append"
        values = [[_stringify_cell(row_data.get(h, "")) for h in headers]]
        self._request(
            self.sheets_auth,
            "POST",
            url,
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
            json_body={"values": values},
        )

    def _replace_table_rows(
        self,
        tab_name: str,
        default_headers: List[str],
        rows: Sequence[Dict[str, Any]],
    ) -> None:
        """Replace data rows (row 2+) in a tab while keeping row-1 headers intact and clearing stale trailing rows."""
        headers = self._ensure_sheet_tab(tab_name, default_headers)
        _, existing_rows = self._read_table(tab_name, headers)
        end_col = _col_letter(len(headers) - 1)
        max_existing_row = max((int(r.get("_row_number") or 1) for r in existing_rows), default=1)
        new_values = [[_stringify_cell(row_data.get(h, "")) for h in headers] for row_data in rows]
        if new_values:
            end_row = 1 + len(new_values)
            a1 = f"'{tab_name}'!A2:{end_col}{end_row}"
            rng = urllib.parse.quote(a1, safe="!' :")
            url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}/values/{rng}"
            self._request(
                self.sheets_auth,
                "PUT",
                url,
                params={"valueInputOption": "RAW"},
                json_body={"range": a1, "majorDimension": "ROWS", "values": new_values},
            )
        clear_from = 2 + len(new_values)
        if max_existing_row >= clear_from:
            clear_a1 = f"'{tab_name}'!A{clear_from}:{end_col}{max_existing_row}"
            clear_rng = urllib.parse.quote(clear_a1, safe="!' :")
            clear_url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}/values/{clear_rng}:clear"
            self._request(self.sheets_auth, "POST", clear_url, json_body={})

    # ---- SheetsClient interface ----

    def get_control(self) -> Dict[str, Any]:
        _, rows = self._read_table(TAB_CONTROL, CONTROL_HEADERS)
        target = next((r for r in rows if str(r.get("control_id") or "").strip() == CONTROL_ID_MAIN), None)
        if target is None and rows:
            target = rows[0]
        ctrl = default_control_row()
        if target:
            for key in CONTROL_HEADERS:
                if key in target:
                    ctrl[key] = target[key]
            ctrl["retry_count"] = _parse_int(ctrl.get("retry_count"), 0)
            req_id = str(ctrl.get("request_id") or target.get("job_id") or "").strip()
            ctrl["request_id"] = req_id
            ctrl["job_id"] = req_id
        return ctrl

    def update_control(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        headers, rows = self._read_table(TAB_CONTROL, CONTROL_HEADERS)
        target = next((r for r in rows if str(r.get("control_id") or "").strip() == CONTROL_ID_MAIN), None)
        if target is None and rows:
            target = rows[0]

        merged = default_control_row()
        if target:
            for k, v in target.items():
                if k != "_row_number":
                    merged[k] = v

        patched = dict(updates)
        if "request_id" in patched and "job_id" not in patched:
            patched["job_id"] = patched["request_id"]
        elif "job_id" in patched and "request_id" not in patched:
            patched["request_id"] = patched["job_id"]
        merged.update(patched)
        merged["control_id"] = str(merged.get("control_id") or CONTROL_ID_MAIN)
        merged["retry_count"] = _parse_int(merged.get("retry_count"), 0)
        merged["last_updated_at"] = utc_now_iso()

        if target:
            self._write_row_by_headers(TAB_CONTROL, int(target["_row_number"]), headers, merged)
        else:
            self._append_row_by_headers(TAB_CONTROL, headers, merged)
        return merged

    def list_queue_characters(self, panel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        _, rows = self._read_table(TAB_QUEUE_CHARACTERS, QUEUE_CHAR_HEADERS, allow_missing_tab=True)
        out = [{k: v for k, v in r.items() if k != "_row_number"} for r in rows]
        if panel_id is None:
            return out
        pid_clean = str(panel_id).strip()
        return [r for r in out if str(r.get("panel_id") or "").strip() == pid_clean]

    def upsert_queue_character(self, panel_id: str, character_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        headers = self._ensure_sheet_tab(TAB_QUEUE_CHARACTERS, QUEUE_CHAR_HEADERS)
        _, rows = self._read_table(TAB_QUEUE_CHARACTERS, headers)
        pid = str(panel_id).strip()
        cid = str(character_id).strip()
        entry_id = str(updates.get("entry_id") or "").strip() or make_queue_character_entry_id(pid, cid)
        target = next(
            (
                r
                for r in rows
                if (str(r.get("entry_id") or "").strip() == entry_id)
                or (
                    str(r.get("panel_id") or "").strip() == pid
                    and str(r.get("character_id") or "").strip() == cid
                )
            ),
            None,
        )
        merged = {k: v for k, v in (target or {}).items() if k != "_row_number"}
        merged.update(updates)
        merged["entry_id"] = str(merged.get("entry_id") or entry_id)
        merged["panel_id"] = pid
        merged["character_id"] = cid
        if not merged.get("character_name"):
            merged["character_name"] = cid
        merged["updated_at"] = utc_now_iso()
        if target:
            self._write_row_by_headers(TAB_QUEUE_CHARACTERS, int(target["_row_number"]), headers, merged)
        else:
            self._append_row_by_headers(TAB_QUEUE_CHARACTERS, headers, merged)
        return merged

    def list_queue(self) -> List[Dict[str, Any]]:
        _, rows = self._read_table(TAB_QUEUE, QUEUE_HEADERS)
        char_rows = self.list_queue_characters()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item = {k: v for k, v in r.items() if k != "_row_number"}
            out.append(normalize_queue_row(item, char_rows=char_rows))
        return out

    def update_queue_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        headers, rows = self._read_table(TAB_QUEUE, QUEUE_HEADERS)
        char_rows = self.list_queue_characters(panel_id)
        target = next((r for r in rows if str(r.get("panel_id") or "").strip() == panel_id), None)
        merged = {k: v for k, v in (target or {}).items() if k != "_row_number"}
        merged["panel_id"] = panel_id
        patched = dict(updates)
        if "requires_previs" in patched and "needs_previs" not in patched:
            patched["needs_previs"] = patched["requires_previs"]
        elif "needs_previs" in patched and "requires_previs" not in patched:
            patched["requires_previs"] = patched["needs_previs"]
        merged.update(patched)
        if "preview_image" not in patched:
            merged["preview_image"] = resolve_queue_preview_image(merged, char_rows=char_rows)
        merged["updated_at"] = utc_now_iso()
        if target:
            self._write_row_by_headers(TAB_QUEUE, int(target["_row_number"]), headers, merged)
        else:
            self._append_row_by_headers(TAB_QUEUE, headers, merged)
        return normalize_queue_row(merged, char_rows=char_rows)

    def list_reviews(self) -> List[Dict[str, Any]]:
        _, rows = self._read_table(TAB_REVIEW, REVIEW_HEADERS)
        return [{k: v for k, v in r.items() if k != "_row_number"} for r in rows]

    def upsert_review_row(self, panel_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        headers, rows = self._read_table(TAB_REVIEW, REVIEW_HEADERS)
        target = next((r for r in rows if str(r.get("panel_id") or "").strip() == panel_id), None)
        merged = {k: v for k, v in (target or {}).items() if k != "_row_number"}
        merged["panel_id"] = panel_id
        merged.update(updates)
        merged["updated_at"] = utc_now_iso()
        if target:
            self._write_row_by_headers(TAB_REVIEW, int(target["_row_number"]), headers, merged)
        else:
            self._append_row_by_headers(TAB_REVIEW, headers, merged)
        return merged

    def replace_queue_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._replace_table_rows(TAB_QUEUE, QUEUE_HEADERS, rows)

    def replace_queue_character_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._replace_table_rows(TAB_QUEUE_CHARACTERS, QUEUE_CHAR_HEADERS, rows)

    def replace_review_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._replace_table_rows(TAB_REVIEW, REVIEW_HEADERS, rows)

    def list_skills(self) -> List[Dict[str, Any]]:
        _, rows = self._read_table(TAB_SKILL_GEMMA4, SKILL_HEADERS)
        out: List[Dict[str, Any]] = []
        for r in rows:
            item = {k: v for k, v in r.items() if k != "_row_number"}
            out.append(normalize_skill_row(item))
        return out

    def append_skill_candidate(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        headers, rows = self._read_table(TAB_SKILL_GEMMA4, SKILL_HEADERS)
        src_job = str(candidate.get("source_job_id") or "")
        src_panel = str(candidate.get("source_panel_id") or "")
        body = str(candidate.get("rule_body") or "")
        for existing in rows:
            if (
                src_job
                and str(existing.get("source_job_id") or "") == src_job
                and str(existing.get("source_panel_id") or "") == src_panel
                and str(existing.get("rule_body") or "") == body
            ):
                return {k: v for k, v in existing.items() if k != "_row_number"}
        row = {
            "rule_id": candidate.get("rule_id") or f"skill_{len(rows) + 1:04d}",
            "enabled": False,
            "approval_status": SKILL_CANDIDATE,
            "category": candidate.get("category", "general"),
            "rule_body": body,
            "target_skill": candidate.get("target_skill", "Gemma4_Skill"),
            "added_date": candidate.get("added_date") or utc_now_iso()[:10],
            "source_panel_id": src_panel,
            "source_job_id": src_job,
            "rule_scope": normalize_skill_scope(candidate.get("rule_scope")),
            "scene_tone": normalize_skill_tone(candidate.get("scene_tone")),
        }
        self._append_row_by_headers(TAB_SKILL_GEMMA4, headers, row)
        return row

    # ---- Drive helpers (AppSheet Image relative paths) ----

    def resolve_drive_root_folder_id(self) -> str:
        if self._drive_root_folder_id:
            return self._drive_root_folder_id
        url = f"{DRIVE_API_BASE}/files/{self.spreadsheet_id}"
        meta = self._request(
            self.drive_auth,
            "GET",
            url,
            params={"fields": "id,name,parents", "supportsAllDrives": "true"},
        )
        parents = meta.get("parents") or []
        if not parents:
            raise SheetsApiError("スプレッドシートの親フォルダIDをDriveから解決できませんでした", retryable=False)
        self._drive_root_folder_id = str(parents[0])
        return self._drive_root_folder_id

    def _find_drive_child(self, parent_id: str, name: str, *, is_folder: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        q_parts = [
            f"'{_escape_drive_q(parent_id)}' in parents",
            f"name = '{_escape_drive_q(name)}'",
            "trashed = false",
        ]
        if is_folder is True:
            q_parts.append(f"mimeType = '{FOLDER_MIME}'")
        elif is_folder is False:
            q_parts.append(f"mimeType != '{FOLDER_MIME}'")
        res = self._request(
            self.drive_auth,
            "GET",
            f"{DRIVE_API_BASE}/files",
            params={
                "q": " and ".join(q_parts),
                "fields": "files(id,name,mimeType,modifiedTime,size)",
                "orderBy": "modifiedTime desc",
                "pageSize": 5,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        files = res.get("files") or []
        return files[0] if files else None

    def _ensure_drive_folder(self, parent_id: str, folder_name: str) -> str:
        existing = self._find_drive_child(parent_id, folder_name, is_folder=True)
        if existing:
            return str(existing["id"])
        created = self._request(
            self.drive_auth,
            "POST",
            f"{DRIVE_API_BASE}/files",
            params={"fields": "id,name", "supportsAllDrives": "true"},
            json_body={
                "name": folder_name,
                "mimeType": FOLDER_MIME,
                "parents": [parent_id],
            },
        )
        return str(created["id"])

    def download_image(self, rel_path: str) -> bytes:
        safe_rel = _safe_rel_image_path(rel_path)
        parts = list(safe_rel.parts)
        current_parent = self.resolve_drive_root_folder_id()

        for folder in parts[:-1]:
            found_dir = self._find_drive_child(current_parent, folder, is_folder=True)
            if not found_dir:
                raise PrevisNotFoundError(f"Drive上にフォルダが見つかりません: {folder} (path={rel_path})")
            current_parent = str(found_dir["id"])

        file_name = parts[-1]
        found_file = self._find_drive_child(current_parent, file_name, is_folder=False)
        if not found_file:
            raise PrevisNotFoundError(f"Drive上に画像ファイルが見つかりません: {rel_path}")

        file_id = str(found_file["id"])
        return self._request(
            self.drive_auth,
            "GET",
            f"{DRIVE_API_BASE}/files/{file_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            expect_json=False,
        )

    def upload_image(self, rel_path: str, content: bytes) -> str:
        safe_rel = _safe_rel_image_path(rel_path)
        parts = list(safe_rel.parts)
        current_parent = self.resolve_drive_root_folder_id()

        for folder in parts[:-1]:
            current_parent = self._ensure_drive_folder(current_parent, folder)

        file_name = parts[-1]
        mime = mimetypes.guess_type(file_name)[0] or "image/png"
        existing = self._find_drive_child(current_parent, file_name, is_folder=False)
        if existing:
            file_id = str(existing["id"])
            self._request(
                self.drive_auth,
                "PATCH",
                f"{DRIVE_UPLOAD_BASE}/files/{file_id}",
                params={"uploadType": "media", "fields": "id,name", "supportsAllDrives": "true"},
                data=bytes(content),
                headers={"Content-Type": mime},
            )
            return safe_rel.as_posix()

        boundary = f"mgf_boundary_{uuid.uuid4().hex}"
        metadata_bytes = json.dumps(
            {"name": file_name, "parents": [current_parent]},
            ensure_ascii=False,
        ).encode("utf-8")
        body = (
            f"--{boundary}\r\n"
            "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        ).encode("utf-8") + metadata_bytes + (
            f"\r\n--{boundary}\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8") + bytes(content) + f"\r\n--{boundary}--\r\n".encode("utf-8")

        self._request(
            self.drive_auth,
            "POST",
            f"{DRIVE_UPLOAD_BASE}/files",
            params={"uploadType": "multipart", "fields": "id,name", "supportsAllDrives": "true"},
            data=body,
            headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )
        return safe_rel.as_posix()
