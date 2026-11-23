"""Google OAuth 2.0 (Desktop App) and optional Service Account (Sheets-only) auth.

Design rules:
- Personal My Drive uploads MUST use the dedicated Google account's OAuth 2.0
  refresh_token (never Service Account, which has 0 storage quota on personal My Drive).
- Service Account (optional hybrid mode) is restricted strictly to Google Sheets API.
- Credentials live under .manga/credentials/ (excluded by .gitignore) and secret
  values are never printed or embedded in source JSON or error messages.
"""
from __future__ import annotations

import abc
import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, Dict, List, Optional
import urllib.parse

import requests

from worker.sheets_client import AuthExpiredError, SheetsApiError
from worker.state_store import atomic_write_json, read_json_file, utc_now_iso


GOOGLE_OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
GOOGLE_SHEETS_ONLY_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
]

DEFAULT_CLIENT_PATH = Path(".manga/credentials/google_oauth_client.json")
DEFAULT_TOKEN_PATH = Path(".manga/credentials/google_oauth_token.json")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def load_installed_client_config(client_path: Path) -> Dict[str, Any]:
    path = Path(client_path)
    if not path.exists():
        raise AuthExpiredError(
            f"OAuthクライアント設定ファイルが見つかりません: {path} "
            "(GCPでデスクトップアプリ用OAuthクライアントJSONを作成・配置してください)"
        )
    raw = read_json_file(path)
    if not isinstance(raw, dict):
        raise AuthExpiredError("OAuthクライアント設定ファイルのJSON形式が不正です")
    section = raw.get("installed") or raw.get("web")
    if not isinstance(section, dict):
        raise AuthExpiredError("OAuthクライアント設定に 'installed' セクションがありません")
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    auth_uri = str(section.get("auth_uri") or "https://accounts.google.com/o/oauth2/auth").strip()
    token_uri = str(section.get("token_uri") or "https://oauth2.googleapis.com/token").strip()
    if not client_id or not client_secret:
        raise AuthExpiredError("OAuthクライアント設定に client_id または client_secret がありません")
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": auth_uri,
        "token_uri": token_uri,
    }


class GoogleAuthProvider(abc.ABC):
    """Provides valid OAuth2 Bearer access tokens."""

    supports_personal_drive_write: bool = False

    @abc.abstractmethod
    def get_access_token(self, *, force_refresh: bool = False) -> str:
        pass


