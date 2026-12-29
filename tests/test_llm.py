from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from labellens.llm import (
    DailyRateLimitError,
    LLMClient,
    LLMConfig,
    LLMError,
    RateLimitExceededError,
    compute_cache_key,
    load_llm_config,
)


@dataclass
class _CallRecord:
    kwargs: dict[str, Any]


class _FakeCompletions:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[_CallRecord] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(_CallRecord(kwargs=kwargs))
        return self._handler(len(self.calls), kwargs)


class _FakeSDKClient:
    def __init__(self, handler):
        self.completions = _FakeCompletions(handler)
        self.chat = SimpleNamespace(completions=self.completions)


def _fake_completion(
    content: str = "OK",
    *,
    prompt_tokens: int = 12,
    completion_tokens: int = 4,
    model: str = "openai/gpt-oss-120b",
    finish_reason: str = "stop",
    reasoning: str | None = None,
) -> Any:
    return SimpleNamespace(
        model=model,
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, reasoning=reasoning),
                finish_reason=finish_reason,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def _make_rate_limit_error(
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> openai.RateLimitError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, request=request, headers=headers or {})
    return openai.RateLimitError(
        message, response=response, body={"error": {"message": message}}
    )


def _make_status_error(status_code: int, message: str) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(status_code, request=request)
    return openai.APIStatusError(message, response=response, body=None)


def _cfg(cache_dir: Path, *, max_retries: int = 3) -> LLMConfig:
    return LLMConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        env_file=".env",
        model="openai/gpt-oss-120b",
        reasoning_effort="low",
        temperature=0.0,
        max_tokens=128,
        timeout_seconds=30.0,
        cache_dir=str(cache_dir),
        max_retries=max_retries,
        retry_backoff_seconds=1.5,
        max_retry_wait_seconds=10.0,
    )


def test_load_repo_llm_config():
    cfg = load_llm_config(Path("configs/llm.yaml"))
    assert cfg.provider == "groq"
    assert cfg.base_url == "https://api.groq.com/openai/v1"
    assert cfg.model == "openai/gpt-oss-120b"
    assert cfg.reasoning_effort == "low"
    assert cfg.cache_dir == ".cache/llm"


def test_cache_hit_skips_sdk_and_preserves_tokens_without_api_key(tmp_path: Path):
    secret = "gsk_super_secret_test_key"
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: _fake_completion(
            "Metformin causes lactic acidosis rarely.",
            prompt_tokens=21,
            completion_tokens=7,
        )
    )
    client = LLMClient(
        _cfg(tmp_path / "cache"),
        api_key=secret,
        sdk_client=sdk,
        sleep_fn=lambda _: None,
    )
    messages = [{"role": "user", "content": "Say ok."}]

    first = client.chat(messages)
    second = client.chat(messages)

    assert len(sdk.completions.calls) == 1
    assert sdk.completions.calls[0].kwargs["reasoning_effort"] == "low"
    assert first.cached is False
    assert second.cached is True
    assert first.content == second.content
    assert first.prompt_tokens == second.prompt_tokens == 21
    assert first.completion_tokens == second.completion_tokens == 7
    assert first.total_tokens == second.total_tokens == 28
    assert first.cache_key == second.cache_key
    assert first.latency_seconds >= 0.0
    assert second.latency_seconds >= 0.0

    # API key must never appear anywhere in the disk cache.
    cache_files = list((tmp_path / "cache").glob("*.json"))
    assert len(cache_files) == 1
    assert secret not in cache_files[0].read_text(encoding="utf-8")


def test_cache_key_changes_with_provider_model_messages_or_params():
    base = compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "hi"}],
        params={"temperature": 0.0, "max_tokens": 128, "reasoning_effort": "low"},
    )
    assert base != compute_cache_key(
        provider="openai",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "hi"}],
        params={"temperature": 0.0, "max_tokens": 128, "reasoning_effort": "low"},
    )
    assert base != compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="other-model",
        messages=[{"role": "user", "content": "hi"}],
        params={"temperature": 0.0, "max_tokens": 128, "reasoning_effort": "low"},
    )
    assert base != compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "bye"}],
        params={"temperature": 0.0, "max_tokens": 128, "reasoning_effort": "low"},
    )
    assert base != compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "hi"}],
        params={"temperature": 0.0, "max_tokens": 128, "reasoning_effort": "medium"},
    )


