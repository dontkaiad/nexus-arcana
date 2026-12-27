"""A reply to her own message that became a task edits that task (it made a separate note before), and the card says only what is set."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core import message_pages
from core.reply_update import note_of_links

LINK = "https://example.org/video?id=1"


@pytest.fixture
def pages(tmp_path, monkeypatch):
    monkeypatch.setattr(message_pages, "DB_PATH", str(tmp_path / "pages.db"))


def _reply(text, *, to_bot=False, to=50):
    orig = SimpleNamespace(message_id=to, text="выбрать приложение", caption=None, from_user=SimpleNamespace(id=1, is_bot=to_bot))
    return SimpleNamespace(message_id=51, text=text, caption=None, chat=SimpleNamespace(id=7), from_user=SimpleNamespace(id=1, is_bot=False),
                           reply_to_message=orig, answer=AsyncMock(), react=AsyncMock(), bot=MagicMock())


@pytest.mark.parametrize("text, note", [
    (f"добавь в заметку эту ссылку {LINK}", LINK), (LINK, LINK), (f"вот ещё {LINK}", LINK), (f"{LINK} https://example.org/2", f"{LINK}\nhttps://example.org/2"),
    (f"перенеси на среду {LINK}", ""), (f"купить это {LINK}", ""), ("добавь в заметку", ""),
])
def test_a_bare_link_is_a_note_without_a_model(text, note):
    assert note_of_links(text) == note


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [f"добавь в заметку эту ссылку {LINK}", LINK])
async def test_a_link_in_a_reply_to_her_own_message_goes_into_the_task(pages, text):
    from nexus import nexus_bot
    await message_pages.link_own_message(7, 50, "15", "task", "nexus")
    msg = _reply(text)
    edit = AsyncMock(return_value=SimpleNamespace(ok=True, rejected=[], values={"note": LINK}))
    with patch("core.deeds.edit", edit), patch("nexus.handlers.tasks._get_user_tz", AsyncMock(return_value=3)), \
         patch("nexus.handlers.reply_update.react", AsyncMock()), patch("nexus.agent.live.take", AsyncMock()) as agent, \
         patch("core.reply_update.ask_claude", AsyncMock()) as model:
        await nexus_bot.process_text(msg, text, "u1")
    edit.assert_awaited_once_with("15", user_id="u1", note_add=LINK)
    agent.assert_not_awaited()
    model.assert_not_awaited()
    assert LINK in msg.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_a_message_that_became_several_tasks_leads_to_none(pages):
    from nexus import nexus_bot
    for page in ("15", "16", "15"):
        await message_pages.link_own_message(7, 50, page, "task", "nexus")
    assert not await nexus_bot._is_reply_to_task_card(_reply(LINK))
    assert not await nexus_bot._is_reply_to_task_card(_reply(LINK, to=49))       # a message nothing came of


@pytest.mark.asyncio
async def test_the_card_says_only_what_is_set(mock_message):
    from nexus.handlers import tasks
    msg = mock_message(text="выбрать приложение")
    with patch("core.deeds._repo.create", AsyncMock(return_value="15")), patch.object(tasks, "_get_user_tz", AsyncMock(return_value=3)), \
         patch.object(tasks, "ask_claude", AsyncMock(return_value="совет")) as model, patch("core.message_pages.save_message_page", AsyncMock()):
        await tasks._do_save_task(msg, {"title": "выбрать приложение", "category": "💳 Прочее", "priority": "Важно", "deadline": None,
                                        "repeat": "Нет", "user_id": "u1"}, chat_id=msg.chat.id, uid=msg.from_user.id)
    msg.answer.assert_awaited_once()                                                # no second message with advice
    model.assert_not_awaited()
    card = msg.answer.await_args.args[0]
    assert "выбрать приложение" in card and "без даты" not in card and "Напоминание" not in card
