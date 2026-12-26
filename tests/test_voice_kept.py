"""A voice message that could not be transcribed is kept and read later (#644). Every word here is invented."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, User, Voice

from core import voice, voice_kept
from core.config import config


class Bot:
    id = 1

    def __init__(self):
        self.said = []

    async def __call__(self, method, request_timeout=None):
        self.said.append(method.text)
        return None


def message(bot, message_id=7):
    who = User(id=55, is_bot=False, first_name="x")
    chat = Chat(id=55, type="private")
    asked = Message(message_id=1, date=datetime.now(timezone.utc), chat=chat, text="вопрос",
                    from_user=User(id=1, is_bot=True, first_name="b"))
    return Message(message_id=message_id, date=datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc), chat=chat, from_user=who,
                   voice=Voice(file_id="f", file_unique_id="u", duration=3), reply_to_message=asked).as_(bot)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path / "voice_kept"


async def retry(bot, handle):
    return await voice_kept.retry(bot, handle, expired="истекло", unheard="тихо")


async def test_it_waits_while_the_service_is_down_and_is_read_once_when_it_is_back(folder, monkeypatch):
    bot, handle = Bot(), AsyncMock()
    assert voice_kept.keep(message(bot), b"sound", user_id="owner", seconds=3)
    monkeypatch.setattr(voice, "transcribe", AsyncMock(side_effect=voice.Failed()))
    assert await retry(bot, handle) == 0 and len(os.listdir(folder)) == 2
    monkeypatch.setattr(voice, "transcribe", AsyncMock(return_value="полить фикус"))
    assert await retry(bot, handle) == 1
    msg, words, user_id = handle.await_args.args
    assert (words, user_id, msg.message_id, msg.date.year) == ("полить фикус", "owner", 7, 2026)
    assert msg.reply_to_message.from_user.is_bot and msg.bot is bot
    assert os.listdir(folder) == [] and await retry(bot, handle) == 0


async def test_a_recording_does_not_outlive_its_time(folder, monkeypatch):
    bot, handle = Bot(), AsyncMock()
    voice_kept.keep(message(bot), b"sound", user_id="owner", seconds=3)
    now = voice_kept.time.time()
    monkeypatch.setattr(voice_kept.time, "time", lambda: now + voice_kept.KEEP_SEC + 1)
    await retry(bot, handle)
    assert os.listdir(folder) == [] and bot.said == ["истекло"]
    handle.assert_not_awaited()


async def test_words_are_not_lost_when_what_follows_fails(folder, monkeypatch):
    bot = Bot()
    voice_kept.keep(message(bot), b"sound", user_id="owner", seconds=3)
    monkeypatch.setattr(voice, "transcribe", AsyncMock(return_value="полить фикус"))
    await retry(bot, AsyncMock(side_effect=RuntimeError))
    assert os.listdir(folder) == [] and "полить фикус" in bot.said[-1]


async def test_there_is_a_limit_to_what_is_kept(monkeypatch):
    monkeypatch.setattr(voice_kept, "MAX_KEPT", 1)
    assert voice_kept.keep(message(Bot()), b"s", user_id="o", seconds=1)
    assert not voice_kept.keep(message(Bot(), 8), b"s", user_id="o", seconds=1)


async def test_only_a_missing_key_reads_as_not_configured(monkeypatch):
    monkeypatch.setattr(config, "openai_key", "")
    assert await voice.transcribe(b"x", seconds=1) is None


@pytest.mark.parametrize("failed,answer", [(True, "сохранил"), (False, "не настроены")])
async def test_what_nexus_says(folder, monkeypatch, failed, answer):
    from unittest.mock import MagicMock

    from nexus import nexus_bot
    monkeypatch.setattr(voice, "transcribe", AsyncMock(side_effect=voice.Failed()) if failed
                        else AsyncMock(return_value=None))
    monkeypatch.setattr("nexus.handlers.utils.react", AsyncMock())
    bot = Bot()
    msg = MagicMock()
    msg.chat.id, msg.message_id, msg.forward_origin = 55, 9, None
    msg.model_dump_json.return_value = "{}"
    msg.voice.duration, msg.answer = 3, AsyncMock()
    msg.bot.get_file = AsyncMock(return_value=MagicMock(file_path="x.ogg"))
    msg.bot.download_file = AsyncMock(return_value=MagicMock(read=lambda: b"sound"))
    await nexus_bot.handle_voice(msg, user_id="owner")
    assert answer in msg.answer.await_args.args[0] and bot.said == []
    assert folder.exists() == failed