def test_errors_are_never_cached_and_secret_is_redacted(tmp_path: Path):
    secret = "gsk_leak_guard_key"
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: (_ for _ in ()).throw(
            _make_status_error(500, f"server error with {secret}")
        )
    )
    client = LLMClient(
        _cfg(tmp_path / "cache"),
        api_key=secret,
        sdk_client=sdk,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        client.chat([{"role": "user", "content": "fail"}])

    assert secret not in str(exc_info.value)
    assert not (tmp_path / "cache").exists() or not list(
        (tmp_path / "cache").glob("*.json")
    )


def test_retries_transient_429_using_retry_after_and_backoff(tmp_path: Path):
    waits: list[float] = []

    def handler(attempt: int, kwargs: dict[str, Any]) -> Any:
        if attempt == 1:
            raise _make_rate_limit_error(
                "Rate limit reached on RPM", headers={"retry-after": "3"}
            )
        if attempt == 2:
            raise _make_rate_limit_error("Rate limit reached on TPM")
        return _fake_completion("Recovered")

    sdk = _FakeSDKClient(handler)
    client = LLMClient(
        _cfg(tmp_path / "cache", max_retries=3),
        api_key="test-key",
        sdk_client=sdk,
        sleep_fn=waits.append,
    )
    resp = client.chat([{"role": "user", "content": "retry"}])

    assert resp.content == "Recovered"
    assert resp.cached is False
    assert len(sdk.completions.calls) == 3
    assert waits == [3.0, 3.0]


def test_exhausting_429_retries_raises_rate_limit_exceeded_without_caching(
    tmp_path: Path,
):
    waits: list[float] = []
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: (_ for _ in ()).throw(
            _make_rate_limit_error("Too many requests per minute")
        )
    )
    client = LLMClient(
        _cfg(tmp_path / "cache", max_retries=2),
        api_key="test-key",
        sdk_client=sdk,
        sleep_fn=waits.append,
    )

    with pytest.raises(RateLimitExceededError):
        client.chat([{"role": "user", "content": "busy"}])

    assert len(sdk.completions.calls) == 3
    assert waits == [1.5, 3.0]
    assert not list((tmp_path / "cache").glob("*.json"))


def test_daily_limit_stops_immediately_without_retrying(tmp_path: Path):
    waits: list[float] = []
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: (_ for _ in ()).throw(
            _make_rate_limit_error(
                "Rate limit reached for model on tokens per day (TPD): Limit 200000"
            )
        )
    )
    client = LLMClient(
        _cfg(tmp_path / "cache", max_retries=4),
        api_key="test-key",
        sdk_client=sdk,
        sleep_fn=waits.append,
    )

    with pytest.raises(DailyRateLimitError, match="Daily rate limit reached"):
        client.chat([{"role": "user", "content": "daily"}])

    assert len(sdk.completions.calls) == 1
    assert waits == []
    assert not list((tmp_path / "cache").glob("*.json"))


def test_missing_api_key_raises_clear_error(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    missing_env = tmp_path / ".env"
    client = LLMClient(_cfg(tmp_path / "cache"), env_path=missing_env)

    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        client.chat([{"role": "user", "content": "hello"}])


def test_rejects_and_does_not_cache_length_truncated_completion(tmp_path: Path):
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: _fake_completion(
            "Truncated partial reply", finish_reason="length"
        )
    )
    cache_dir = tmp_path / "cache"
    client = LLMClient(_cfg(cache_dir), api_key="test-key", sdk_client=sdk)

    with pytest.raises(LLMError, match="length"):
        client.chat([{"role": "user", "content": "explain"}])

    assert not list(cache_dir.glob("*.json"))


