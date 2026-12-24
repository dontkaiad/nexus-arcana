"""The month's spending by llm_call_log and the one warning (#552)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text as sql

from core import llm_budget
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
    assert llm_budget.month_spend(NOW) == pytest.approx(5.0)
