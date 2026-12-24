"""core/llm_budget.py — what the models cost this month, by llm_call_log, all roles together (ADR-0075, "Cost").

It only counts and warns, it stops nothing yet. The ceiling is env LLM_MONTH_CAP_USD (default 8), the warning comes at
LLM_MONTH_WARN_SHARE of it (default 0.8), once a month: the month is marked in llm_budget_warnings. The month is a calendar
month in UTC. Speech to text and embeddings are in the same log (core/llm_usage.record_units).
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import sqlalchemy as sa

from core import llm_usage
from core.llm_prices import cost

logger = logging.getLogger("core.llm_budget")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        logger.warning("%s is not a number, using %s", name, default)
        return default


def cap_usd() -> float:
    return _env_float("LLM_MONTH_CAP_USD", 8.0)


def warn_share() -> float:
    return _env_float("LLM_MONTH_WARN_SHARE", 0.8)


def _engine():
    from core.db import get_engine
    return get_engine()


def month_bounds(now: datetime):
    start = now.astimezone(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


def month_spend(now: Optional[datetime] = None) -> float:
    return _spent(*month_bounds(now or datetime.now(timezone.utc)))


def _spent(start: datetime, end: datetime) -> float:
    with _engine().connect() as c:
        rows = c.execute(sa.text(
            "SELECT model, sum(in_tokens) AS i, sum(cache_write_tokens) AS cw, sum(cache_read_tokens) AS cr, "
            "sum(out_tokens) AS o, avg((cache_ttl = '1h')::int) AS ttl1h FROM llm_call_log "
            "WHERE ts >= :a AND ts < :b GROUP BY model"), {"a": start, "b": end}).all()
    return sum(cost(r.model, r.i or 0, r.cw or 0, r.cr or 0, r.o or 0, float(r.ttl1h or 0)) for r in rows)


def day_cap_usd() -> float:
    return _env_float("LLM_DAY_CAP_USD", 0.5)


def day_spend(now: Optional[datetime] = None) -> float:
    start = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return _spent(start, start + timedelta(days=1))


def agent_may_run(now: Optional[datetime] = None) -> bool:
    """The brake of the agent (ADR-0075): the month's ceiling and the day's, both for everything spent on models. It stops
    the agent, not the bot. A count that cannot be read, or a log that is switched off, stops it too."""
    try:
        if not llm_usage.enabled():
            return False
        return month_spend(now) < cap_usd() and day_spend(now) < day_cap_usd()
    except Exception as e:  # noqa: BLE001
        logger.warning("llm budget not read (%s)", type(e).__name__)
        return False


def _claim(month: str) -> bool:
    with _engine().begin() as c:
        return c.execute(sa.text("INSERT INTO llm_budget_warnings (month) VALUES (:m) ON CONFLICT DO NOTHING"),
                         {"m": month}).rowcount == 1


def _release(month: str) -> None:
    with _engine().begin() as c:
        c.execute(sa.text("DELETE FROM llm_budget_warnings WHERE month = :m"), {"m": month})


async def check_and_warn(now: Optional[datetime] = None) -> bool:
    """True when the warning of this month went out now. Never raises: it runs as a scheduled job."""
    try:
        now = now or datetime.now(timezone.utc)
        cap, share = cap_usd(), warn_share()
        spent = await asyncio.to_thread(month_spend, now)
        if cap <= 0 or spent < cap * share:
            return False
        month = month_bounds(now)[0].strftime("%Y-%m")
        if not await asyncio.to_thread(_claim, month):
            return False
        from core import ops_alert
        sent = await ops_alert.send_alert("nexus", "🟠", "расход на модели",
                                          title=f"За {month}: ${spent:.2f} из ${cap:.2f}",
                                          body=f"Порог предупреждения {share:.0%}. Ничего не остановлено.")
        if sent is None:
            await asyncio.to_thread(_release, month)         # not delivered: the next run tries again
            return False
        return True
    except Exception as e:
        logger.warning("spending check failed (%s)", type(e).__name__)
        return False
