"""tests/test_work_preview.py — preview-flow Работы (паритет с Nexus tasks).

Покрывает:
1. handle_add_work НЕ создаёт запись в Notion сразу.
2. pending_state создан с распарсенными полями.
3. Уточнение «через 2 дня» обновляет pending.deadline + перерисовывает превью.
4. work_save callback пишет в Notion + ставит reminder + удаляет pending.
5. work_cancel callback удаляет pending без записи.
"""
from __future__ import annotations

import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import arcana.deeds.works as works_deeds

# Подменяем pending DB на временный файл, чтобы тесты не плодили pending_works.db в репе
_TMP_DB = tempfile.NamedTemporaryFile(suffix="_pending_works.db", delete=False).name
import arcana.handlers.work_preview as wp  # noqa: E402
wp._PENDING_DB = _TMP_DB


def _fresh_db():
    if os.path.exists(_TMP_DB):
        os.remove(_TMP_DB)


# ── _format_preview UX (коммит «cleaner preview hints + 📌→🔮») ─────────────

def _base_preview_data(**overrides) -> dict:
    base = {
        "title": "Подготовить колоду", "category": "✨ Ритуал",
        "priority": "Важно", "work_type": "🌟 Личная",
        "client_name": None, "deadline": None, "reminder": None,
    }
    base.update(overrides)
    return base


def test_preview_uses_crystal_ball_icon_not_pin():
    out = wp._format_preview(_base_preview_data())
    assert "🔮 <b>" in out, "Должен использоваться 🔮 (хрустальный шар) для Арканы"
    assert "📌" not in out, "📌 — это Nexus-стиль, не должен попадать в Аркану"


def test_preview_hides_uchni_block_when_deadline_present():
    """Если дедлайн распарсен — auto-reminder сам подставится, не дёргаем юзера."""
    out = wp._format_preview(_base_preview_data(deadline="2026-05-04"))
    assert "❓ Уточни" not in out
    assert "Когда сделать" not in out


def test_preview_shows_uchni_block_when_deadline_missing():
    out = wp._format_preview(_base_preview_data(deadline=None))
    assert "❓ Уточни" in out
    assert "Когда сделать" in out
    assert "Сохранить» как есть" in out


def test_preview_no_separate_napomint_question_when_deadline_set():
    """Раньше блок показывался если ИЛИ deadline=None ИЛИ reminder=None.
    Теперь только при deadline=None — для напоминания auto-reminder."""
    out = wp._format_preview(
        _base_preview_data(deadline="2026-05-04", reminder=None)
    )
    assert "Напомнить?" not in out


def _make_message(uid: int = 42, text: str = "сделать ритуал для нюши") -> MagicMock:
    msg = MagicMock()
    msg.from_user.id = uid
    msg.chat.id = 100
    msg.text = text
    msg.bot = MagicMock()
    msg.bot.edit_message_text = AsyncMock()
    answered = MagicMock()
    answered.message_id = 999
    answered.chat.id = 100
    msg.answer = AsyncMock(return_value=answered)
    return msg


@pytest.mark.asyncio
async def test_handle_add_work_does_not_write_to_notion():
    _fresh_db()
    msg = _make_message()
    parsed = {
        "title": "Ритуал для Нюши",
        "category": "✨ Ритуал",
        "priority": "Важно",
        "work_type": "🤝 Клиентская",
        "client_name": "Нюша",
        "deadline": None,
        "reminder": None,
    }

    import core.client_resolve as cr
    with patch.object(wp, "_parse_work_text", AsyncMock(return_value=parsed)), \
         patch.object(cr, "resolve_or_create",
                      AsyncMock(return_value="client-1")), \
         patch.object(wp, "get_user_tz", AsyncMock(return_value=3)), \
         patch.object(works_deeds._repo, "record", AsyncMock()) as add_mock:
        await wp.handle_add_work_preview(msg, "ритуал для Нюши", "user-notion")

    add_mock.assert_not_called()
    # pending создан
    pending = wp._pending_get(42)
    assert pending is not None
    assert pending["title"] == "Ритуал для Нюши"
    assert pending["client_id"] == "client-1"
    assert pending["deadline"] is None
    assert "_slug" in pending


@pytest.mark.asyncio
async def test_clarification_updates_deadline_and_edits_preview():
    _fresh_db()
    # начальное состояние: pending без дедлайна
    slug = wp._make_slug(42)
    wp._pending_set(42, slug, {
        "title": "Ритуал", "category": "✨ Ритуал", "priority": "Важно",
        "work_type": "🌟 Личная", "client_name": None, "client_id": None,
        "deadline": None, "reminder": None,
        "msg_id": 999, "chat_id": 100, "user_id": "u",
    })

    msg = _make_message(uid=42, text="через 2 дня")
    with patch.object(wp, "_parse_clarification",
                      AsyncMock(return_value={"deadline": "2026-05-05"})), \
         patch.object(wp, "get_user_tz", AsyncMock(return_value=3)), \
         patch("core.utils.react", AsyncMock()):
        handled = await wp.handle_work_clarification(msg)

    assert handled is True
    pending = wp._pending_get(42)
    assert pending["deadline"] == "2026-05-05"
    # Превью отредактировано (edit_message_text вызван)
    msg.bot.edit_message_text.assert_awaited()


