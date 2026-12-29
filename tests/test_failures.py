"""A handler that fails is never silent (#566). Real aiogram dispatcher and objects, no network; every word is invented."""
from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timezone

import pytest
from aiogram import Dispatcher, F
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage, SetMessageReaction
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from core import failures, ops_alert
from core.config import config

OWNER, BOT = 5531, 999
REPO = pathlib.Path(__file__).resolve().parents[1]


class FakeBot:
    id = BOT

    def __init__(self):
        self.sent = []

    async def __call__(self, method, request_timeout=None):
        self.sent.append(method)
        return True

    async def me(self):
        return User(id=BOT, is_bot=True, first_name="b", username="Some_Test_Bot")

    async def set_message_reaction(self, **kw):
        return await self(SetMessageReaction(**kw))

    def texts(self):
        return [m.text for m in self.sent if getattr(m, "text", None)]


def _message(words, *, who=OWNER, kind="private", to=None):
    reply = Message(message_id=6, date=datetime.now(timezone.utc), chat=Chat(id=who, type=kind),
                    from_user=User(id=to, is_bot=to == BOT, first_name="y"), text="раньше") if to else None
    return Message(reply_to_message=reply, message_id=7, date=datetime.now(timezone.utc), chat=Chat(id=who, type=kind),
                   from_user=User(id=who, is_bot=False, first_name="x"), text=words)


async def _feed(bot, *, exc, guests=False, message=None, press=None):
    dp = Dispatcher()
    failures.install(dp, "nexus", guests=guests)

    @dp.message(F.text)
    async def broken(msg):
        raise exc

    @dp.callback_query()
    async def broken_button(call):
        raise exc

    await dp.feed_update(bot, Update(update_id=1, message=message, callback_query=press))


@pytest.fixture(autouse=True)
def alerts(monkeypatch):
    sent = []

    async def send(bot, emoji, word, title="", body="", **kw):
        sent.append((bot, title, body))

    monkeypatch.setattr(ops_alert, "send_alert", send)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    return sent


async def test_a_failed_message_is_told_with_her_words(alerts):
    bot = FakeBot()
    await _feed(bot, exc=RuntimeError("secret detail"), message=_message("купить <свечи>"))
    assert bot.texts() == ["🤡 Не получилось.\nТвои слова:\nкупить &lt;свечи&gt;"]
    assert [m.reaction[0].emoji for m in bot.sent if getattr(m, "reaction", None)] == ["🤡"]
    bot_key, title, body = alerts[0]
    assert bot_key == "nexus" and "RuntimeError" in body and "test_failures.py" in body
    assert "secret" not in title + body and "свечи" not in title + body


async def test_a_failed_button_is_told(alerts):
    bot = FakeBot()
    press = CallbackQuery(id="1", chat_instance="c", data="x", message=_message("под кнопкой"),
                          from_user=User(id=OWNER, is_bot=False, first_name="x"))
    await _feed(bot, exc=KeyError("k"), press=press)
    assert bot.texts() == [failures.FAILED_PRESS] and len(alerts) == 1


async def test_a_guest_gets_no_technical_marks_and_a_group_no_words():
    bot = FakeBot()
    await _feed(bot, exc=RuntimeError("x"), guests=True, message=_message("хочу в субботу", who=42, kind="group", to=BOT))
    assert bot.texts() == [failures.FAILED_GUEST]
    assert not [m for m in bot.sent if getattr(m, "reaction", None)]


@pytest.mark.parametrize("words,to,told", [("как дела", None, False), ("как дела", 43, False), ("напиши @other_bot", None, False),
                                           ("как дела", BOT, True), ("@some_test_bot слоты", None, True), ("/slots", None, True)])
async def test_in_a_group_only_who_spoke_to_the_bot_hears_of_a_failure(alerts, words, to, told):
    bot = FakeBot()
    await _feed(bot, exc=RuntimeError("x"), guests=True, message=_message(words, who=42, kind="supergroup", to=to))
    assert bool(bot.texts()) is told and len(alerts) == 1


async def test_a_stranger_of_nexus_gets_nothing(alerts):
    bot = FakeBot()
    await _feed(bot, exc=RuntimeError("x"), message=_message("привет", who=42))
    assert bot.sent == [] and len(alerts) == 1


async def test_a_network_blip_is_left_to_its_own_counter(alerts):
    bot = FakeBot()
    blip = TelegramNetworkError(method=SendMessage(chat_id=1, text="x"), message="Request timeout error")
    with pytest.raises(TelegramNetworkError):
        await _feed(bot, exc=blip, message=_message("купить свечи"))
    assert bot.sent == [] and alerts == []


@pytest.mark.parametrize("path,needle", [("nexus/nexus_bot.py", 'failures.install(dp, "nexus")'),
                                         ("arcana/bot.py", 'failures.install(dp, "arcana")'),
                                         ("zarya/bot.py", 'failures.install(dp, "zarya", guests=True)')])
def test_each_of_the_three_bots_has_the_handler(path, needle):
    assert needle in (REPO / path).read_text(encoding="utf-8")


def _installed_by(path):
    """The arguments of the `failures.install` call as the bot file has them."""
    call = next(n for n in ast.walk(ast.parse((REPO / path).read_text(encoding="utf-8")))
                if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "install"
                and getattr(n.func.value, "id", "") == "failures")
    return ast.literal_eval(call.args[1]), {k.arg: ast.literal_eval(k.value) for k in call.keywords}


@pytest.mark.parametrize("path,line", [("nexus/nexus_bot.py", "🤡 Не получилось."), ("arcana/bot.py", "🤡 Не получилось."),
                                       ("zarya/bot.py", failures.FAILED_GUEST)])
async def test_a_failed_handler_answers_with_a_line_in_each_of_the_three_bots(alerts, path, line):
    bot_key, kwargs = _installed_by(path)
    dp, bot = Dispatcher(), FakeBot()
    failures.install(dp, bot_key, **kwargs)

    @dp.message(F.text)
    async def broken(msg):
        raise RuntimeError("x")

    await dp.feed_update(bot, Update(update_id=1, message=_message("хочу свечи")))
    assert len(bot.texts()) == 1 and bot.texts()[0].startswith(line) and alerts[0][0] == bot_key


SEEN_FIRST = {"nexus/handlers/lists.py": ["handle_list_buy", "handle_list_done", "handle_list_check", "handle_list_subtask",
                                          "handle_list_inv_add", "handle_list_inv_update"]}


@pytest.mark.parametrize("path,name", [(p, n) for p, names in SEEN_FIRST.items() for n in names])
def test_a_handler_does_not_say_done_before_it_has_done_anything(path, name):
    tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    first = next(n for n in sorted((c for c in ast.walk(fn) if isinstance(c, ast.Call)), key=lambda c: c.lineno)
                 if getattr(n.func, "id", "") == "react")
    assert first.args[1].value == "👀"
