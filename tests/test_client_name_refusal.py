"""#359: строка-отказ модели не становится клиентом ни на одном пути."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import clients

REFUSAL = "Не могу извлечь имя"


def _message():
    message = MagicMock()
    message.from_user.id = 9359
    message.answer = AsyncMock()
    return message


def _callback(data: str):
    call = MagicMock()
    call.data = data
    call.from_user.id = 9359
    call.answer = AsyncMock()
    call.message.edit_text = AsyncMock()
    return call


async def test_search_with_a_refusal_offers_nothing_to_create():
    message = _message()
    with patch.object(clients, "ask_claude", AsyncMock(return_value=REFUSAL)), \
         patch.object(clients._repo, "find", AsyncMock(return_value=None)) as find, \
         patch("arcana.pending_clients.save_pending_client", AsyncMock()) as save:
        await clients.handle_client_info(message, "найди клиента")
    save.assert_not_awaited(), find.assert_not_awaited()
    assert REFUSAL not in message.answer.await_args.args[0]
    assert "reply_markup" not in message.answer.await_args.kwargs


async def test_add_with_a_refusal_creates_nobody():
    message = _message()
    with patch.object(clients, "ask_claude", AsyncMock(return_value='{"name": "%s"}' % REFUSAL)), \
         patch.object(clients._repo, "find", AsyncMock(return_value=None)), \
         patch.object(clients._repo, "add", AsyncMock()) as add:
        await clients.handle_add_client(message, "создай клиента")
    add.assert_not_awaited()


@pytest.mark.parametrize("handler,data", [(clients.cb_create_from_search, "client_create_from_search:9359"),
                                          (clients.cb_create_new, "client_create_new:9359")])
async def test_an_old_button_with_a_refusal_creates_nobody(handler, data):
    with patch("arcana.pending_clients.get_pending_client", AsyncMock(return_value={"name": REFUSAL})), \
         patch("arcana.pending_clients.update_pending_client", AsyncMock()), \
         patch.object(clients, "_today_for", AsyncMock(return_value="2030-01-01")), \
         patch.object(clients._repo, "add", AsyncMock()) as add:
        await handler(_callback(data))
    add.assert_not_awaited()


async def test_a_real_name_is_still_offered():
    message = _message()
    with patch.object(clients, "ask_claude", AsyncMock(return_value="Уля")), \
         patch.object(clients._repo, "find", AsyncMock(return_value=None)), \
         patch("arcana.pending_clients.save_pending_client", AsyncMock()) as save:
        await clients.handle_client_info(message, "найди клиента Уля")
    assert save.await_args.args[1]["name"] == "Уля"
