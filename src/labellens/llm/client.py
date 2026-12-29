from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import openai
import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.ingest.config import load_env_file

_DAILY_LIMIT_MARKERS = (
    "per day",
    "tokens per day",
    "requests per day",
    "(tpd)",
    "(rpd)",
    "daily limit",
    "daily quota",
)
_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h)")


class LLMError(RuntimeError):
    """Base error raised by the LabelLens LLM client."""


class DailyRateLimitError(LLMError):
    """Raised when the provider's daily request or token quota is exhausted."""


class RateLimitExceededError(LLMError):
    """Raised when transient 429 retries are exhausted."""


class _CompletionsResourceProtocol(Protocol):
    def create(self, **kwargs: Any) -> Any: ...


class _ChatResourceProtocol(Protocol):
    @property
    def completions(self) -> _CompletionsResourceProtocol: ...


class OpenAIClientProtocol(Protocol):
    @property
    def chat(self) -> _ChatResourceProtocol: ...


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    api_key_env: str
    env_file: str
    model: str
    reasoning_effort: str
    temperature: float
    max_tokens: int
    timeout_seconds: float
    cache_dir: str
    max_retries: int
    retry_backoff_seconds: float
    max_retry_wait_seconds: float


class LLMResponse(BaseModel):
    """Structured response returned by LLMClient for every completion call."""

    model_config = ConfigDict(frozen=True)

    content: str
    model: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    latency_seconds: float = Field(ge=0.0)
    rate_limit_wait_seconds: float = Field(default=0.0, ge=0.0)
    cached: bool
    cache_key: str = Field(min_length=1)
    finish_reason: str | None = None
    reasoning: str | None = None


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Missing or invalid integer '{key}' in {context}")
    return value


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def load_llm_config(path: Path) -> LLMConfig:
    """Load LLM provider, model, retry, and cache settings from YAML."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("llm"), "llm")

    max_tokens = _require_int(cfg, "max_tokens", "llm")
    max_retries = _require_int(cfg, "max_retries", "llm")
    temperature = _require_float(cfg, "temperature", "llm")
    timeout_seconds = _require_float(cfg, "timeout_seconds", "llm")
    retry_backoff_seconds = _require_float(cfg, "retry_backoff_seconds", "llm")
    max_retry_wait_seconds = _require_float(cfg, "max_retry_wait_seconds", "llm")

    if max_tokens < 1:
        raise ValueError("llm.max_tokens must be >= 1")
    if max_retries < 0:
        raise ValueError("llm.max_retries must be >= 0")
    if timeout_seconds <= 0:
        raise ValueError("llm.timeout_seconds must be > 0")
    if retry_backoff_seconds < 0:
        raise ValueError("llm.retry_backoff_seconds must be >= 0")
    if max_retry_wait_seconds < 0:
        raise ValueError("llm.max_retry_wait_seconds must be >= 0")

    return LLMConfig(
        provider=_require_str(cfg, "provider", "llm"),
        base_url=_require_str(cfg, "base_url", "llm"),
        api_key_env=_require_str(cfg, "api_key_env", "llm"),
        env_file=_require_str(cfg, "env_file", "llm"),
        model=_require_str(cfg, "model", "llm"),
        reasoning_effort=_require_str(cfg, "reasoning_effort", "llm"),
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        cache_dir=_require_str(cfg, "cache_dir", "llm"),
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        max_retry_wait_seconds=max_retry_wait_seconds,
    )


def _redact_secret(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def read_api_key(config: LLMConfig, env_path: Path | None = None) -> str:
    """Load the provider API key from .env or environment; never log or store it."""
    dotenv_path = env_path if env_path is not None else Path(config.env_file)
    dotenv_values = load_env_file(dotenv_path)
    value = dotenv_values.get(config.api_key_env) or os.environ.get(config.api_key_env)
    if value is None or not value.strip():
        raise LLMError(f"Missing {config.api_key_env} in {dotenv_path} or environment.")
    return value.strip()


def compute_cache_key(
    *,
    provider: str,
    base_url: str,
    model: str,
    messages: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
) -> str:
    """Return a deterministic SHA-256 cache key excluding any API key."""
    payload = {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "messages": [dict(m) for m in messages],
        "params": dict(params),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_duration_seconds(raw_value: str) -> float | None:
    stripped = raw_value.strip().lower()
    try:
        return float(stripped)
    except ValueError:
        pass
    matches = _DURATION_PART_RE.findall(stripped)
    if not matches:
        return None
    total = 0.0
    for amount_str, unit in matches:
        amount = float(amount_str)
        if unit == "ms":
            total += amount / 1000.0
        elif unit == "s":
            total += amount
        elif unit == "m":
            total += amount * 60.0
        elif unit == "h":
            total += amount * 3600.0
    return total


def _extract_headers(exc: BaseException) -> dict[str, str]:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def is_daily_rate_limit(exc: BaseException) -> bool:
    """Detect daily quota exhaustion (TPD / RPD) from error text or headers."""
    message = str(exc).lower()
    if any(marker in message for marker in _DAILY_LIMIT_MARKERS):
        return True
    headers = _extract_headers(exc)
    if headers.get("x-ratelimit-remaining-requests") == "0":
        reset = _parse_duration_seconds(headers.get("x-ratelimit-reset-requests", ""))
        if reset is not None and reset > 120.0:
            return True
    return False


def _retry_wait_seconds(exc: BaseException, attempt: int, config: LLMConfig) -> float:
    headers = _extract_headers(exc)
    for header_name in (
        "retry-after",
        "x-ratelimit-reset-requests",
        "x-ratelimit-reset-tokens",
    ):
        raw_val = headers.get(header_name)
        if raw_val:
            parsed = _parse_duration_seconds(raw_val)
            if parsed is not None and parsed > 0:
                return min(parsed, config.max_retry_wait_seconds)
    wait = config.retry_backoff_seconds * (2**attempt)
    return min(wait, config.max_retry_wait_seconds)


def _is_rate_limit_error(exc: BaseException) -> bool:
    return isinstance(exc, openai.RateLimitError) or (
        isinstance(exc, openai.APIStatusError)
        and getattr(exc, "status_code", None) == 429
    )


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


class LLMClient:
    """Single disk-cached OpenAI-compatible client for LabelLens."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        api_key: str | None = None,
        env_path: Path | None = None,
        sdk_client: OpenAIClientProtocol | None = None,
        cache_dir_override: Path | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._sleep_fn = sleep_fn
        self._cache_dir = (
            cache_dir_override
            if cache_dir_override is not None
            else Path(config.cache_dir)
        )
        self._api_key = api_key
        self._env_path = env_path
        self._sdk_client = sdk_client

    def _get_api_key(self) -> str:
        if self._api_key is not None:
            return self._api_key
        self._api_key = read_api_key(self.config, env_path=self._env_path)
        return self._api_key

    def _get_sdk_client(self) -> OpenAIClientProtocol:
        if self._sdk_client is not None:
            return self._sdk_client
        key = self._get_api_key()
        self._sdk_client = openai.OpenAI(
            api_key=key,
            base_url=self.config.base_url,
            timeout=self.config.timeout_seconds,
            max_retries=0,
        )
        return self._sdk_client

    def _cache_path(self, cache_key: str) -> Path:
        return self._cache_dir / f"{cache_key}.json"

    def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        **extra_params: Any,
    ) -> LLMResponse:
        """Send a chat completion request, using disk cache on exact match."""
        if not messages:
            raise ValueError("messages must not be empty")

        resolved_model = model or self.config.model
        request_params: dict[str, Any] = {
            "temperature": (
                self.config.temperature if temperature is None else temperature
            ),
            "max_tokens": (
                self.config.max_tokens if max_tokens is None else max_tokens
            ),
            "reasoning_effort": (
                self.config.reasoning_effort
                if reasoning_effort is None
                else reasoning_effort
            ),
            **extra_params,
        }
        normalized_messages = [dict(m) for m in messages]
        cache_key = compute_cache_key(
            provider=self.config.provider,
            base_url=self.config.base_url,
            model=resolved_model,
            messages=normalized_messages,
            params=request_params,
        )

        cache_path = self._cache_path(cache_key)
        started = time.perf_counter()
        if cache_path.is_file():
            cached_data = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached_data.get("finish_reason") != "length":
                elapsed = round(time.perf_counter() - started, 6)
                return LLMResponse(
                    content=cached_data["content"],
                    model=cached_data["model"],
                    provider=cached_data["provider"],
                    prompt_tokens=int(cached_data["prompt_tokens"]),
                    completion_tokens=int(cached_data["completion_tokens"]),
                    total_tokens=int(cached_data["total_tokens"]),
                    latency_seconds=elapsed,
                    cached=True,
                    cache_key=cache_key,
                    finish_reason=cached_data.get("finish_reason"),
                    reasoning=cached_data.get("reasoning"),
                )
            cache_path.unlink(missing_ok=True)

        sdk_client = self._get_sdk_client()
        completion: Any = None
        last_rate_err: BaseException | None = None
        requested_wait_seconds = 0.0
        slept_wall_seconds = 0.0

        for attempt in range(self.config.max_retries + 1):
            try:
                completion = sdk_client.chat.completions.create(
                    model=resolved_model,
                    messages=normalized_messages,
                    **request_params,
                )
                break
            except (openai.APIError, TimeoutError, OSError) as exc:
                safe_msg = _redact_secret(str(exc), self._api_key)
                if _is_rate_limit_error(exc):
                    if is_daily_rate_limit(exc):
                        raise DailyRateLimitError(
                            f"Daily rate limit reached for {self.config.provider} "
                            f"({resolved_model}): {safe_msg}"
                        ) from None
                    last_rate_err = exc
                    if attempt < self.config.max_retries:
                        wait = _retry_wait_seconds(exc, attempt, self.config)
                        if wait > 0:
                            sleep_started = time.perf_counter()
                            self._sleep_fn(wait)
                            slept_wall_seconds += max(
                                0.0, time.perf_counter() - sleep_started
                            )
                            requested_wait_seconds += wait
                        continue
                    raise RateLimitExceededError(
                        f"Rate limit (429) persisted after "
                        f"{self.config.max_retries + 1} attempts: {safe_msg}"
                    ) from None
                raise LLMError(
                    f"LLM request failed ({self.config.provider}/{resolved_model}): "
                    f"{safe_msg}"
                ) from None

        if completion is None:
            safe_msg = _redact_secret(
                str(last_rate_err or "unknown error"), self._api_key
            )
            raise RateLimitExceededError(safe_msg)

        total_elapsed = max(0.0, time.perf_counter() - started)
        elapsed = round(max(0.0, total_elapsed - slept_wall_seconds), 6)
        recorded_wait = round(
            slept_wall_seconds
            if slept_wall_seconds >= requested_wait_seconds * 0.5
            else requested_wait_seconds,
            6,
        )
        choices = getattr(completion, "choices", None) or []
        if not choices:
            raise LLMError("LLM response contained no choices")
        first_choice = choices[0]
        message = first_choice.message
        content = getattr(message, "content", None) or ""
        reasoning = getattr(message, "reasoning", None)
        finish_reason = getattr(first_choice, "finish_reason", None)
        if finish_reason == "length":
            raise LLMError(
                f"LLM response truncated (finish_reason='length') for "
                f"{self.config.provider}/{resolved_model}; increase max_tokens"
            )

        usage = getattr(completion, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(
            getattr(usage, "total_tokens", prompt_tokens + completion_tokens)
            or (prompt_tokens + completion_tokens)
        )
        returned_model = str(getattr(completion, "model", None) or resolved_model)

        cache_record = {
            "cache_key": cache_key,
            "provider": self.config.provider,
            "base_url": self.config.base_url,
            "model": returned_model,
            "params": request_params,
            "content": content,
            "finish_reason": finish_reason,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "latency_seconds": elapsed,
            "cached_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        _atomic_write_json(cache_path, cache_record)

        return LLMResponse(
            content=content,
            model=returned_model,
            provider=self.config.provider,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_seconds=elapsed,
            rate_limit_wait_seconds=recorded_wait,
            cached=False,
            cache_key=cache_key,
            finish_reason=finish_reason,
            reasoning=reasoning,
        )
