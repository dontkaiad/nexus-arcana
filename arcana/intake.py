"""A message to the router is kept as it came before any model reads it (ADR-0083). Without the model it waits under
«Разобрать N мыслей». A failure to keep never stops the reply, and no words go to the log."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from arcana.repos import thoughts_repo

logger = logging.getLogger("arcana.intake")

SORT = "athought:sort"
SAID = "🌒 Модель молчит. Мысль сохранила."
_watching: ContextVar[bool] = ContextVar("arcana_intake_watching", default=False)
_current: ContextVar = ContextVar("arcana_intake_current", default=None)


@dataclass
class Kept:
    user_id: str
    id: int
    state: str
    fresh: bool          # written by this message just now

    @property
    def done(self) -> bool:
        """A redelivery of a message that was already handled."""
        return not self.fresh and self.state == "placed"


def _quoted(message: Message) -> str:
    quoted = getattr(getattr(message, "reply_to_message", None), "text", None)
    return quoted.strip()[:100] if isinstance(quoted, str) else ""


def _photo(message: Message) -> Optional[str]:
    photo = getattr(message, "photo", None)
    file_id = getattr(photo[-1], "file_id", None) if isinstance(photo, list) and photo else None
    return file_id if isinstance(file_id, str) else None


async def keep(message: Message, user_id: str, words: str, source: str) -> Optional[Kept]:
    words = (words or "").strip()
    if not user_id or not words or words.startswith("/"):
        return None
    if not isinstance(message.message_id, int) or not isinstance(message.chat.id, int):
        return None          # not a message of Telegram: nothing to tell one from another
    try:
        sent = message.date if isinstance(message.date, datetime) else datetime.now(timezone.utc)
        thought_id, state, fresh = await thoughts_repo.put(
            user_id, int(message.chat.id), int(message.message_id), sent, source,
            getattr(message, "forward_origin", None) is not None, words, _quoted(message), _photo(message))
        return Kept(user_id, thought_id, state, fresh)
    except Exception as e:  # noqa: BLE001
        logger.warning("thought was not kept (%s)", type(e).__name__)
        return None


async def forget(kept: Optional[Kept]) -> None:
    """The message answered an open dialog, or was small talk."""
    if kept and kept.fresh:
        try:
            await thoughts_repo.drop(kept.user_id, kept.id)
        except Exception as e:  # noqa: BLE001
            logger.warning("thought was not dropped (%s)", type(e).__name__)


async def settle(kept: Optional[Kept], state: str) -> bool:
    """«placed»: the old path took it. «unsorted»: the model did not read it. False when it is not kept at all."""
    if not kept:
        return False
    try:
        thought = await thoughts_repo.get(kept.user_id, kept.id)
        if thought is None:
            return False
        if thought.text == thoughts_repo.SECRET_MARK:      # there are no words to sort later
            await thoughts_repo.asking(kept.user_id, kept.id, False)
            return False
        if thought.state != state:
            await thoughts_repo.move(kept.user_id, kept.id, thought.state, state)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("thought was not settled (%s)", type(e).__name__)
        return False


async def asking(is_asking: bool) -> None:
    """Marks the thought of the message in hand while the model is asked what it is: a restart then loses nothing."""
    kept = _current.get()
    if kept:
        try:
            await thoughts_repo.asking(kept.user_id, kept.id, is_asking)
        except Exception as e:  # noqa: BLE001
            logger.warning("thought was not marked (%s)", type(e).__name__)


@contextmanager
def watching(kept: Optional[Kept] = None) -> Iterator[None]:
    """While the router handles a message, a parse that the model did not answer is raised, not turned into «not understood»."""
    token, current = _watching.set(True), _current.set(kept)
    try:
        yield
    finally:
        _watching.reset(token)
        _current.reset(current)


def is_watching() -> bool:
    return _watching.get()


def asker(ask):
    """The model call of a parse: strict while the router watches, so «no answer» is not an empty answer."""
    async def call(*args, **kwargs):
        if _watching.get():
            kwargs["strict"] = True
        return await ask(*args, **kwargs)
    return call


def _thoughts(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} мысль"
    return f"{n} мысли" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} мыслей"


async def offer(message: Message, user_id: str, said: str = SAID) -> None:
    n = len(await thoughts_repo.waiting(user_id, int(message.chat.id)))
    if not n:
        return
    await message.answer(said, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"Разобрать {_thoughts(n)}", callback_data=SORT)]]))
