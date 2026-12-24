"""The month's spending by llm_call_log and the one warning (#552)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text as sql

from core import llm_budget, llm_usage
from core.db import get_engine

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("LLM_MONTH_CAP_USD", raising=False)
    monkeypatch.delenv("LLM_MONTH_WARN_SHARE", raising=False)
    with get_engine().begin() as c:
        c.execute(sql("DELETE FROM llm_call_log"))
        c.execute(sql("DELETE FROM llm_budget_warnings"))
    yield
    with get_engine().begin() as c:
        c.execute(sql("DELETE FROM llm_call_log"))


def call(model: str, when: str, i: int = 0, o: int = 0, cw: int = 0, cr: int = 0, ttl=None):
    with get_engine().begin() as c:
        c.execute(sql("INSERT INTO llm_call_log (ts, label, model, in_tokens, cache_write_tokens, cache_read_tokens, "
                      "out_tokens, latency_ms, ok, cache_ttl) VALUES (:t, 'x', :m, :i, :cw, :cr, :o, 1, true, :ttl)"),
                  {"t": when, "m": model, "i": i, "o": o, "cw": cw, "cr": cr, "ttl": ttl})


def test_all_models_of_the_calendar_month_together():
    call("claude-haiku-4-5", "2026-12-01T00:00:01+00:00", i=1_000_000)          # $1
    call("claude-sonnet-5", "2026-12-20T10:00:00+00:00", o=100_000)             # $1
    call("claude-haiku-5-5", "2026-12-21T10:00:00+00:00", cw=1_000_000, ttl="1h")   # $0.20
    call("claude-haiku-4-5", "2026-11-30T23:59:59+00:00", i=9_000_000)          # last month
    assert llm_budget.month_spend(NOW) == pytest.approx(2.2)


def test_an_unknown_model_is_counted_as_the_dearest():
    call("claude-new-thing", "2026-12-20T10:00:00+00:00", i=1_000_000)
    assert llm_budget.month_spend(NOW) == pytest.approx(10.0)


def test_speech_is_by_the_minute_and_embeddings_by_the_token():
    call("whisper-1", "2026-12-20T10:00:00+00:00", i=600)                      # 10 minutes: $0.06
    call("voyage-4-lite", "2026-12-20T10:00:00+00:00", i=5_000_000)            # $0.10
    assert llm_budget.month_spend(NOW) == pytest.approx(0.16)


def test_cache_reads_and_the_newer_opus_are_priced_as_listed():
    from core.llm_prices import cost
    assert cost("claude-sonnet-5-6", 0, 0, 1_000_000, 0) == pytest.approx(0.10)
    assert cost("claude-sonnet-4-6", 0, 0, 1_000_000, 0) == pytest.approx(0.30)
    assert cost("claude-opus-5-6", 1_000_000, 0, 0, 0) == pytest.approx(4.0)


def logged():
    llm_usage._pool.submit(lambda: None).result()                              # the writes queued before are done
    with get_engine().connect() as c:
        return c.execute(sql("SELECT label, model, in_tokens, out_tokens FROM llm_call_log ORDER BY id")).all()


def test_an_embedding_call_is_logged_with_its_caller_and_no_text(monkeypatch):
    from core import rag
    monkeypatch.setenv("LLM_USAGE_LOG", "1")
    client = SimpleNamespace(embed=lambda texts, **kw: SimpleNamespace(embeddings=[[0.0]], total_tokens=42))
    monkeypatch.setattr(rag, "get_voyage_client", lambda: client)

    def remember():
        return rag._embed("Тучка не ест курицу")

    assert remember() == [[0.0]]
    (row,) = logged()
    assert (row.model, row.in_tokens, row.out_tokens) == ("voyage-4-lite", 42, 0)
    assert row.label.startswith("embed:") and row.label.endswith(".remember") and "Тучка" not in row.label


@pytest.mark.parametrize("status,rows", [(200, 1), (400, 0)])
async def test_only_a_transcription_that_happened_is_logged(monkeypatch, status, rows):
    from core import voice
    monkeypatch.setenv("LLM_USAGE_LOG", "1")

    class Answer:
        def __init__(self):
            self.status, self.headers = status, {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"text": "купить корм"}

        async def text(self):
            return "bad"

    class Session(Answer):
        def post(self, *a, **kw):
            return Answer()

    monkeypatch.setattr(voice.aiohttp, "ClientSession", lambda **kw: Session())
    monkeypatch.setattr(voice.config, "openai_key", "fake")
    await voice.transcribe(b"sound", seconds=95)
    await asyncio.gather(*list(llm_usage._tasks))
    got = logged()
    assert len(got) == rows
    if rows:
        assert (got[0].model, got[0].in_tokens) == ("whisper-1", 95)


def test_a_broken_log_does_not_break_the_call(monkeypatch):
    monkeypatch.setenv("LLM_USAGE_LOG", "1")
    monkeypatch.setattr(llm_usage, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(llm_usage, "_pool", SimpleNamespace(submit=lambda *a: (_ for _ in ()).throw(RuntimeError("x"))))
    llm_usage.record_units("embed:x", "voyage-4-lite", 1, 1)
