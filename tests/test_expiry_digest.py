"""#492: сроки годности идут строками в «Мой день», отдельных сообщений о них бот не шлёт."""
from __future__ import annotations

import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
import inspect
from datetime import date
from unittest.mock import AsyncMock, patch

from core import list_manager
from core.date_extract import day_words
from core.repos.pg_nexus_lists_repo import ListItem
from nexus.handlers import tasks_edit

TODAY = date(2026, 11, 1)


def _it(name, expires, remind_days=None):
    return ListItem(id=name, name=name, list_type="инвентарь", status="not_started", expires_at=expires,
                    remind_days=remind_days)


def test_empty_when_nothing_is_due():
    items = [_it("Далеко", "2027-06-01"), _it("Без срока", ""), _it("Мусор", "abc")]
    assert list_manager.build_expiry_lines(items, TODAY) == []


def test_expired_and_soon_in_words():
    lines = list_manager.build_expiry_lines(
        [_it("Скоро йогурт", "2026-11-08"), _it("Старый сироп", "2026-09-01"), _it("Через месяц", "2026-12-01", 30),
         _it("Ещё рано", "2026-11-09")], TODAY)
    assert lines == ["  • Старый сироп: просрочено, срок был 1 сентября",
                     "  • Скоро йогурт: годен до: 8 ноября",
                     "  • Через месяц: годен до: 1 декабря"]


def test_names_are_escaped_and_a_long_list_is_cut():
    lines = list_manager.build_expiry_lines([_it(f"B<{n}>", "2026-08-01") for n in range(12)], TODAY)
    assert lines[0].startswith("  • B&lt;0&gt;") and lines[-1] == "  и ещё 2" and len(lines) == 11


def test_day_words():
    assert [day_words(d, TODAY) for d in (TODAY, date(2026, 11, 2), date(2026, 10, 31), date(2027, 1, 5))] == [
        "сегодня", "завтра", "вчера", "5 января 2027"]


async def test_the_day_view_shows_expiry_lines():
    from nexus.handlers import tasks
    with patch.object(tasks._repo, "active", AsyncMock(return_value=[])), \
         patch.object(tasks, "_get_user_tz", AsyncMock(return_value=3)), \
         patch.object(tasks_edit, "ask_claude", AsyncMock(return_value="")), patch.object(tasks, "ask_claude", AsyncMock(return_value="")), \
         patch("nexus.handlers.finance._calc_free_remaining", AsyncMock(return_value=None)), \
         patch.object(list_manager._nexus_repo, "get_expiry_due", AsyncMock(return_value=[_it("Сироп", "2000-01-01")])), \
         patch.object(list_manager._arcana_repo, "get_expiry_due", AsyncMock(return_value=[])):
        text = await tasks_edit._build_today_digest(1, "expiry-test")
    assert "СРОКИ ГОДНОСТИ" in text and "Сироп: просрочено" in text


def test_no_expiry_or_notes_digest_job_is_scheduled():
    from nexus import nexus_bot
    src = inspect.getsource(nexus_bot.main)
    for job in ("list_expiry", "list_expiry_monthly", "notes_reminder_weekly"):
        assert job not in src
    for kept in ("birthday_pushes", "care_overdue"):
        assert kept in src
