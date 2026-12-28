"""#693: a card never promises a reminder that was not set, and the buttons of a note act for its owner only."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

from nexus.handlers import tasks as T  # first: it imports its parts
from core import deeds
from core.record_card import record_card
from nexus.agent import act
from nexus.handlers import notes, tasks_buttons
from nexus.repos.pg_notes_repo import PgNotesRepo, Note
from core.repos.pg_tasks_repo import Task

TZ = 3
NOW = "2026-12-16T15:00:00+03:00"
LATE = "2026-12-16T23:30:00+03:00"
OWNER, OTHER = "short-records-owner", "short-records-other"


async def _agent(words: str, **args):
    """`act.add_task` itself; only the record, the journal and the category are stood in for."""
    ctx = act.Ctx(user_id=OWNER, chat_id=1, tg_id=1, thought_id=1, text=words, links=[], tz_offset=TZ)
    create = AsyncMock(return_value=SimpleNamespace(ok=True, task_id="7"))
    with patch.object(act.deeds, "create", create), patch.object(act, "_wrote", AsyncMock()), \
         patch.object(act, "_haiku_task_category", AsyncMock(return_value="💳 Прочее")):
        card = await act.add_task(ctx, {"title": "Полить фикус", **args})
    return card, create.await_args.kwargs


@freeze_time(NOW)
async def test_the_agent_moves_a_passed_default_hour_to_later_today():
    card, saved = await _agent("напомни сегодня полить фикус", when_words="", remind_words="сегодня")
    assert saved["reminder"] == "2026-12-16T16:00"
    assert card == "<b>Полить фикус</b>\nсегодня · напомню сегодня в 16:00 · Прочее"


@freeze_time(LATE)
async def test_the_agent_says_when_today_has_no_hour_left():
    card, saved = await _agent("напомни сегодня полить фикус", when_words="", remind_words="сегодня")
    assert saved["reminder"] == "" and saved["deadline"] == "2026-12-16"      # the day is kept
    assert "напоминания нет: это время уже прошло" in card and "напомню" not in card


@freeze_time(NOW)
async def test_the_agent_does_not_move_a_passed_time_that_was_named():
    card, saved = await _agent("напомни сегодня в 8 полить фикус", when_words="", remind_words="сегодня в 8")
    assert saved["reminder"] == "" and "напоминания нет: это время уже прошло" in card and "напомню" not in card


@freeze_time(NOW)
async def test_the_agent_names_an_unclear_reminder_and_an_unclear_day_apart():
    card, _ = await _agent("напомни как-нибудь полить фикус", when_words="", remind_words="как-нибудь")
    assert "напоминания нет: не понял когда" in card and "срок не понял" not in card
    card, _ = await _agent("полить фикус после дождичка", when_words="после дождичка", remind_words="")
    assert "срок не понял" in card and "напоминания нет" not in card


@freeze_time(NOW)
async def test_the_agent_takes_the_same_default_hour_as_the_old_way():
    _, saved = await _agent("напомни завтра полить фикус", when_words="", remind_words="завтра")
    assert saved["reminder"] == f"2026-12-17T{T.DEFAULT_ALLDAY_REMINDER_HOUR:02d}:00" == "2026-12-17T10:00"


async def _old(words: str, **data):
    message = MagicMock()
    message.from_user.id = 1
    save = AsyncMock()
    with patch.object(T, "_do_save_task", save), patch.object(T, "_get_effective_tz", AsyncMock(return_value=(TZ, ""))):
        await T.handle_task_parsed(message, {"title": "полить фикус", "repeat": "Нет", **data}, original_text=words)
    return save.await_args.args[1]


@freeze_time(NOW)
async def test_the_old_way_follows_the_same_rule():
    saved = await _old("напомни сегодня полить фикус", deadline="2026-12-16")
    assert saved["reminder_time"] == "2026-12-16T16:00" and "_no_reminder" not in saved
    saved = await _old("напомни сегодня в 8 полить фикус", reminder="2026-12-16T08:00")
    assert saved["reminder_time"] == "" and saved["_no_reminder"] == "это время уже прошло"
    assert saved["deadline"] == "2026-12-16"


@pytest.mark.parametrize("deadline,expected", [("", "<b>Полить фикус</b>\nПрочее"),
                                               ("2026-12-17T12:00:00+00:00", "<b>Полить фикус</b>\nзавтра в 15:00 · Прочее")])
@freeze_time(NOW)
async def test_taking_the_reminder_away_builds_the_card_again(deadline, expected):
    task = Task(id="9", title="Полить фикус", category="💳 Прочее", deadline=deadline)
    call = MagicMock(data="task_noremind_9")
    call.answer = AsyncMock()
    call.message.edit_text = AsyncMock()
    with patch.object(T, "move_task", AsyncMock(return_value=SimpleNamespace(ok=True))), \
         patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
         patch.object(T._repo, "retrieve_page", AsyncMock(return_value=task)):
        await tasks_buttons.task_noremind(call)
    assert call.message.edit_text.await_args.args[0] == expected


async def test_a_long_note_is_shown_short_and_kept_whole():
    text = "мысль " * 700                                   # over 4096 characters
    message = MagicMock()
    message.answer = AsyncMock()
    with patch.object(notes._repo, "add", AsyncMock(return_value="5")) as add, patch.object(notes, "react", AsyncMock()):
        await notes._save_note(message, text, ["идея"], "2026-12-16", user_id=OWNER)
    shown = message.answer.await_args.args[0]
    assert len(text) > 4096 and add.await_args.kwargs["text"] == text
    assert len(shown) < 300 and "…</b>\nидея" in shown
    assert len(record_card("т", "з " * 3000)) < 300


async def _press(data: str, owner: str):
    query = MagicMock(data=data)
    query.answer = AsyncMock()
    query.message.text = "чужие слова из сообщения"
    query.message.edit_text = AsyncMock()
    query.message.edit_reply_markup = AsyncMock()
    query.message.answer = AsyncMock()
    with patch("core.user_manager.get_user_id", AsyncMock(return_value=owner)):
        await notes.handle_note_callback(query)
    return query.message


async def test_the_buttons_of_a_note_serve_its_owner_only():
    repo = PgNotesRepo()
    note_id = await repo.add("Окно у Тучки", ["идея"], "2026-12-16", OWNER)
    for owner in (OTHER, ""):
        for data in (f"note_undo:{note_id}", f"note_edit:{note_id}", f"note_tag:{note_id}:0"):
            message = await _press(data, owner)
            message.edit_text.assert_not_awaited()
            assert "Не нашёл эту заметку" in message.answer.await_args.args[0]
    kept = await repo.get_own(note_id, OWNER)
    assert kept and kept.tags == ["идея"]
    message = await _press(f"note_tag:{note_id}:0", OWNER)
    assert message.edit_text.await_args.args[0].startswith("<b>Окно у Тучки</b>\n")     # the title is the record's
    await _press(f"note_undo:{note_id}", OWNER)
    assert await repo.get_own(note_id, OWNER) is None
