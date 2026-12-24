"""tests/test_reply_update.py — reply-правка записей через PG set_props (#156).

apply_updates диспатчит по page_type на per-domain PG-репозитории. Notion
не используется (модуль не импортирует update_page/match_select/retrieve).
- task   → PgTasksRepo.set_props (Notion-format props, PG резолвит select/date)
- client → PgClientsRepo.update_profile: contact/request/notes ДОПИСЫВАЮТСЯ
  (read-modify-write), new_type→type_code, new_name→name
- session→ PgSessionsRepo.set_props: notes→append Трактовки; client_name→
  find_or_create_client (PG) → client_id + type_code='client'; fail-closed без юзера
- ritual → PgRitualsRepo.set_props (forces/structure/...)
- work   → PgWorksRepo.set_props (category маппится, priority, deadline)
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

import core.reply_update as ru
from arcana.repos.clients_repo import Client


# ── task ──────────────────────────────────────────────────────────────────────

def test_task_reply_system_has_today_and_weekday_dates():
    """Reply-broken bug: 'перенеси на среду' needs a 'today' anchor to resolve
    to a concrete ISO date — the prompt used to have none, so Haiku had no way
    to compute it and the reply fell through to unknown."""
    from datetime import datetime, timedelta, timezone
    tz_offset = 3
    now = datetime.now(timezone(timedelta(hours=tz_offset)))
    today = now.date()
    system = ru._task_reply_system(tz_offset)
    assert today.isoformat() in system
    for i, name in enumerate(ru._DOW_RU):
        days_ahead = (i - now.weekday()) % 7 or 7
        expected = (today + timedelta(days=days_ahead)).isoformat()
        assert f"{name} → {expected}" in system


@pytest.mark.asyncio
async def test_parse_reply_task_passes_date_context_to_claude():
    """parse_reply('task', ...) must build the system prompt dynamically per
    tz_offset (not a static string) so relative dates resolve correctly."""
    with patch.object(ru, "ask_claude", AsyncMock(return_value='{"deadline": null}')) as m:
        await ru.parse_reply("task", "перенеси на среду", tz_offset=3)
    m.assert_awaited_once()
    system = m.await_args.kwargs["system"]
    assert "Сегодня:" in system
    assert "среда →" in system


@pytest.mark.asyncio
async def test_task_reply_calls_pg_tasks_set_props():
    from nexus.repos.pg_tasks_repo import PgTasksRepo
    with patch.object(PgTasksRepo, "set_props", AsyncMock()) as m:
        applied = await ru.apply_updates(
            "42", "task", None,
            {"deadline": "2026-07-01 18:00", "priority": "срочно", "category": "Жильё"},
            tz_offset=3,
        )
    m.assert_awaited_once()
    page_id, props = m.await_args.args
    assert page_id == "42"
    # Наивная строка от Haiku должна уйти в PG с явным offset'ом — без него
    # PgTasksRepo._parse_iso молча трактует её как UTC и время в PG уезжает
    # на tz_offset часов (issue: "напоминание завтра в 11" сохранялось со
    # сдвигом, видно было по расхождению бот vs Mini App).
    assert props["Дедлайн"] == {"date": {"start": "2026-07-01T18:00+03:00"}}
    assert props["Приоритет"] == {"select": {"name": "Срочно"}}
    assert props["Категория"] == {"select": {"name": "Дом"}}
    assert applied["Приоритет"] == "Срочно"
    # applied — то что показываем юзеру в чате, offset туда не подмешиваем.
    assert applied["Дедлайн"] == "2026-07-01T18:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("said,stored", [("Жильё", "Дом"), ("бьюти", "Ателье"), ("Кафе/Доставка", "Дорога и доставки")])
async def test_task_reply_stores_the_category_of_the_dictionary(said, stored):
    """Без подмены репозитория: что после ответа лежит в базе (#539)."""
    from sqlalchemy import text

    from core.db import get_engine
    with get_engine().begin() as c:
        task_id = c.execute(text(
            "INSERT INTO tasks (title, status_id, user_id) "
            "SELECT 'дело про категорию', id, 'u-reply-cat' FROM task_status WHERE code = 'Not started' RETURNING id")).scalar_one()
    try:
        await ru.apply_updates(str(task_id), "task", None, {"category": said}, tz_offset=3)
        with get_engine().connect() as c:
            code = c.execute(text("SELECT k.code FROM tasks t JOIN task_category k ON k.id = t.category_id "
                                  "WHERE t.id = :i"), {"i": task_id}).scalar_one()
        assert code == stored
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM tasks WHERE user_id = 'u-reply-cat'"))


@pytest.mark.asyncio
async def test_task_reply_deadline_offset_follows_tz_offset():
    """Non-default tz_offset (e.g. +5) must produce a matching suffix, not a
    hardcoded +03:00 — otherwise the bug just reappears for any user whose
    timezone isn't Moscow."""
    from nexus.repos.pg_tasks_repo import PgTasksRepo
    with patch.object(PgTasksRepo, "set_props", AsyncMock()) as m:
        await ru.apply_updates(
            "42", "task", None, {"deadline": "2026-08-19 11:00"}, tz_offset=5,
        )
    _, props = m.await_args.args
    assert props["Дедлайн"] == {"date": {"start": "2026-08-19T11:00+05:00"}}


# ── client: append concatenates, not overwrites ──────────────────────────────

@pytest.mark.asyncio
async def test_client_reply_appends_notes():
    from arcana.repos.pg_clients_repo import PgClientsRepo
    cur = Client(id="7", name="X", contact="", request="", notes="старое", since="")
    with patch.object(PgClientsRepo, "find_by_id", AsyncMock(return_value=cur)), \
         patch.object(PgClientsRepo, "update_profile", AsyncMock()) as m:
        applied = await ru.apply_updates("7", "client", None, {"notes": "новое"})
    m.assert_awaited_once()
    assert m.await_args.kwargs["notes"] == "старое\nновое"   # дописали, не затёрли
    assert applied["notes"] == "+ новое"


@pytest.mark.asyncio
async def test_client_reply_type_and_name():
    from arcana.repos.pg_clients_repo import PgClientsRepo
    with patch.object(PgClientsRepo, "find_by_id", AsyncMock(return_value=None)), \
         patch.object(PgClientsRepo, "update_profile", AsyncMock()) as m:
        await ru.apply_updates(
            "7", "client", None, {"new_type": "Self", "new_name": "Кай"},
        )
    kw = m.await_args.kwargs
    assert kw["type_code"] == "self"
    assert kw["name"] == "Кай"


# ── session: append Трактовки + client_name resolve ──────────────────────────

@pytest.mark.asyncio
async def test_session_reply_appends_interpretation():
    from arcana.repos.pg_sessions_repo import PgSessionsRepo
    with patch.object(PgSessionsRepo, "set_props", AsyncMock()) as m:
        await ru.apply_updates(
            "3", "session", None, {"notes": "сбылось", "question": "Вопрос"}, "u-1",
        )
    kw = m.await_args.kwargs
    assert kw["append_interpretation"] == "сбылось"
    assert kw["question"] == "Вопрос"


@pytest.mark.asyncio
async def test_session_reply_client_name_resolves_and_sets_type():
    from arcana.repos.pg_sessions_repo import PgSessionsRepo
    with patch.object(PgSessionsRepo, "set_props", AsyncMock()) as m, \
         patch("core.client_resolve.find_or_create_client",
               AsyncMock(return_value=("99", False))) as m_resolve:
        applied = await ru.apply_updates(
            "3", "session", None, {"client_name": "Нюша"}, "u-1",
        )
    m_resolve.assert_awaited_once()
    kw = m.await_args.kwargs
    assert kw["client_id"] == "99"
    assert kw["type_code"] == "client"
    assert applied["Клиент"] == "Нюша"


@pytest.mark.asyncio
async def test_session_client_name_fail_closed_no_user():
    from arcana.repos.pg_sessions_repo import PgSessionsRepo
    with patch.object(PgSessionsRepo, "set_props", AsyncMock()) as m, \
         patch("core.client_resolve.find_or_create_client", AsyncMock()) as m_resolve:
        await ru.apply_updates("3", "session", None, {"client_name": "Нюша"}, "")
    m_resolve.assert_not_called()   # без юзера клиента не резолвим
    m.assert_not_awaited()          # больше нечего писать → set_props не зовём


# ── ritual ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_ritual_reply_set_props():
    from arcana.repos.pg_rituals_repo import PgRitualsRepo
    with patch.object(PgRitualsRepo, "set_props", AsyncMock()) as m:
        await ru.apply_updates(
            "5", "ritual", None,
            {"forces": "огонь", "duration_min": 30, "notes": "ok"},
        )
    page_id, = m.await_args.args
    kw = m.await_args.kwargs
    assert page_id == "5"
    assert kw["forces"] == "огонь"
    assert kw["duration_min"] == 30
    assert kw["notes"] == "ok"


# ── work ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_work_reply_set_props_maps_category():
    from arcana.repos.pg_works_repo import PgWorksRepo
    with patch.object(PgWorksRepo, "set_props", AsyncMock()) as m:
        applied = await ru.apply_updates(
            "8", "work", None,
            {"category": "ритуал", "priority": "важно", "deadline": "2026-07-02 10:00"},
        )
    kw = m.await_args.kwargs
    assert kw["category"] == "✨ Ритуал"            # замаппили
    assert kw["priority"] == "важно"                # raw — репо сам резолвит код
    assert kw["deadline"] == "2026-07-02T10:00"
    assert applied["Категория"] == "✨ Ритуал"


# ── memory: reply-исправление факта/категории (#188) ─────────────────────────

@pytest.mark.asyncio
async def test_memory_reply_system_lists_categories():
    from core.memory import CATEGORIES
    system = ru._memory_reply_system()
    for cat in CATEGORIES:
        assert cat in system


@pytest.mark.asyncio
async def test_memory_reply_updates_fact():
    from core.repos.memory_repo import MemoryRepo
    with patch.object(MemoryRepo, "update_fields", AsyncMock(return_value=True)) as m:
        applied = await ru.apply_updates("42", "memory", None, {"fact": "исправленный текст"})
    m.assert_awaited_once_with("42", fact="исправленный текст", category=None)
    assert applied["Факт"] == "исправленный текст"


@pytest.mark.asyncio
async def test_memory_reply_updates_category():
    from core.repos.memory_repo import MemoryRepo
    with patch.object(MemoryRepo, "update_fields", AsyncMock(return_value=True)) as m:
        applied = await ru.apply_updates("42", "memory", None, {"category": "🏠 Быт"})
    m.assert_awaited_once_with("42", fact=None, category="🏠 Быт")
    assert applied["Категория"] == "🏠 Быт"


@pytest.mark.asyncio
async def test_memory_reply_nothing_to_update_noop():
    from core.repos.memory_repo import MemoryRepo
    with patch.object(MemoryRepo, "update_fields", AsyncMock()) as m:
        applied = await ru.apply_updates("42", "memory", None, {"move_to_notes": False})
    m.assert_not_called()
    assert applied == {}


@pytest.mark.asyncio
async def test_memory_reply_repo_failure_returns_empty():
    from core.repos.memory_repo import MemoryRepo
    with patch.object(MemoryRepo, "update_fields", AsyncMock(return_value=False)):
        applied = await ru.apply_updates("42", "memory", None, {"fact": "X"})
    assert applied == {}


# ── dispatch guards ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_empty_updates_noop():
    assert await ru.apply_updates("1", "task", None, {}) == {}


@pytest.mark.asyncio
async def test_unknown_type_noop():
    assert await ru.apply_updates("1", "grimoire", None, {"x": 1}) == {}


def test_module_has_no_notion_write_imports():
    """Регресс #156: модуль не тянет Notion-запись на уровне модуля."""
    import inspect
    src = inspect.getsource(ru)
    assert "update_page" not in src
    assert "match_select" not in src
    assert "pages.retrieve" not in src
