"""A button under a question must carry the words on. The messages are real aiogram objects: they are frozen, and a fake
one hid that nothing after the press worked."""
from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

from arcana.handlers import base, intent_resolve, work_preview
from arcana.repos.pg_works_repo import PgWorksRepo
from core.utils import message_as_actor

TG, BOT, OWNER = 5521, 999, "owner-buttons"
WORDS = "добавь работу: разобрать старые записи, без срока"
REPO = Path(__file__).resolve().parent.parent


class FakeBot:
    """Takes every method a message sends and answers with a message of the bot."""
    id = BOT

    def __init__(self):
        self.sent = []

    async def __call__(self, method, request_timeout=None):
        self.sent.append(method)
        return _message(self, getattr(method, "text", None) or "", method_markup(method), len(self.sent) + 100)


def method_markup(method):
    markup = getattr(method, "reply_markup", None)
    return markup if getattr(markup, "inline_keyboard", None) else None


def _message(bot, text, markup=None, message_id=1, from_bot=True) -> Message:
    user = User(id=BOT if from_bot else TG, is_bot=from_bot, first_name="x")
    return Message(message_id=message_id, date=datetime.now(timezone.utc), chat=Chat(id=TG, type="private"), from_user=user,
                   text=text, reply_markup=markup).as_(bot)


def _press(bot, data) -> CallbackQuery:
    return CallbackQuery(id="1", from_user=User(id=TG, is_bot=False, first_name="x"), chat_instance="c",
                         message=_message(bot, "вопрос"), data=data).as_(bot)


def _buttons(bot):
    markup = next(m.reply_markup for m in reversed(bot.sent) if method_markup(m))
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_actor_is_a_copy_and_the_original_stays():
    call = _press(FakeBot(), "x")
    actor = message_as_actor(call, "слова")
    assert (actor.from_user.id, actor.text, actor.chat.id) == (TG, "слова", TG)
    assert (call.message.from_user.id, call.message.text) == (BOT, "вопрос")


async def test_practice_button_leads_to_a_saved_work():
    bot = FakeBot()
    asked = _message(bot, WORDS, from_bot=False)
    with patch("core.utils.react", AsyncMock()):
        await intent_resolve.send_nexus_redirect(asked, WORDS, OWNER)
    practice = next(d for d in _buttons(bot) if d.startswith("redir_practice:"))

    parsed = {"title": "Разобрать старые записи", "repeat": "Нет", "deadline": None}
    with patch.object(work_preview, "_parse_work_text", AsyncMock(return_value=parsed)), \
         patch.object(work_preview, "get_effective_tz", AsyncMock(return_value=(3, ""))), \
         patch.object(work_preview, "get_user_tz", AsyncMock(return_value=3)):
        await intent_resolve.cb_redirect_practice(_press(bot, practice))
        save = next(d for d in _buttons(bot) if d.startswith("work_save:"))
        await work_preview.cb_work_save(_press(bot, save))

    assert [w.title for w in await PgWorksRepo().list_open(OWNER)] == ["Разобрать старые записи"]


@pytest.mark.parametrize("handler, prefix, kind, target", [
    (intent_resolve.cb_intent_practice, "intent_practice", "practice_or_nexus_pending", "arcana.handlers.works.handle_add_work"),
    (intent_resolve.cb_clarify_keep, "clarify_keep", "clarify_or_new_pending",
     "arcana.handlers.work_preview.handle_work_clarification"),
    (intent_resolve.cb_clarify_new, "clarify_new", "clarify_or_new_pending", "arcana.handlers.base.route_message"),
])
async def test_the_press_carries_the_presser_and_the_words(handler, prefix, kind, target):
    pending = {"slug": "s", "type": kind, "text": WORDS, "user_id": OWNER}
    with patch("arcana.pending_tarot.get_pending", AsyncMock(return_value=pending)), \
         patch("arcana.pending_tarot.delete_pending", AsyncMock()), patch(target, AsyncMock()) as went:
        await handler(_press(FakeBot(), f"{prefix}:s"))
    message = went.await_args.args[0]
    assert message.from_user.id == TG
    assert WORDS in (message.text, *went.await_args.args[1:])


async def test_unknown_menu_works_on_a_real_message():
    from core import pending_kv
    pending_kv.save(TG, base._PK_UNKNOWN, {"text": WORDS, "user_id": OWNER}, ttl=60)
    with patch("arcana.handlers.rituals.handle_add_ritual", AsyncMock()) as went:
        await base.on_arcana_unknown(_press(FakeBot(), f"aunk_ritual_{TG}"))
    assert went.await_args.args[0].from_user.id == TG and went.await_args.args[1:] == (WORDS, OWNER)


async def test_nexus_new_message_button_keeps_the_owner():
    from nexus.handlers import tasks
    tasks._pending_set(TG, {"title": "t", "_refine_text": WORDS})
    with patch("nexus.nexus_bot.process_text", AsyncMock()) as went:
        await tasks.task_refine_no(_press(FakeBot(), "task_refine_no"), user_id=OWNER)
    assert went.await_args.args[0].from_user.id == TG and went.await_args.kwargs["user_id"] == OWNER


def test_no_code_writes_into_a_telegram_message():
    """An assignment raises on a real object; the copy that message_as_actor returns must be used."""
    bad = []
    for top in ("arcana", "nexus", "core", "zarya"):
        for path in (REPO / top).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Attribute) and isinstance(t.value, ast.Attribute) and t.value.attr == "message"
                        and t.attr in ("text", "from_user", "chat", "caption") for t in node.targets):
                    bad.append(f"{path.relative_to(REPO)}:{node.lineno}")
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) \
                        and getattr(node.value.func, "id", "") == "message_as_actor":
                    bad.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert bad == []
