"""One record, one short message (#693): the look of everything Nexus writes down, and its two buttons.

    <b>название</b>
    только то, что задано, через « · »

A task, a note, a fact, a purchase, a thing of the inventory and an expense are all built here."""
from __future__ import annotations

import re
from html import escape
from typing import Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

_LEADING_SIGN = re.compile(r"^[^\w«\"(]+")


def plain(label: str) -> str:
    """«🚗 Дорога и доставки» → «Дорога и доставки»: в строке фактов значков нет."""
    return _LEADING_SIGN.sub("", label or "").strip()


SHOWN_MAX = 200          # столько показывается от названия и от каждого значения; в базе текст целый


def _shown(text: str) -> str:
    text = text.strip()
    return text if len(text) <= SHOWN_MAX else text[:SHOWN_MAX - 1].rstrip() + "…"


def record_card(title: str, *facts: Optional[str]) -> str:
    said = [escape(_shown(" ".join(str(f).split())), quote=False) for f in facts if f and str(f).strip()]
    head = f"<b>{escape(_shown(title or ''), quote=False)}</b>"
    return head + ("\n" + " · ".join(said) if said else "")


def record_kb(undo: Optional[str] = None, edit: Optional[str] = None) -> Optional[InlineKeyboardMarkup]:
    """«↩️ Вернуть» и «✏️ Изменить»; чего нет, того нет и кнопки."""
    row = [InlineKeyboardButton(text=text, callback_data=data)
           for text, data in (("↩️ Вернуть", undo), ("✏️ Изменить", edit)) if data]
    return InlineKeyboardMarkup(inline_keyboard=[row]) if row else None
