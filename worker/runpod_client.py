"""Guarded Runpod Serverless (Qwen-Image-Edit) ExternalApiClient implementation.

Integrates with worker.external_api.ExternalCallDispatcher durable outbox:
- submit_panel_job() calls Runpod /run and returns status='SUBMITTED' + remote job id
  immediately so WorkerStateStore persists request_id BEFORE polling begins.
- poll_request(request_id) queries Runpod /status/{id}, extracts the generated image,
  and applies deterministic grayscale enforcement (max RGB chroma = 0).
- Never stores API keys in source JSON, workflows, or manifests; credentials are read
  exclusively from environment variables (or workspace .env).
- Live API calls require explicit opt-in (allow_live_api=True and RUNPOD_ALLOW_LIVE_API=1
  when require_env_opt_in=True) to prevent accidental billing during tests.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request

from worker.external_api import (
    ExternalApiClient,
    ExternalApiDefiniteError,
    ExternalApiUncertainError,
    ExternalDispatchResponse,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QWEN_MODEL = "Qwen/Qwen-Image-Edit-2511"
DEFAULT_NEGATIVE_PROMPT = (
    "color, colored, full color, pastel colors, chromatic, photorealistic, 3d render, "
    "speech balloons, text, lettering, panel borders, watermark, signature, blurry, low quality"
)


def load_runpod_credentials(
    *,
    env_file: Optional[Path] = None,
    api_key_env: str = "RUNPOD_API_KEY",
    endpoint_id_env: str = "RUNPOD_ENDPOINT_ID",
) -> Tuple[str, str]:
    """Read Runpod credentials from environment variables (falling back to .env file)."""
    path = env_file or (ROOT / ".env")
    parsed_env: Dict[str, str] = {}
    if path.exists() and path.is_file():
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                parsed_env[k] = v

    api_key = (os.environ.get(api_key_env) or parsed_env.get(api_key_env) or "").strip()
    endpoint_id = (os.environ.get(endpoint_id_env) or parsed_env.get(endpoint_id_env) or "").strip()
    return api_key, endpoint_id


def encode_image_bytes_b64(raw_bytes: bytes, *, max_dim: int = 1024) -> Tuple[str, str]:
    """Normalize image bytes to PNG (bounded by max_dim) and return (base64, sha256)."""
    sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > max_dim:
                rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            out_bytes = buf.getvalue()
    except Exception:
        out_bytes = raw_bytes
    return base64.b64encode(out_bytes).decode("ascii"), sha


def enforce_grayscale_png(raw_bytes: bytes, *, apply_guard: bool = True) -> Tuple[bytes, int, Tuple[int, int]]:
    """Measure raw max RGB chroma and deterministically enforce strict monochrome manga PNG."""
    from PIL import Image

    with Image.open(io.BytesIO(raw_bytes)) as im:
        rgb = im.convert("RGB")
        data = rgb.get_flattened_data() if hasattr(rgb, "get_flattened_data") else rgb.getdata()
        raw_chroma = max((max(r, g, b) - min(r, g, b) for r, g, b in data), default=0)
        size = rgb.size
        if not apply_guard:
            return raw_bytes, int(raw_chroma), size
        final = rgb.convert("L").convert("RGB") if raw_chroma > 0 else rgb
        buf = io.BytesIO()
        final.save(buf, format="PNG")
        return buf.getvalue(), int(raw_chroma), size


def load_character_sheets_map(path: Optional[Path]) -> Dict[str, Path]:
    """Load character_id -> local sheet PNG path mapping from JSON file."""
    if path is None:
        return {}
    json_path = Path(path).resolve()
    if not json_path.exists():
        raise FileNotFoundError(f"キャラシートマップが見つかりません: {json_path}")
    raw = json.loads(json_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("キャラシートマップは {character_id: image_path} の JSON オブジェクトにしてください")
    resolved: Dict[str, Path] = {}
    for cid, val in raw.items():
        p = Path(str(val))
        if not p.is_absolute():
            p = (json_path.parent / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"キャラシート画像が見つかりません ({cid}): {p}")
        resolved[str(cid)] = p
    return resolved


def compose_panel_prompt(
    master: Dict[str, Any],
    panel: Dict[str, Any],
    *,
    character_ids: Optional[List[str]] = None,
    revision_instruction: str = "",
    direction_request: str = "",
    previs_mode: str = "",
    image_slot_descriptions: Optional[List[str]] = None,
    detail_prompt_override: Optional[str] = None,
    single_character_isolation: bool = False,
) -> Tuple[str, str]:
    """Compose a safe monochrome manga prompt + negative prompt from canonical master panel."""
    visual = panel.get("visual") or {}
    chars_by_id = {
        str(c.get("id")): c
        for c in (master.get("characters") or [])
        if isinstance(c, dict) and c.get("id")
    }
    selected_cids = list(character_ids or [])
    if not single_character_isolation:
        primary_cid = str(visual.get("character") or "").strip()
        if primary_cid and primary_cid not in selected_cids:
            selected_cids.insert(0, primary_cid)

    parts: List[str] = [
        "monochrome black-and-white Japanese manga illustration, crisp ink lineart, clean screentones, "
        "pure white background behind character for clean cutout, no speech balloons, no text, no panel borders"
    ]
    if single_character_isolation:
        parts.append("single character foreground only, isolated figure, no other characters")
    style_vis = str((master.get("style") or {}).get("visual") or "").strip()
    if style_vis:
        parts.append(style_vis)

    for cid in selected_cids:
        c = chars_by_id.get(cid)
        if c:
            desc = str(c.get("prompt") or "").strip()
            name = str(c.get("name") or cid).strip()
            if desc:
                parts.append(f"Character ({name}): {desc}")

    for label, key in (
        ("Shot", "shot"),
        ("Pose", "pose"),
        ("Expression", "expression"),
        ("Details", "prompt"),
    ):
        val = str(detail_prompt_override).strip() if (key == "prompt" and detail_prompt_override) else str(visual.get(key) or "").strip()
        if val:
            parts.append(f"{label}: {val}")

    direction = str(panel.get("direction") or "").strip()
    if direction:
        parts.append(f"Direction: {direction}")

    resolved_dir_req = str(direction_request or panel.get("direction_request") or "").strip()
    if resolved_dir_req:
        parts.append(f"Additional direction request: {resolved_dir_req}")

    if not single_character_isolation and (previs_mode == "group" or str(panel.get("coupling_mode") or "") == "coupled"):
        parts.append(
            "Group composition rule: strictly preserve relative character placement, foreground/background overlap order, "
            "contact weight distribution, camera framing, distance, and eye-line direction from the primary group previs (previs_all / merged_ref)"
        )

    if str(panel.get("line_style") or "") == "detailed":
        parts.append("Line weight: fine detailed G-pen ink lineart with delicate hatching")

    if image_slot_descriptions:
        parts.append("Reference image priority: " + "; ".join(image_slot_descriptions))

    if revision_instruction.strip():
        parts.append(f"Revision instruction: {revision_instruction.strip()}")

    prompt = ". ".join(parts)
    return prompt, DEFAULT_NEGATIVE_PROMPT


def build_panel_generation_payload(
    *,
    master: Dict[str, Any],
    panel: Dict[str, Any],
    panel_id: str,
    character_ids: List[str],
    uploaded_refs: List[Dict[str, Any]],
    ref_image_bytes: List[bytes],
    character_sheets: Optional[Dict[str, Path]] = None,
    revision_instruction: str = "",
    direction_request: str = "",
    previs_mode: str = "",
    decision: Optional[str] = None,
    prompt_override: Optional[str] = None,
    negative_prompt_override: Optional[str] = None,
    detail_prompt_override: Optional[str] = None,
    single_character_isolation: bool = False,
    seed_override: Optional[int] = None,
    steps: int = 30,
    cfg: float = 4.5,
) -> Dict[str, Any]:
    """Build normalized panel generation payload consumable by both Mock and Runpod clients.

    When `previs_all` is present (e.g. group panels), `previs_all` is always ordered FIRST
    as the primary composition authority, followed by character identity sheets, and
    individual `previs_char` images are attached last as auxiliary pose references only.
    """
    visual = panel.get("visual") or {}
    chars_by_id = {
        str(c.get("id")): str(c.get("name") or c.get("id"))
        for c in (master.get("characters") or [])
        if isinstance(c, dict) and c.get("id")
    }

    # Pair uploaded_refs metadata with raw bytes safely
    paired_refs: List[Tuple[Dict[str, Any], bytes]] = []
    for idx, raw in enumerate(ref_image_bytes):
        if not raw:
            continue
        meta = uploaded_refs[idx] if idx < len(uploaded_refs) and isinstance(uploaded_refs[idx], dict) else {}
        paired_refs.append((meta, raw))

    previs_all_items = [(m, b) for m, b in paired_refs if m.get("role") in ("previs_all", "merged_ref")]
    previs_char_items = [(m, b) for m, b in paired_refs if m.get("role") == "previs_char"]
    other_ref_items = [(m, b) for m, b in paired_refs if m.get("role") not in ("previs_all", "merged_ref", "previs_char")]
    has_previs_all = len(previs_all_items) > 0

    sheet_items: List[Tuple[str, bytes]] = []
    sheets_map = character_sheets or {}
    for cid in character_ids:
        sheet_path = sheets_map.get(cid)
        if sheet_path and Path(sheet_path).exists():
            sheet_items.append((cid, Path(sheet_path).read_bytes()))

    # Build ordered image attachment queue
    ordered_candidates: List[Tuple[str, str, Optional[str], bytes]] = []
    if has_previs_all:
        for meta, raw in previs_all_items:
            role_name = str(meta.get("role") or "previs_all")
            ordered_candidates.append((role_name, "primary_composition", None, raw))
        for cid, raw in sheet_items:
            ordered_candidates.append(("character_sheet", "identity", cid, raw))
        for meta, raw in [*previs_char_items, *other_ref_items]:
            role = str(meta.get("role") or "reference")
            cid = str(meta.get("character_id") or "") or None
            prio = "auxiliary_pose" if role == "previs_char" else "auxiliary_reference"
            ordered_candidates.append((role, prio, cid, raw))
    else:
        for cid, raw in sheet_items:
            ordered_candidates.append(("character_sheet", "identity", cid, raw))
        for meta, raw in [*previs_char_items, *other_ref_items]:
            role = str(meta.get("role") or "previs_char")
            cid = str(meta.get("character_id") or "") or None
            ordered_candidates.append((role, "pose", cid, raw))

    input_images_b64: List[str] = []
    image_hashes: List[str] = []
    input_image_roles: List[Dict[str, Any]] = []
    image_slot_descriptions: List[str] = []
    seen_hashes = set()

    for role, priority, cid, raw in ordered_candidates:
        b64, sha = encode_image_bytes_b64(raw)
        if sha in seen_hashes:
            continue
        seen_hashes.add(sha)
        idx_1 = len(input_images_b64) + 1
        input_images_b64.append(b64)
        image_hashes.append(sha)
        input_image_roles.append(
            {
                "index": idx_1,
                "role": role,
                "priority": priority,
                "character_id": cid,
                "sha256": sha,
            }
        )
        cname = chars_by_id.get(cid, cid) if cid else ""
        if role in ("previs_all", "merged_ref"):
            tag = "previs_all" if role == "previs_all" else "merged_ref"
            image_slot_descriptions.append(
                f"Image {idx_1} is PRIMARY COMPOSITION AUTHORITY ({tag}): follow exact relative layout, overlap order, camera, and eye-line flow"
            )
        elif role == "character_sheet":
            image_slot_descriptions.append(
                f"Image {idx_1} is Character Sheet ({cname or cid}): preserve fixed face/hair/outfit identity"
            )
        elif role == "previs_char":
            if has_previs_all:
                image_slot_descriptions.append(
                    f"Image {idx_1} is AUXILIARY pose hint ({cname or cid or 'character'}): individual pose detail only; NEVER override Image 1 (previs_all) layout"
                )
            else:
                image_slot_descriptions.append(
                    f"Image {idx_1} is Pose Reference ({cname or cid or 'character'})"
                )

    resolved_dir_req = str(direction_request or panel.get("direction_request") or "").strip()
    default_prompt, default_negative = compose_panel_prompt(
        master,
        panel,
        character_ids=character_ids,
        revision_instruction=revision_instruction,
        direction_request=resolved_dir_req,
        previs_mode=previs_mode,
        image_slot_descriptions=image_slot_descriptions,
        detail_prompt_override=detail_prompt_override,
        single_character_isolation=single_character_isolation,
    )
    prompt = str(prompt_override).strip() if prompt_override and str(prompt_override).strip() else default_prompt
    if prompt_override and image_slot_descriptions and "Reference image priority:" not in prompt:
        prompt = f"{prompt}. Reference image priority: " + "; ".join(image_slot_descriptions)
    negative_prompt = (
        str(negative_prompt_override).strip()
        if negative_prompt_override and str(negative_prompt_override).strip()
        else default_negative
    )
    seed = int(seed_override) if seed_override is not None else int(visual.get("seed") or 3829102)

    payload: Dict[str, Any] = {
        "panel_id": panel_id,
        "direction": panel.get("direction", ""),
        "visual": visual,
        "character_ids": list(character_ids),
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "seed": seed,
        "width": int(visual.get("width") or 768),
        "height": int(visual.get("height") or 1024),
        "num_inference_steps": int(steps),
        "true_cfg_scale": float(cfg),
        "references": [
            {"path": r["path"], "role": r.get("role"), "character_id": r.get("character_id")}
            for r in uploaded_refs
        ],
        "input_images_b64": input_images_b64,
        "input_image_hashes": image_hashes,
        "input_image_roles": input_image_roles,
    }
    if previs_mode:
        payload["previs_mode"] = previs_mode
    for opt_k in ("staging_mode", "coupling_mode", "previs_scope", "interaction_type", "line_style"):
        if panel.get(opt_k):
            payload[opt_k] = panel[opt_k]
    if isinstance(panel.get("layer_prompts"), dict) and panel.get("layer_prompts"):
        payload["layer_prompts"] = dict(panel["layer_prompts"])
    if resolved_dir_req:
        payload["direction_request"] = resolved_dir_req
    if decision:
        payload["decision"] = decision
    if revision_instruction:
        payload["instruction"] = revision_instruction
    return payload


def _extract_runpod_image_b64(status_payload: Dict[str, Any], job_id: str) -> str:
    output = status_payload.get("output")
    if isinstance(output, str) and output.startswith("data:image"):
        return output.split(",", 1)[1]
    if not isinstance(output, dict):
        raise ExternalApiDefiniteError(
            f"RunPod ジョブ ({job_id}) の出力形式が不正です: output={type(output).__name__}",
            retryable=False,
        )

    for direct_key in ("image_base64", "image_b64", "result"):
        val = output.get(direct_key)
        if isinstance(val, str) and val:
            return val.split(",", 1)[1] if "," in val else val

    data_list = output.get("data")
    if isinstance(data_list, list) and data_list:
        first = data_list[0]
        if isinstance(first, dict):
            b64_val = first.get("b64_json") or first.get("image_b64")
            if isinstance(b64_val, str) and b64_val:
                return b64_val.split(",", 1)[1] if "," in b64_val else b64_val

    for choice in output.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        msg = choice.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url_val = str((part.get("image_url") or {}).get("url") or "")
                    if "base64," in url_val:
                        return url_val.split("base64,", 1)[1]

    raise ExternalApiDefiniteError(
        f"RunPod ジョブ ({job_id}) の出力に画像データが含まれていません",
        retryable=False,
    )


def build_runpod_request_body(
    payload: Dict[str, Any],
    *,
    model: str = DEFAULT_QWEN_MODEL,
) -> Tuple[Dict[str, Any], str]:
    """Convert normalized panel payload into verified Runpod vLLM-Omni request JSON."""
    images = [img for img in (payload.get("input_images_b64") or []) if isinstance(img, str) and img]
    if not images:
        raise ExternalApiDefiniteError(
            f"{payload.get('panel_id', '')}: Qwen-Image-Edit は I2I 専用のため参照画像（キャラシートまたはプリビズ画像）が1枚以上必要です",
            retryable=False,
        )

    prompt = str(payload.get("prompt") or payload.get("direction") or "").strip()
    if not prompt:
        raise ExternalApiDefiniteError(
            f"{payload.get('panel_id', '')}: 生成プロンプトが空です",
            retryable=False,
        )

    negative_prompt = str(payload.get("negative_prompt") or DEFAULT_NEGATIVE_PROMPT)
    seed = int(payload.get("seed") or 3829102)
    width = int(payload.get("width") or 768)
    height = int(payload.get("height") or 1024)
    steps = int(payload.get("num_inference_steps") or 30)
    cfg = float(payload.get("true_cfg_scale") or 4.5)

    if len(images) >= 2:
        content_blocks: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        for b64_img in images:
            content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}})
        route = "/v1/chat/completions"
        body = {
            "input": {
                "openai_route": route,
                "openai_input": {
                    "model": model,
                    "messages": [{"role": "user", "content": content_blocks}],
                    "width": width,
                    "height": height,
                    "num_inference_steps": steps,
                    "true_cfg_scale": cfg,
                    "negative_prompt": negative_prompt,
                    "seed": seed,
                },
            }
        }
        return body, route

    route = "/v1/images/edits"
    body = {
        "input": {
            "openai_route": route,
            "openai_input": {
                "model": model,
                "prompt": prompt,
                "image_b64": images[0],
                "negative_prompt": negative_prompt,
                "num_inference_steps": steps,
                "true_cfg_scale": cfg,
                "seed": seed,
                "size": f"{width}x{height}",
                "response_format": "b64_json",
            },
        }
    }
    return body, route


class _StdlibHttpResponse:
    def __init__(self, status_code: int, body: bytes):
        self.status_code = int(status_code)
        self._body = body
        self.text = body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text) if self.text else {}


class _StdlibHttpSession:
    """Zero-dependency HTTP session fallback using Python stdlib urllib.request."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        json: Optional[Dict[str, Any]] = None,
        timeout: float = 60.0,
    ) -> _StdlibHttpResponse:
        import json as _json

        data = _json.dumps(json, ensure_ascii=False).encode("utf-8") if json is not None else None
        req = urllib.request.Request(url, data=data, headers=dict(headers or {}), method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _StdlibHttpResponse(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            finally:
                exc.close()
            return _StdlibHttpResponse(exc.code, body)


def _default_http_session() -> Any:
    try:
        import requests  # type: ignore

        return requests.Session()
    except ImportError:
        return _StdlibHttpSession()


class RunpodQwenEditClient(ExternalApiClient):
    """Production Runpod Serverless client implementing ExternalApiClient."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        endpoint_id: Optional[str] = None,
        api_base: Optional[str] = None,
        model: str = DEFAULT_QWEN_MODEL,
        apply_grayscale_guard: bool = True,
        allow_live_api: bool = False,
        require_env_opt_in: bool = True,
        timeout_seconds: float = 60.0,
        http_session: Optional[Any] = None,
        env_file: Optional[Path] = None,
    ):
        env_key, env_ep = load_runpod_credentials(env_file=env_file)
        self.api_key = (api_key if api_key is not None else env_key).strip()
        self.endpoint_id = (endpoint_id if endpoint_id is not None else env_ep).strip()
        self.api_base = (
            api_base.rstrip("/")
            if api_base
            else (f"https://api.runpod.ai/v2/{self.endpoint_id}" if self.endpoint_id else "")
        )
        self.model = model
        self.apply_grayscale_guard = bool(apply_grayscale_guard)
        self.allow_live_api = bool(allow_live_api)
        self.require_env_opt_in = bool(require_env_opt_in)
        self.timeout_seconds = float(timeout_seconds)
        self._http = http_session or _default_http_session()

    def _assert_allowed(self) -> None:
        if not self.allow_live_api:
            raise ExternalApiDefiniteError(
                "Runpod ライブAPI呼び出しは明示許可 (allow_live_api=True) が必要です（誤課金防止ガード）",
                retryable=False,
            )
        if self.require_env_opt_in and os.environ.get("RUNPOD_ALLOW_LIVE_API") != "1":
            raise ExternalApiDefiniteError(
                "Runpod ライブAPI呼び出しには環境変数 RUNPOD_ALLOW_LIVE_API=1 の設定が必要です（誤課金防止ガード）",
                retryable=False,
            )
        if not self.api_base:
            raise ExternalApiDefiniteError(
                "RUNPOD_ENDPOINT_ID（または api_base）が設定されていません",
                retryable=False,
            )
        if not self.api_key:
            raise ExternalApiDefiniteError(
                "RUNPOD_API_KEY が設定されていません（ソースJSONへは保存できません）",
                retryable=False,
            )

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def submit_panel_job(
        self,
        panel_id: str,
        payload: Dict[str, Any],
        *,
        idempotency_key: str,
    ) -> ExternalDispatchResponse:
        self._assert_allowed()
        body, route = build_runpod_request_body(payload, model=self.model)
        url = f"{self.api_base}/run"

        try:
            resp = self._http.request(
                "POST",
                url,
                headers=self._headers(),
                json=body,
                timeout=self.timeout_seconds,
            )
        except Exception as exc:
            # Transport failure during /run submit has uncertain remote side-effects -> NEVER resend unconditionally
            raise ExternalApiUncertainError(
                f"RunPod /run 送信中に通信エラーが発生し結果不明です ({panel_id}): {exc}"
            ) from exc

        status_code = int(getattr(resp, "status_code", 0))
        if status_code == 429:
            raise ExternalApiDefiniteError(
                f"RunPod API レート制限 (429): {str(getattr(resp, 'text', ''))[:300]}",
                retryable=True,
            )
        if 400 <= status_code < 500:
            raise ExternalApiDefiniteError(
                f"RunPod API リクエスト拒否 (HTTP {status_code}): {str(getattr(resp, 'text', ''))[:300]}",
                retryable=False,
            )
        if status_code >= 500:
            raise ExternalApiUncertainError(
                f"RunPod API サーバー応答エラー (HTTP {status_code}) のため送信結果不明です（再送禁止）"
            )

        try:
            data = resp.json()
        except Exception as exc:
            raise ExternalApiUncertainError(f"RunPod /run 応答の JSON 解析に失敗しました: {exc}") from exc

        remote_id = str((data or {}).get("id") or "").strip()
        if not remote_id:
            raise ExternalApiUncertainError("RunPod /run 応答にジョブ id が含まれていません")

        remote_status = str((data or {}).get("status") or "IN_QUEUE").upper()
        if remote_status in ("FAILED", "CANCELLED"):
            return ExternalDispatchResponse(
                request_id=remote_id,
                status="FAILED",
                error=str(data.get("error") or f"RunPod status={remote_status}"),
            )
        return ExternalDispatchResponse(
            request_id=remote_id,
            status="SUBMITTED",
            output={"openai_route": route, "idempotency_key": idempotency_key},
        )

    def poll_request(self, request_id: str) -> ExternalDispatchResponse:
        self._assert_allowed()
        url = f"{self.api_base}/status/{request_id}"
        try:
            resp = self._http.request(
                "GET",
                url,
                headers=self._headers(),
                timeout=self.timeout_seconds,
            )
        except Exception as exc:
            raise ExternalApiUncertainError(
                f"RunPod /status/{request_id} 照会中に通信エラーが発生しました: {exc}"
            ) from exc

        status_code = int(getattr(resp, "status_code", 0))
        if status_code in (400, 401, 403, 404):
            raise ExternalApiDefiniteError(
                f"RunPod /status/{request_id} エラー (HTTP {status_code}): {str(getattr(resp, 'text', ''))[:300]}",
                retryable=False,
            )
        if status_code >= 500 or status_code == 429:
            # Keep polling (transient status query error does NOT resubmit)
            return ExternalDispatchResponse(request_id=request_id, status="SUBMITTED")

        try:
            st = resp.json()
        except Exception as exc:
            raise ExternalApiUncertainError(f"RunPod /status/{request_id} 応答の JSON 解析失敗: {exc}") from exc

        remote_status = str((st or {}).get("status") or "").upper()
        if remote_status in ("IN_QUEUE", "IN_PROGRESS", "QUEUED", "RUNNING", ""):
            return ExternalDispatchResponse(request_id=request_id, status="SUBMITTED")
        if remote_status in ("FAILED", "CANCELLED", "TIMED_OUT"):
            return ExternalDispatchResponse(
                request_id=request_id,
                status="FAILED",
                error=str(st.get("error") or f"RunPod job {request_id} ended with {remote_status}"),
            )
        if remote_status != "COMPLETED":
            return ExternalDispatchResponse(request_id=request_id, status="SUBMITTED")

        b64_raw = _extract_runpod_image_b64(st, request_id)
        try:
            raw_bytes = base64.b64decode(b64_raw)
        except Exception as exc:
            raise ExternalApiDefiniteError(f"RunPod 画像 base64 デコード失敗: {exc}", retryable=False) from exc

        final_bytes, raw_chroma, out_size = enforce_grayscale_png(
            raw_bytes,
            apply_guard=self.apply_grayscale_guard,
        )
        return ExternalDispatchResponse(
            request_id=request_id,
            status="COMPLETED",
            output={
                "request_id": request_id,
                "image_b64": base64.b64encode(final_bytes).decode("ascii"),
                "adapter": "runpod_qwen_edit",
                "model": self.model,
                "worker_id": st.get("workerId"),
                "delay_time_ms": st.get("delayTime"),
                "execution_time_ms": st.get("executionTime"),
                "raw_max_rgb_chroma_before_grayscale_guard": raw_chroma,
                "grayscale_guard_applied": self.apply_grayscale_guard,
                "output_size": list(out_size),
            },
        )