class GoogleOAuthProvider(GoogleAuthProvider):
    """Desktop App OAuth 2.0 provider with automatic refresh_token renewal."""

    supports_personal_drive_write: bool = True

    def __init__(
        self,
        *,
        client_path: Path = DEFAULT_CLIENT_PATH,
        token_path: Path = DEFAULT_TOKEN_PATH,
        scopes: Optional[List[str]] = None,
        http_session: Optional[Any] = None,
        timeout_seconds: float = 30.0,
    ):
        self.client_path = Path(client_path)
        self.token_path = Path(token_path)
        self.scopes = list(scopes or GOOGLE_OAUTH_SCOPES)
        self._http = http_session or requests.Session()
        self.timeout_seconds = float(timeout_seconds)

    def _load_token(self) -> Dict[str, Any]:
        data = read_json_file(self.token_path)
        if not isinstance(data, dict) or not data.get("refresh_token"):
            raise AuthExpiredError(
                f"OAuthトークンが未取得または refresh_token がありません ({self.token_path})。"
                "`python -m worker.google_auth login` で初回認可を実行してください。"
            )
        return data

    def get_access_token(self, *, force_refresh: bool = False) -> str:
        token_data = self._load_token()
        access_token = str(token_data.get("access_token") or "")
        expires_at = float(token_data.get("expires_at") or 0)
        if not force_refresh and access_token and (expires_at - 60.0) > time.time():
            return access_token

        cfg = load_installed_client_config(self.client_path)
        try:
            resp = self._http.post(
                cfg["token_uri"],
                data={
                    "client_id": cfg["client_id"],
                    "client_secret": cfg["client_secret"],
                    "refresh_token": token_data["refresh_token"],
                    "grant_type": "refresh_token",
                },
                timeout=self.timeout_seconds,
            )
        except Exception as exc:
            raise SheetsApiError(f"Google OAuth トークン更新通信エラー: {exc}", retryable=True) from exc

        payload = {}
        try:
            payload = resp.json()
        except Exception:
            pass

        if resp.status_code >= 400:
            err_kind = str(payload.get("error") or "")
            if resp.status_code in (400, 401) and err_kind in ("invalid_grant", "unauthorized_client", "invalid_client"):
                raise AuthExpiredError(
                    f"Google OAuth リフレッシュトークンが失効しました ({err_kind})。"
                    "`python -m worker.google_auth login` で再認可してください。"
                )
            raise SheetsApiError(
                f"Google OAuth トークン更新エラー (HTTP {resp.status_code}: {err_kind or 'unknown'})",
                retryable=resp.status_code >= 500 or resp.status_code == 429,
            )

        new_access = str(payload.get("access_token") or "")
        if not new_access:
            raise AuthExpiredError("Google OAuth 応答に access_token が含まれていません")

        expires_in = int(payload.get("expires_in") or 3600)
        updated = {
            **token_data,
            "access_token": new_access,
            "token_type": payload.get("token_type", "Bearer"),
            "expires_at": time.time() + expires_in,
            "scope": payload.get("scope", token_data.get("scope", " ".join(self.scopes))),
            "updated_at": utc_now_iso(),
        }
        if payload.get("refresh_token"):
            updated["refresh_token"] = payload["refresh_token"]
        atomic_write_json(self.token_path, updated)
        return new_access

    def run_local_oauth_flow(self, *, timeout_seconds: float = 300.0) -> Dict[str, Any]:
        """Execute Installed App OAuth 2.0 loopback flow (PKCE S256, offline access)."""
        cfg = load_installed_client_config(self.client_path)
        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = _b64url(hashlib.sha256(code_verifier.encode("ascii")).digest())

        result_holder: Dict[str, Optional[str]] = {"code": None, "error": None, "state": None}
        done_event = threading.Event()

        class CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                result_holder["state"] = (qs.get("state") or [None])[0]
                result_holder["code"] = (qs.get("code") or [None])[0]
                result_holder["error"] = (qs.get("error") or [None])[0]
                done_event.set()

                if result_holder["code"] and result_holder["state"] == state:
                    html = (
                        "<html><body style='font-family:sans-serif;padding:24px'>"
                        "<h2>MangaGitFlow OAuth 認可完了</h2>"
                        "<p>このタブは閉じて問題ありません。</p></body></html>"
                    )
                    self.send_response(200)
                else:
                    html = (
                        "<html><body style='font-family:sans-serif;padding:24px'>"
                        "<h2>認可がキャンセルまたは失敗しました</h2></body></html>"
                    )
                    self.send_response(400)
                body = html.encode("utf-8")
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
        port = server.server_address[1]
        redirect_uri = f"http://localhost:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        params = {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        auth_url = cfg["auth_uri"] + "?" + urllib.parse.urlencode(params)
        print(f"OAUTH_AUTHORIZE_URL: {auth_url}", flush=True)

        try:
            finished = done_event.wait(timeout=timeout_seconds)
        finally:
            server.shutdown()
            server.server_close()

        if not finished:
            raise AuthExpiredError("OAuth認可がタイムアウトしました。再度実行してください。")
        if result_holder["error"]:
            raise AuthExpiredError(f"OAuth認可が拒否されました: {result_holder['error']}")
        if result_holder["state"] != state or not result_holder["code"]:
            raise AuthExpiredError("OAuthコールバックの state または code が不正です")

        resp = self._http.post(
            cfg["token_uri"],
            data={
                "code": result_holder["code"],
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
            timeout=self.timeout_seconds,
        )
        payload = resp.json()
        if resp.status_code >= 400 or not payload.get("access_token"):
            err_kind = payload.get("error") or f"HTTP {resp.status_code}"
            raise AuthExpiredError(f"OAuthトークン交換に失敗しました: {err_kind}")
        if not payload.get("refresh_token"):
            raise AuthExpiredError(
                "refresh_token が取得できませんでした。Googleアカウントのアプリ接続を一度解除してから再認可してください。"
            )

        expires_in = int(payload.get("expires_in") or 3600)
        token_record = {
            "schema_version": 1,
            "auth_type": "oauth2_installed",
            "access_token": payload["access_token"],
            "refresh_token": payload["refresh_token"],
            "token_type": payload.get("token_type", "Bearer"),
            "expires_at": time.time() + expires_in,
            "scope": payload.get("scope", " ".join(self.scopes)),
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        atomic_write_json(self.token_path, token_record)
        return {
            "status": "authorized",
            "token_path": str(self.token_path),
            "scope": token_record["scope"],
            "has_refresh_token": True,
        }

    def status(self) -> Dict[str, Any]:
        exists = self.token_path.exists()
        if not exists:
            return {"authorized": False, "token_path": str(self.token_path)}
        data = read_json_file(self.token_path) or {}
        expires_at = float(data.get("expires_at") or 0)
        return {
            "authorized": bool(data.get("refresh_token")),
            "token_path": str(self.token_path),
            "has_refresh_token": bool(data.get("refresh_token")),
            "access_token_valid": (expires_at - 60.0) > time.time(),
            "scope": data.get("scope", ""),
            "updated_at": data.get("updated_at", ""),
        }


class GoogleServiceAccountProvider(GoogleAuthProvider):
    """Optional hybrid Service Account provider strictly restricted to Google Sheets API.

    NEVER permitted for personal My Drive writes (`supports_personal_drive_write = False`).
    """

    supports_personal_drive_write: bool = False

    def __init__(
        self,
        *,
        sa_json_path: Path,
        scopes: Optional[List[str]] = None,
        http_session: Optional[Any] = None,
        timeout_seconds: float = 30.0,
    ):
        self.sa_json_path = Path(sa_json_path)
        self.scopes = list(scopes or GOOGLE_SHEETS_ONLY_SCOPES)
        self._http = http_session or requests.Session()
        self.timeout_seconds = float(timeout_seconds)
        self._cached_token: Optional[str] = None
        self._expires_at: float = 0.0

    def _build_signed_jwt(self, sa: Dict[str, Any]) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT"}
        claims = {
            "iss": sa["client_email"],
            "scope": " ".join(self.scopes),
            "aud": sa.get("token_uri") or "https://oauth2.googleapis.com/token",
            "iat": now,
            "exp": now + 3600,
        }
        signing_input = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}.{_b64url(json.dumps(claims, separators=(',', ':')).encode())}"
        private_key = serialization.load_pem_private_key(sa["private_key"].encode("utf-8"), password=None)
        signature = private_key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        return f"{signing_input}.{_b64url(signature)}"

    def get_access_token(self, *, force_refresh: bool = False) -> str:
        if not force_refresh and self._cached_token and (self._expires_at - 60.0) > time.time():
            return self._cached_token
        sa = read_json_file(self.sa_json_path)
        if not isinstance(sa, dict) or not sa.get("client_email") or not sa.get("private_key"):
            raise AuthExpiredError(f"サービスアカウントJSONが不正または存在しません: {self.sa_json_path}")
        assertion = self._build_signed_jwt(sa)
        token_uri = sa.get("token_uri") or "https://oauth2.googleapis.com/token"
        resp = self._http.post(
            token_uri,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            timeout=self.timeout_seconds,
        )
        payload = resp.json()
        if resp.status_code >= 400 or not payload.get("access_token"):
            raise AuthExpiredError(f"サービスアカウント認証失敗: {payload.get('error') or resp.status_code}")
        self._cached_token = str(payload["access_token"])
        self._expires_at = time.time() + int(payload.get("expires_in") or 3600)
        return self._cached_token


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Google OAuth 2.0 helper for MangaGitFlow worker")
    parser.add_argument("command", choices=["login", "status"])
    parser.add_argument("--client", default=str(DEFAULT_CLIENT_PATH))
    parser.add_argument("--token", default=str(DEFAULT_TOKEN_PATH))
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args(argv)

    provider = GoogleOAuthProvider(client_path=Path(args.client), token_path=Path(args.token))
    if args.command == "status":
        print(json.dumps(provider.status(), ensure_ascii=False, indent=2))
        return 0
    res = provider.run_local_oauth_flow(timeout_seconds=args.timeout)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
