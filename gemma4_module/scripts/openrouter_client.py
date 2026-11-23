"""Guarded OpenRouter API client enforcing security, provider, precision, and budget policies.

Key guarantees:
- API keys are read strictly from the configured environment variable name (never persisted).
- Live API calls require an explicit dual gate (--allow-live-api AND GEMMA4_ALLOW_LIVE_API=1).
- Never silently falls back to mock on failure or missing credentials.
- Enforces provider pinning (allow_fallbacks=False), data_collection='deny', ZDR, and
  quantization capability verification (BF16/FP8) before sending any request.
- Enforces per-run call limits, cost ceiling, request timeout, and bounded retries.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.request


MODULE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY_PATH = MODULE_ROOT / "config" / "openrouter_policy.json"


class OpenRouterPolicyError(RuntimeError):
    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code


class LiveApiNotAuthorizedError(OpenRouterPolicyError):
    def __init__(self, message: str):
        super().__init__("ERR_LIVE_API_DENIED", message)


class ProviderCapabilityError(OpenRouterPolicyError):
    def __init__(self, message: str):
        super().__init__("ERR_PROVIDER_POLICY_VIOLATION", message)


class BudgetExceededError(OpenRouterPolicyError):
    def __init__(self, message: str):
        super().__init__("ERR_BUDGET_EXCEEDED", message)


class OpenRouterRequestError(OpenRouterPolicyError):
    def __init__(self, error_code: str, message: str, *, status_code: Optional[int] = None):
        super().__init__(error_code, message)
        self.status_code = status_code


@dataclass
class TokenUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

    def to_dict(self) -> Dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class OpenRouterResponse:
    content: str
    finish_reason: Optional[str]
    model: str
    provider: str
    token_usage: TokenUsage
    estimated_cost_usd: float


def load_policy(policy_path: Path = DEFAULT_POLICY_PATH) -> Dict[str, Any]:
    return json.loads(policy_path.read_text(encoding="utf-8"))


def estimate_cost_usd(usage: TokenUsage, pricing_per_1m: Dict[str, float]) -> float:
    prompt_cost = (usage.prompt_tokens / 1_000_000.0) * float(pricing_per_1m.get("prompt", 0.0))
    completion_cost = (usage.completion_tokens / 1_000_000.0) * float(pricing_per_1m.get("completion", 0.0))
    return round(prompt_cost + completion_cost, 6)


def verify_live_api_gate(
    policy: Dict[str, Any],
    *,
    allow_live_api_flag: bool,
    env: Optional[Dict[str, str]] = None,
) -> None:
    """Require explicit CLI flag AND environment variable for any live OpenRouter API call."""
    env_map = env if env is not None else os.environ
    gate = policy["live_api_gate"]
    env_var = gate["require_env_var"]
    expected_val = str(gate["require_env_value"])

    if not allow_live_api_flag:
        raise LiveApiNotAuthorizedError(
            f"Live API execution blocked: pass {gate['require_cli_flag']} explicitly. "
            "No silent fallback to mock is permitted."
        )
    if str(env_map.get(env_var, "")) != expected_val:
        raise LiveApiNotAuthorizedError(
            f"Live API execution blocked: environment variable {env_var}={expected_val} is required."
        )


def validate_provider_requirements(
    policy: Dict[str, Any],
    *,
    provider: str,
    required_quantization: str,
    provider_capabilities_override: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Verify provider supports quantization, data retention, and no-fallback constraints."""
    routing = policy["provider_routing"]
    if routing.get("allow_fallbacks", True) is not False:
        raise ProviderCapabilityError("Policy violation: provider_routing.allow_fallbacks must be false.")
    if routing.get("data_collection") != "deny":
        raise ProviderCapabilityError("Policy violation: provider_routing.data_collection must be 'deny'.")

    caps_table = (
        provider_capabilities_override
        if provider_capabilities_override is not None
        else routing.get("known_provider_capabilities", {})
    )
    caps = caps_table.get(provider)
    if caps is None:
        raise ProviderCapabilityError(
            f"Provider '{provider}' is not verified in provider capability registry. Refusing unverified routing."
        )

    supported_quants = caps.get("supported_quantizations", [])
    if required_quantization not in supported_quants:
        raise ProviderCapabilityError(
            f"Provider '{provider}' does not support required quantization '{required_quantization}' "
            f"(supported={supported_quants})."
        )

    if routing.get("zdr", False) and not caps.get("supports_zdr", False):
        raise ProviderCapabilityError(
            f"Provider '{provider}' does not support Zero Data Retention (ZDR), required by policy."
        )

    if not caps.get("supports_data_collection_deny", False):
        raise ProviderCapabilityError(
            f"Provider '{provider}' does not honor data_collection='deny'."
        )

    return {
        "order": [provider],
        "allow_fallbacks": False,
        "require_parameters": True,
        "data_collection": "deny",
        "zdr": bool(routing.get("zdr", True)),
        "quantizations": [required_quantization],
    }


