"""core/voice_kept.py — a voice message that could not be transcribed is kept and read later (#644).

The recording and the message it came in lie in data/ (the bot's own volume) no longer than KEEP_SEC, and go away as soon
as their words are known. A scheduled pass tries them again, oldest first, and stops at the first that still fails.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Awaitable, Callable, List

from aiogram.types import Message

from core import voice
from core.data_paths import data_db_path

logger = logging.getLogger("core.voice_kept")

KEEP_SEC = 48 * 3600
MAX_KEPT = 30
EVERY_SEC = 5 * 60


def _dir() -> str:
    path = data_db_path("voice_kept")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _items() -> List[str]:
    """Paths without the extension, oldest first."""
    folder = _dir()
    metas = [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".json")]
    return [p[:-5] for p in sorted(metas, key=os.path.getmtime)]


def _drop(path: str) -> None:
    for ext in (".json", ".ogg"):
        try:
            os.remove(path + ext)
        except FileNotFoundError:
            pass


def keep(msg: Message, audio: bytes, *, user_id: str, seconds: int) -> bool:
    """False when it could not be kept: then the sender has to be asked to send it again."""
    try:
        if len(_items()) >= MAX_KEPT:
            return False
        path = os.path.join(_dir(), f"{msg.chat.id}_{msg.message_id}")
        with open(path + ".ogg", "wb") as f:
            f.write(audio)
        with open(path + ".json", "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "user_id": user_id, "seconds": seconds,
                       "message": msg.model_dump_json(exclude_unset=True, by_alias=True)}, f)
        return True
    except Exception as e:  # noqa: BLE001 — only the class: the message holds their words
        logger.warning("voice not kept (%s)", type(e).__name__)
        return False


async def retry(bot, handle: Callable[[Message, str, str], Awaitable[None]], *, expired: str, unheard: str) -> int:
    """`handle(msg, words, user_id)` is called once for a recording that could be read now. Never raises."""
    done = 0
    try:
        for path in _items():
            try:
                with open(path + ".json", encoding="utf-8") as f:
                    meta = json.load(f)
                msg = Message.model_validate_json(meta["message"]).as_(bot)
                if time.time() - meta["at"] > KEEP_SEC:
                    _drop(path)
                    await msg.reply(expired)
                    continue
                with open(path + ".ogg", "rb") as f:
                    audio = f.read()
            except Exception as e:  # noqa: BLE001
                logger.warning("kept voice unreadable (%s)", type(e).__name__)
                _drop(path)
                continue
            try:
                words = await voice.transcribe(audio, seconds=meta["seconds"])
            except voice.Failed:
                break                                      # still down: the rest wait too
            if words is None:
                break
            _drop(path)                                    # before the work: never handled twice
            if not words:
                await msg.reply(unheard)
                continue
            try:
                await handle(msg, words, meta["user_id"])
                done += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("kept voice not handled (%s)", type(e).__name__)
                from core.tg_send import send_long
                await send_long(msg, f"🎤 Слова из того голосового: «{words}»")
    except Exception as e:  # noqa: BLE001
        logger.warning("voice retry failed (%s)", type(e).__name__)
    return done
