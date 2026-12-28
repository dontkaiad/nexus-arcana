"""A ritual told in one phrase, from the message to the way back (#541). Invented phrases, the model is a stub,
the database is real."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from core import pending_kv
from arcana.handlers import base, delete, intent_resolve
from arcana.repos.pg_rituals_repo import PgRitualsRepo
from core.db import get_engine
from core.repos.pg_tasks_repo import tasks
from tests.test_verb_tense import CASES

TG, OWNER = 5411, "owner-541"
TOLD = "сходила на перекрёсток с откупом на защиту, оставила монеты"
PARSED = {"name": "Откуп на защиту", "goal": "защита", "place": "перекрёсток", "needs_clarification": False}


def _message(text: str) -> MagicMock:
    m = MagicMock()
    m.from_user.id = m.chat.id = TG
    m.text, m.caption, m.photo, m.reply_to_message = text, None, None, None
    m.answer = AsyncMock(return_value=MagicMock(message_id=1, chat=MagicMock(id=TG)))
    return m


def _press(data: str) -> MagicMock:
    call = MagicMock()
    call.data = data
    call.from_user.id = TG
    call.answer = AsyncMock()
    call.message = _message("")
    call.message.edit_text = AsyncMock()
    call.message.edit_reply_markup = AsyncMock()
    return call


@pytest.fixture(autouse=True)
def quiet():
    with patch("arcana.handlers.base.react", AsyncMock()), patch("core.utils.react", AsyncMock()), \
         patch("arcana.pending_clients.get_pending_client", AsyncMock(return_value=None)), \
         patch("arcana.handlers.grimoire.check_pending_search", AsyncMock(return_value=False)), \
         patch("arcana.pending_tarot.get_pending", AsyncMock(return_value=None)), \
         patch("arcana.pending_tarot.save_pending", AsyncMock()), \
         patch("arcana.handlers.work_preview.has_pending", return_value=False), \
         patch("arcana.handlers.lists.handle_list_pending", AsyncMock(return_value=False)), \
         patch("core.preprocess.normalize_text", AsyncMock(side_effect=lambda t, **kw: t)):
        yield


@pytest.mark.asyncio
async def test_told_listed_archived_and_brought_back():
    message = _message(TOLD)
    with patch("arcana.handlers.base.ask_claude", AsyncMock(return_value="nexus_redirect")), \
         patch("arcana.handlers.rituals.ask_claude", AsyncMock(return_value=json.dumps(PARSED, ensure_ascii=False))):
        await base.route_message(message, user_id=OWNER)

    repo = PgRitualsRepo()
    [ritual] = await repo.list_all(OWNER)
    assert (ritual.name, ritual.place) == ("Откуп на защиту", "crossroad")
    assert ritual.date and "🕯️ Ритуал записан!" in message.answer.await_args_list[0].args[0]
    assert await repo.list_all("someone-else") == []

    pending_kv.save(TG, delete._KIND, {"domain": "rituals", "ids": [ritual.id]})
    confirm = _press("del_confirm_arcana:rituals")
    with patch("core.user_manager.get_user_id", AsyncMock(return_value=OWNER)):      # who presses
        await delete.confirm_delete(confirm)
        assert await repo.list_all(OWNER) == []
        back = confirm.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0]

        await delete.restore_deleted(_press(back.callback_data))
    assert [r.id for r in await repo.list_all(OWNER)] == [ritual.id]


@pytest.mark.asyncio
async def test_household_text_goes_to_nexus_tasks_once():
    message = _message("купить лампочки для коридора")
    await intent_resolve.send_nexus_redirect(message, message.text, OWNER)
    button = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][1]

    await intent_resolve.cb_redirect_nexus(_press(button.callback_data))
    await intent_resolve.cb_redirect_nexus(_press(button.callback_data))

    with get_engine().connect() as conn:
        rows = conn.execute(select(tasks.c.title, tasks.c.user_id).where(tasks.c.user_id == OWNER)).fetchall()
    assert rows == [("купить лампочки для коридора", OWNER)]


@pytest.mark.asyncio
async def test_failed_write_keeps_the_button():
    message = _message("вынести мусор")
    await intent_resolve.send_nexus_redirect(message, message.text, OWNER + "-2")
    button = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][1]
    with patch("core.deeds._repo.create", AsyncMock(side_effect=RuntimeError)) as create:
        await intent_resolve.cb_redirect_nexus(_press(button.callback_data))
        await intent_resolve.cb_redirect_nexus(_press(button.callback_data))
    assert create.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["это практика: сделала откуп", "провести чистку свечами"])
async def test_practice_button_goes_on_with_the_same_text(text):
    message = _message(text)
    await intent_resolve.send_nexus_redirect(message, text, OWNER)
    button = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    with patch("arcana.handlers.rituals.handle_add_ritual", AsyncMock()) as done, \
         patch("arcana.handlers.works.handle_add_work", AsyncMock()) as planned:
        await intent_resolve.cb_redirect_practice(_press(button.callback_data))
    taken = done if "сделала" in text else planned
    assert taken.await_args.args[1:] == (text, OWNER)
    assert done.await_count + planned.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", [text for text, _ in CASES])
async def test_no_phrase_is_lost(phrase):
    """Each phrase ends in a record, a question or a button, whatever the router model said."""
    message = _message(phrase)
    with patch("arcana.handlers.base.ask_claude", AsyncMock(return_value="ritual_done")), \
         patch("arcana.handlers.rituals.handle_add_ritual", AsyncMock()) as record, \
         patch("arcana.handlers.works.handle_add_work", AsyncMock()) as preview:
        await base.route_message(message, user_id=OWNER)
    asked = sum("reply_markup" in c.kwargs for c in message.answer.await_args_list)
    assert record.await_count + preview.await_count + asked == 1