def _default_http_transport(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout_seconds: float,
) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body)
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            parsed = json.loads(body_text) if body_text else {"error": {"message": str(exc)}}
        except json.JSONDecodeError:
            parsed = {"error": {"message": body_text[:200]}}
        return exc.code, parsed
    except TimeoutError as exc:
        raise OpenRouterRequestError("ERR_API_TIMEOUT", f"OpenRouter request timed out after {timeout_seconds}s") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise OpenRouterRequestError(
                "ERR_API_TIMEOUT", f"OpenRouter request timed out after {timeout_seconds}s"
            ) from exc
        raise OpenRouterRequestError("ERR_API_NETWORK", f"OpenRouter network error: {exc.reason}") from exc


class GuardedOpenRouterClient:
    """Bounded, policy-enforcing OpenRouter chat completions client."""

    def __init__(
        self,
        policy: Optional[Dict[str, Any]] = None,
        *,
        allow_live_api_flag: bool = False,
        env: Optional[Dict[str, str]] = None,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Tuple[int, Dict[str, Any]]]] = None,
        provider_capabilities_override: Optional[Dict[str, Dict[str, Any]]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.policy = policy if policy is not None else load_policy()
        self.allow_live_api_flag = allow_live_api_flag
        self.env = env if env is not None else dict(os.environ)
        self.transport = transport or _default_http_transport
        self.provider_capabilities_override = provider_capabilities_override
        self.sleep_fn = sleep_fn

        self.calls_made = 0
        self.total_estimated_cost_usd = 0.0

    def _get_api_key(self) -> str:
        key_env = self.policy["api_key_env"]
        key = self.env.get(key_env, "").strip()
        if not key:
            raise OpenRouterRequestError(
                "ERR_API_KEY_MISSING",
                f"Required API key environment variable '{key_env}' is not set.",
            )
        return key

    def _check_budget_before_call(self, estimated_worst_case_usd: float) -> None:
        limits = self.policy["limits"]
        max_calls = int(limits["max_calls_per_run"])
        max_cost = float(limits["max_estimated_cost_usd"])

        if self.calls_made >= max_calls:
            raise BudgetExceededError(
                f"Call limit reached ({self.calls_made}/{max_calls}). Refusing further API requests."
            )
        if self.total_estimated_cost_usd + estimated_worst_case_usd > max_cost:
            raise BudgetExceededError(
                f"Estimated cost would exceed limit (${self.total_estimated_cost_usd + estimated_worst_case_usd:.4f} "
                f"> ${max_cost:.4f})."
            )

    def chat_completion(
        self,
        *,
        model_spec: Dict[str, Any],
        messages: List[Dict[str, Any]],
        response_format_json: bool = True,
    ) -> OpenRouterResponse:
        """Execute one guarded OpenRouter chat completion call."""
        verify_live_api_gate(self.policy, allow_live_api_flag=self.allow_live_api_flag, env=self.env)
        api_key = self._get_api_key()

        provider = model_spec["provider"]
        required_quant = model_spec["required_quantization"]
        provider_obj = validate_provider_requirements(
            self.policy,
            provider=provider,
            required_quantization=required_quant,
            provider_capabilities_override=self.provider_capabilities_override,
        )

        # Conservative pre-flight cost estimate based on max_tokens
        pricing = model_spec.get("pricing_usd_per_1m_tokens", {"prompt": 0.0, "completion": 0.0})
        approx_prompt_tokens = max(256, len(json.dumps(messages, ensure_ascii=False)) // 3)
        approx_completion_tokens = int(model_spec.get("max_tokens", 1024))
        preflight_cost = estimate_cost_usd(
            TokenUsage(approx_prompt_tokens, approx_completion_tokens, approx_prompt_tokens + approx_completion_tokens),
            pricing,
        )
        self._check_budget_before_call(preflight_cost)

        payload: Dict[str, Any] = {
            "model": model_spec["model_id"],
            "messages": messages,
            "temperature": model_spec.get("temperature", 0.0),
            "max_tokens": int(model_spec.get("max_tokens", 1536)),
            "provider": provider_obj,
        }
        if isinstance(model_spec.get("reasoning"), dict):
            payload["reasoning"] = dict(model_spec["reasoning"])
        if response_format_json:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "MangaGitFlow-Gemma4-QA",
        }

        url = self.policy["api_base_url"].rstrip("/") + "/chat/completions"
        limits = self.policy["limits"]
        timeout_seconds = float(limits["timeout_seconds"])
        max_retries = int(limits["max_retries"])
        retryable_statuses = set(limits.get("retryable_http_statuses", [429, 502, 503, 504]))
        backoff = float(limits.get("retry_backoff_seconds", 2.0))

        attempt = 0
        while True:
            self.calls_made += 1
            status_code, body = self.transport(url, headers, payload, timeout_seconds)
            if 200 <= status_code < 300:
                break

            err_msg = str(body.get("error", {}).get("message", f"HTTP {status_code}"))
            if status_code in retryable_statuses and attempt < max_retries and self.calls_made < int(limits["max_calls_per_run"]):
                attempt += 1
                self.sleep_fn(backoff * attempt)
                continue

            code = "ERR_API_RATE_LIMITED" if status_code == 429 else "ERR_API_HTTP_ERROR"
            raise OpenRouterRequestError(code, f"OpenRouter API failed (HTTP {status_code}): {err_msg}", status_code=status_code)

        choices = body.get("choices") or []
        if not choices:
            raise OpenRouterRequestError("ERR_API_EMPTY_CHOICES", "OpenRouter returned no choices.")

        message = choices[0].get("message") or {}
        raw_content = message.get("content")
        content = raw_content if isinstance(raw_content, str) else ""
        finish_reason = choices[0].get("finish_reason")
        usage_raw = body.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
            completion_tokens=int(usage_raw.get("completion_tokens", 0)),
            total_tokens=int(usage_raw.get("total_tokens", 0)),
        )
        actual_cost = estimate_cost_usd(usage, pricing)
        self.total_estimated_cost_usd = round(self.total_estimated_cost_usd + actual_cost, 6)

        if self.total_estimated_cost_usd > float(limits["max_estimated_cost_usd"]):
            raise BudgetExceededError(
                f"Cumulative API cost (${self.total_estimated_cost_usd:.4f}) exceeded budget "
                f"(${float(limits['max_estimated_cost_usd']):.4f})."
            )

        return OpenRouterResponse(
            content=content,
            finish_reason=finish_reason,
            model=str(body.get("model") or model_spec["model_id"]),
            provider=str(body.get("provider") or provider),
            token_usage=usage,
            estimated_cost_usd=actual_cost,
        )
