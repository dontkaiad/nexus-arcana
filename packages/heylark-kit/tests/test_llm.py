from unittest.mock import AsyncMock, patch

import anthropic
import httpx
import pytest

from heylark_kit import llm


def _status_error(code: int, headers=None):
    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(code, request=request, headers=headers or {})
    cls = anthropic.RateLimitError if code == 429 else anthropic.APIStatusError
    return cls("x", response=response, body=None)


async def test_a_transient_error_is_retried_and_a_bad_request_is_not():
    calls = []

    @llm.retry_transient
    async def call(code):
        calls.append(code)
        raise _status_error(code)

    with patch.object(llm.asyncio, "sleep", AsyncMock()) as sleep:
        with pytest.raises(anthropic.APIStatusError):
            await call(500)
        assert len(calls) == llm.MAX_ATTEMPTS and sleep.await_count == llm.MAX_ATTEMPTS - 1
        calls.clear()
        with pytest.raises(anthropic.APIStatusError):
            await call(400)
        assert calls == [400]


async def test_retry_after_is_respected():
    @llm.retry_transient
    async def call():
        raise _status_error(429, {"retry-after": "7"})

    with patch.object(llm.asyncio, "sleep", AsyncMock()) as sleep:
        with pytest.raises(anthropic.RateLimitError):
            await call()
    assert sleep.await_args.args == (7.0,)


def test_new_generation_models_get_no_temperature():
    assert llm.apply_model_params({}, "claude-haiku-5-5", 0.2, "off") == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert llm.apply_model_params({}, "claude-old-1", 0.2, "off") == {"temperature": 0.2}


def test_the_system_prompt_is_cached_by_request():
    assert llm.cacheable_system("s", None) == "s"
    assert llm.cacheable_system("s", "1h")[0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
