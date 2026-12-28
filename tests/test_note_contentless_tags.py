"""#365: бессодержательной заметке новый тег не придумывается."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nexus.handlers import notes

ANSWER = '{"selected": [], "new": ["🚬 Курение"], "needs_confirm": true}'


async def _note(text: str):
    message = MagicMock()
    message.from_user.id = message.chat.id = 9365
    message.answer = AsyncMock()
    with patch("nexus.note_tags.ask_claude", AsyncMock(return_value=ANSWER)), \
         patch.object(notes, "_get_user_tz", AsyncMock(return_value=3)), \
         patch.object(notes._repo, "get_all_tags", AsyncMock(return_value=["🧠 Мысль"])), \
         patch.object(notes, "_save_note", AsyncMock()) as save:
        await notes.handle_note(message, text, "db")
    message.answer.assert_not_awaited()                                   # no question about tags (#693)
    return save


@pytest.mark.parametrize("text", ["смоук1", "ааа", "123", "тест2 x", "🙂"])
async def test_a_contentless_note_gets_no_invented_tag(text):
    save = await _note(text)
    save.assert_awaited_once()
    assert save.await_args.args[2] == ["🧠 Мысль"]


async def test_a_real_note_takes_a_new_tag_without_asking():
    save = await _note("бросить курить до весны")
    assert save.await_args.args[2] == ["🚬 Курение"]
