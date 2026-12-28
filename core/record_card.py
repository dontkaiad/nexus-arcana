"""One record, one short message (#693): the look of everything Nexus writes down, and its two buttons.

    <b>название</b>
    только то, что задано, через « · »

A task, a note, a fact, a purchase, a thing of the inventory and an expense are all built here."""
from __future__ import annotations

import logging
import re
from html import escape
from typing import Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger("core.record_card")
_LEADING_SIGN = re.compile(r"^[^\w«\"(]+")


def plain(label: str) -> str:
    """«🚗 Дорога и доставки» → «Дорога и доставки»: в строке фактов значков нет."""
    return _LEADING_SIGN.sub("", label or "").strip()


SHOWN_MAX = 200          # столько показывается от названия и от каждого значения; в базе текст целый


def _shown(text: str, most: int = SHOWN_MAX) -> str:
    text = text.strip()
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def record_card(title: str, *facts: Optional[str], shown: int = SHOWN_MAX) -> str:
    said = [escape(_shown(" ".join(str(f).split()), shown), quote=False) for f in facts if f and str(f).strip()]
    head = f"<b>{escape(_shown(title or '', shown), quote=False)}</b>"
    return head + ("\n" + " · ".join(said) if said else "")


def record_kb(undo: Optional[str] = None, edit: Optional[str] = None) -> Optional[InlineKeyboardMarkup]:
    """«↩️ Вернуть» и «✏️ Изменить»; чего нет, того нет и кнопки."""
    row = [InlineKeyboardButton(text=text, callback_data=data)
           for text, data in (("↩️ Вернуть", undo), ("✏️ Изменить", edit)) if data]
    return InlineKeyboardMarkup(inline_keyboard=[row]) if row else None


async def say_in_place(msg, text: str, markup=None, in_place: int = 0):
    """The reply to an answered question takes the place of the question; a new message only when it cannot."""
    if in_place:
        try:
            question = msg.model_copy(update={"message_id": in_place})
            return await question.edit_text(text, reply_markup=markup, parse_mode="HTML")
        except Exception as e:  # noqa: BLE001 — an old or deleted message cannot be edited
            logger.warning("edit in place failed (%s)", type(e).__name__)
    return await msg.answer(text, reply_markup=markup, parse_mode="HTML")


class Aside:
    """Stands for the message while code adds its remarks to a record: a plain remark is kept for the record's card,
    a question with buttons goes out as before."""

    def __init__(self, msg):
        self._msg = msg
        self.lines: list = []

    def __getattr__(self, name):
        return getattr(self._msg, name)

    async def answer(self, text, **kwargs):
        if kwargs.get("reply_markup") is None:
            self.lines.append(text)
            return None
        return await self._msg.answer(text, **kwargs)

    def under(self, card: str) -> str:
        return "\n".join([card, *self.lines])