def test_cached_length_truncated_entry_is_rejected_and_refetched(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    calls = 0

    def handler(attempt: int, kwargs: dict[str, Any]) -> Any:
        nonlocal calls
        calls += 1
        return _fake_completion("Complete reply", finish_reason="stop")

    sdk = _FakeSDKClient(handler)
    client = LLMClient(_cfg(cache_dir), api_key="test-key", sdk_client=sdk)
    messages = [{"role": "user", "content": "question"}]
    key = compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=messages,
        params={
            "temperature": 0.0,
            "max_tokens": 128,
            "reasoning_effort": "low",
        },
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{key}.json").write_text(
        '{"provider":"groq","model":"openai/gpt-oss-120b","content":"bad",'
        '"finish_reason":"length","prompt_tokens":5,"completion_tokens":128,"total_tokens":133}',
        encoding="utf-8",
    )

    resp = client.chat(messages)
    assert resp.content == "Complete reply"
    assert resp.cached is False
    assert calls == 1


def test_cache_omits_messages_and_reasoning_and_loads_existing_entries(
    tmp_path: Path,
):
    cache_dir = tmp_path / "cache"
    personal_detail = "Jordan-4419 taking metformin at 918 Elmwood Ave"
    reasoning_text = f"Internal thinking about {personal_detail}"
    sdk = _FakeSDKClient(
        lambda attempt, kwargs: _fake_completion(
            "Metformin warnings [c1].",
            reasoning=reasoning_text,
            prompt_tokens=30,
            completion_tokens=10,
        )
    )
    client = LLMClient(_cfg(cache_dir), api_key="test-key", sdk_client=sdk)
    messages = [{"role": "user", "content": f"Question from {personal_detail}"}]

    expected_key = compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=messages,
        params={
            "temperature": 0.0,
            "max_tokens": 128,
            "reasoning_effort": "low",
        },
    )

    first = client.chat(messages)
    assert first.cache_key == expected_key
    assert first.reasoning == reasoning_text

    raw_text = (cache_dir / f"{expected_key}.json").read_text(encoding="utf-8")
    stored = json.loads(raw_text)
    assert "messages" not in stored
    assert "reasoning" not in stored
    assert personal_detail not in raw_text
    assert "Elmwood" not in raw_text

    second = client.chat(messages)
    assert second.cached is True
    assert second.content == "Metformin warnings [c1]."
    assert second.reasoning is None
    assert len(sdk.completions.calls) == 1

    # Legacy cache entries containing "messages" and "reasoning" still load cleanly.
    legacy_messages = [{"role": "user", "content": "Legacy question"}]
    legacy_key = compute_cache_key(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-120b",
        messages=legacy_messages,
        params={
            "temperature": 0.0,
            "max_tokens": 128,
            "reasoning_effort": "low",
        },
    )
    (cache_dir / f"{legacy_key}.json").write_text(
        json.dumps(
            {
                "cache_key": legacy_key,
                "provider": "groq",
                "base_url": "https://api.groq.com/openai/v1",
                "model": "openai/gpt-oss-120b",
                "messages": legacy_messages,
                "content": "Legacy reply",
                "reasoning": "Legacy reasoning trace",
                "finish_reason": "stop",
                "prompt_tokens": 14,
                "completion_tokens": 6,
                "total_tokens": 20,
            }
        ),
        encoding="utf-8",
    )
    legacy_resp = client.chat(legacy_messages)
    assert legacy_resp.cached is True
    assert legacy_resp.content == "Legacy reply"
    assert legacy_resp.reasoning == "Legacy reasoning trace"
    assert len(sdk.completions.calls) == 1


def test_rate_limit_retry_excludes_sleep_wait_from_latency_and_records_wait(
    tmp_path: Path,
):
    import time as time_mod

    waits: list[float] = []

    def handler(attempt: int, kwargs: dict[str, Any]) -> Any:
        if attempt == 1:
            raise _make_rate_limit_error(
                "Rate limit reached on RPM", headers={"retry-after": "0.15"}
            )
        return _fake_completion("OK")

    def real_sleep(sec: float) -> None:
        waits.append(sec)
        time_mod.sleep(sec)

    client = LLMClient(
        _cfg(tmp_path / "cache", max_retries=2),
        api_key="test-key",
        sdk_client=_FakeSDKClient(handler),
        sleep_fn=real_sleep,
    )
    resp = client.chat([{"role": "user", "content": "wait test"}])
    assert waits == [0.15]
    assert resp.rate_limit_wait_seconds >= 0.12
    assert resp.latency_seconds < 0.10