async def _save_work(deadline: str, **extra):
    """Прогнать cb_work_save для Работы с данным дедлайном → flow-мок (flow.create — мок записи в PG)."""
    _fresh_db()
    slug = wp._make_slug(42)
    wp._pending_set(42, slug, {
        "title": "Ритуал", "category": "✨ Ритуал", "priority": "Важно",
        "work_type": "🤝 Клиентская", "client_name": "Нюша", "client_id": "c1",
        "deadline": deadline, "reminder": None,
        "msg_id": 999, "chat_id": 100, "user_id": "u", **extra,
    })

    call = MagicMock()
    call.from_user.id = 42
    call.data = f"work_save:{slug}"
    call.message = MagicMock()
    call.message.chat.id = 100
    call.message.message_id = 999
    call.message.edit_text = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()

    flow = MagicMock()
    flow.schedule_reminder = AsyncMock(return_value=True)
    flow.schedule_deadline_check = AsyncMock(return_value=True)
    fake_bot = MagicMock(arcana_reminder_flow=flow)

    with patch.object(works_deeds._repo, "record", AsyncMock(return_value=("42", 1))) as add_mock, \
         patch.dict("sys.modules", {"arcana.bot": fake_bot}), \
         patch("arcana.handlers.work_preview.get_user_tz",
               AsyncMock(return_value=3)), \
         patch("core.message_pages.save_message_page", AsyncMock()):
        await wp.cb_work_save(call)
    add_mock.assert_awaited_once()
    flow.create = add_mock
    return flow


@pytest.mark.asyncio
async def test_work_save_creates_notion_and_schedules_reminder():
    from datetime import date, timedelta
    deadline = (date.today() + timedelta(days=10)).isoformat()
    flow = await _save_work(deadline)
    flow.schedule_reminder.assert_awaited_once()
    flow.schedule_deadline_check.assert_not_awaited()   # есть reminder → дедлайн-пинг не нужен (#69)
    # reminder = deadline - 1 день
    kwargs = flow.schedule_reminder.call_args.kwargs
    assert kwargs["reminder_dt"].startswith((date.today() + timedelta(days=9)).isoformat())
    # pending удалён
    assert wp._pending_get(42) is None


@pytest.mark.asyncio
async def test_work_save_near_deadline_pings_at_deadline_not_a_stale_reminder():
    """Дедлайн завтра → «дедлайн − 1 день» уже в прошлом. Как у Nexus (_default_reminder → None):
    напоминания нет, вместо него дедлайн-пинг. Иначе periodic re-arm прислал бы ложное
    «⏰ Пропущено» сразу после создания."""
    from datetime import datetime, timedelta, timezone
    soon = (datetime.now(timezone(timedelta(hours=3))) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M")
    flow = await _save_work(soon)
    flow.schedule_reminder.assert_not_awaited()
    flow.schedule_deadline_check.assert_awaited_once()
    assert flow.schedule_deadline_check.call_args.kwargs["deadline_dt"] == soon


@pytest.mark.asyncio
async def test_work_cancel_deletes_pending_without_notion_write():
    _fresh_db()
    slug = wp._make_slug(42)
    wp._pending_set(42, slug, {
        "title": "Ритуал", "deadline": None, "reminder": None,
        "msg_id": 999, "chat_id": 100,
    })

    call = MagicMock()
    call.from_user.id = 42
    call.data = f"work_cancel:{slug}"
    call.message = MagicMock()
    call.message.edit_text = AsyncMock()
    call.answer = AsyncMock()

    with patch.object(works_deeds._repo, "record", AsyncMock()) as add_mock, \
         patch("core.utils.react", AsyncMock()):
        await wp.cb_work_cancel(call)

    add_mock.assert_not_called()
    assert wp._pending_get(42) is None


# ── get_effective_tz: явная зона в тексте побеждает сохранённый (#26x) ────────
# Сестринская фича к nexus/handlers/tasks.py:_get_effective_tz — перелёты,
# работа записывается ДО прилёта про время в целевом поясе.

@pytest.mark.asyncio
async def test_get_effective_tz_explicit_zone_overrides_stored():
    with patch.object(wp, "get_user_tz", AsyncMock(return_value=5)) as stored:
        offset, label = await wp.get_effective_tz(42, "сеанс завтра в 15:00 мск")
    assert offset == 3
    assert label == "мск"
    stored.assert_not_awaited()  # override нашёлся — к сохранённому не ходили


@pytest.mark.asyncio
async def test_get_effective_tz_falls_back_to_stored_without_zone_mention():
    with patch.object(wp, "get_user_tz", AsyncMock(return_value=5)):
        offset, label = await wp.get_effective_tz(42, "сеанс завтра в 15:00")
    assert offset == 5
    assert label == "UTC+5"


@pytest.mark.asyncio
async def test_work_save_passes_the_user_duration_to_the_repo():
    """Длительность из разбора («на 2 часа», «с 14 до 17») уходит в create → duration_source='user'."""
    from datetime import date, timedelta
    flow = await _save_work((date.today() + timedelta(days=10)).isoformat() + "T14:00", duration_min=180)
    assert flow.create.await_args.kwargs["duration_min"] == 180


@pytest.mark.asyncio
async def test_work_save_without_a_duration_passes_none():
    from datetime import date, timedelta
    flow = await _save_work((date.today() + timedelta(days=10)).isoformat())
    assert flow.create.await_args.kwargs["duration_min"] is None


def test_the_preview_shows_the_duration_like_nexus_tasks():
    text = wp._format_preview({"title": "Ритуал", "category": "✨ Ритуал", "priority": "Важно",
                               "work_type": "🌟 Личная", "deadline": "2026-12-01T14:00",
                               "duration_min": 180, "repeat": "Нет"})
    assert "⏱ Длительность: 3 ч" in text
    assert "⏱" not in wp._format_preview({"title": "Ритуал", "category": "✨ Ритуал", "priority": "Важно",
                                          "work_type": "🌟 Личная", "deadline": "2026-12-01T14:00", "repeat": "Нет"})
