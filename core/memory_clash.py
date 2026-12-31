"""core/memory_clash.py — a new «люблю …» against what she must not or does not eat.

The check of a new write (`core/memory_write.py`) compares facts of one section, and «обожаю X» never meets «не ем Y» there:
other sections, other words, and only knowledge of the world says that X is made of Y. Here every new fact about her food or
likes is read by the cheap model next to all her allergies and dislikes, whatever their section and age.

Code decides who is compared and what may happen; the model only says which ban is touched and why. Nothing changes by itself:
the owner presses a button. An allergy has no button at all. It runs after the reply; a failure is logged and nothing is lost."""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from html import escape
from typing import Any, Awaitable, Callable, List, Optional

from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from core import memory_shelf as shelf
from core import models
from core.claude_client import ask_claude
from core.memory_bootstrap import RESTRICTION_SECTIONS
from core.memory_repeats import parse_json
from core.repos import pg_memory_proposals_repo as proposals
from core.repos import pg_memory_taxonomy_repo as taxonomy_repo

logger = logging.getLogger("core.memory_clash")

CALLBACK = "mc:"
TIMEOUT = 15.0
WHY_MAX = 120
# «обожаю X» does not say that X is food, so her likes are read too; sections of other people and of cats never are
CHECKED = {"food.likes", "food.general", "interests.likes", "interests.general", "about.general"}
_ALLERGY = re.compile(r"аллерг|непереносим", re.I)
_SEVERAL = re.compile(r"[,;:/]|\sи(?:ли)?\s", re.I)         # a list of bans in one record: never retired for one of them

SYSTEM = """Кай сказала о себе новое. Ниже — её аллергии и то, что она не ест и не пьёт.
Найди записи, которым новое противоречит: она ест, пьёт или любит то, что запрещено, или то, в чём это обычно есть в составе.
Новое не про еду и питьё, или состав обычно без этого — пустой список. Не додумывай редкие рецепты и следы.
why — коротко, что в чём: «в твороге молоко».
Ответ — только JSON: [{"id": 12, "why": "в твороге молоко"}] или []"""


@dataclass
class Clash:
    ban_id: int
    ban: str
    new_id: int
    new: str
    why: str
    allergy: bool

    @property
    def single(self) -> bool:
        return not _SEVERAL.search(self.ban)


async def ask_model(system: str, user: str) -> str:
    return await ask_claude(user, system=system, model=models.HAIKU_NEW, role="parse", temperature=0, max_tokens=300,
                            strict=True, label="memory_clash")


def _bans(user_id: str) -> List[shelf.ShelfFact]:
    from core.memory_map import scope
    return [f for f in shelf.fetch(user_id, shelf.Subject("self"), scope(), ["food", "health"])
            if f"{f.topic}.{f.section}" in RESTRICTION_SECTIONS and f.offer_unasked]


async def _find(user_id: str, memory_id: int) -> Optional[Clash]:
    where = await asyncio.to_thread(taxonomy_repo.section_of, user_id, memory_id)
    if not where or where[0] not in CHECKED:
        return None
    new = await asyncio.to_thread(taxonomy_repo.fact, user_id, memory_id)
    bans = {f.id: f for f in await asyncio.to_thread(_bans, user_id) if f.id != memory_id}
    if not new or not bans:
        return None
    asked = f"Новое: {new.fact_text}\n\nНе ест, не пьёт, аллергии:\n" + "\n".join(f"id {i}: {f.text}" for i, f in bans.items())
    answer = parse_json(await ask_model(SYSTEM, asked), "[")
    found = []
    for item in answer if isinstance(answer, list) else []:
        try:
            ban = bans[int(item["id"])]
            why = " ".join(str(item.get("why") or "").split())[:WHY_MAX]
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        found.append(Clash(ban.id, ban.text, memory_id, new.fact_text, why,
                           ban.section == "allergies" or bool(_ALLERGY.search(ban.text))))
    return min(found, key=lambda c: not c.allergy, default=None)              # one question, an allergy first


async def find(user_id: str, memory_id: Any) -> Optional[Clash]:
    """The ban a fact just written goes against, or None. Never raises; the log has the class of the error only."""
    try:
        return await asyncio.wait_for(_find(user_id, int(memory_id)), TIMEOUT)
    except Exception as e:  # noqa: BLE001
        logger.warning("memory clash check failed (%s)", type(e).__name__)
        return None


# ── the question ─────────────────────────────────────────────────────────────

def said(c: Clash) -> str:
    why = escape(c.why[:1].upper() + c.why[1:].rstrip(".")) + ". " if c.why else ""
    pair = f"Новое: <b>{escape(c.new)}</b>\nЗаписано раньше: <b>{escape(c.ban)}</b>\n{why}"
    if c.allergy:
        return f"⚠️ Осторожно, это про аллергию.\n{pair}Обе записи на месте, аллергию не трогаю."
    return f"🤔 Не сходится.\n{pair}Как правильно?"


def buttons(c: Clash) -> Optional[dict]:
    if c.allergy:
        return None

    def one(text: str, letter: str) -> list:
        return [{"text": text, "callback_data": f"{CALLBACK}{letter}:{c.ban_id}:{c.new_id}"}]

    return {"inline_keyboard": [one("Это исключение", "x"), *([one("Это уже ем", "e")] if c.single else []),
                                one("Оставить как есть", "k")]}


async def ask(user_id: str, memory_id: Any, send: Callable[[str, Optional[dict]], Awaitable[Any]]) -> None:
    """Checks the fact and asks the owner through `send(html, keyboard)`. Never raises."""
    c = await find(user_id, memory_id)
    if c is None:
        return
    try:
        await send(said(c), buttons(c))
    except Exception as e:  # noqa: BLE001
        logger.warning("memory clash question failed (%s)", type(e).__name__)


async def ask_under(message, user_id: str, memory_id: Any) -> None:
    """The same as a message of the chat."""
    async def send(text: str, keyboard: Optional[dict]) -> None:
        await message.answer(text, reply_markup=InlineKeyboardMarkup.model_validate(keyboard) if keyboard else None)

    await ask(user_id, memory_id, send)


_later: set = set()


def later(tg_id: int, user_id: str, memory_id: Any) -> None:
    """For the Mini App and MCP: the save does not wait, the question comes to the owner's chat."""
    from core.bot_notify import notify_user

    async def send(text: str, keyboard: Optional[dict]) -> None:
        await notify_user(tg_id, text, "nexus", reply_markup=keyboard)

    task = asyncio.get_running_loop().create_task(ask(user_id, memory_id, send))
    _later.add(task)
    task.add_done_callback(_later.discard)


# ── the answer ───────────────────────────────────────────────────────────────

async def _decide(user_id: str, letter: str, ban_id: int, new_id: int) -> tuple:
    """→ (what to say, the keyboard of the undo)."""
    from core import memory_proposal_ui, memory_write
    from core.repos.memory_repo import MemoryRepo
    if letter == "k":
        return "Оставлены обе записи", None
    if letter == "b":
        back = await MemoryRepo().set_active([str(ban_id)], True, user_id=user_id)
        return ("↩️ Запрет снова действует" if back else "Не найдено"), None
    ban = next((f for f in await asyncio.to_thread(_bans, user_id) if f.id == ban_id), None)
    new = await asyncio.to_thread(proposals.live_text, user_id, new_id)
    if ban is None or new is None:
        return "Записи уже менялись, ничего не трогаю", None
    if ban.section == "allergies" or _ALLERGY.search(ban.text):
        return "Это аллергия, её не трогаю", None
    if letter == "x":
        note = f"(исключение: {new})"
        if note in ban.text:
            return "Уже записано", None
        merged = f"{ban.text} {note}"
        proposal = await asyncio.to_thread(proposals.apply_detail, user_id, ban_id, ban.text, merged, new)
        if not proposal:
            return "Записи уже менялись, ничего не трогаю", None
        await memory_write.reindex(user_id, [ban_id])
        return f"✅ Записано: {merged}", {"inline_keyboard": memory_proposal_ui.rows(proposal)}
    if _SEVERAL.search(ban.text):
        return "Там несколько запретов, целиком не убираю", None
    await MemoryRepo().set_active([str(ban_id)], False, user_id=user_id)
    return f"✅ Больше не запрет: {ban.text}", {"inline_keyboard": [[
        {"text": "↩️ Отменить", "callback_data": f"{CALLBACK}b:{ban_id}:{new_id}"}]]}


async def on_callback(call: CallbackQuery) -> None:
    from core.user_manager import get_user_id
    parts = (call.data or "").split(":")
    user_id = await get_user_id(call.from_user.id)
    if len(parts) != 4 or parts[1] not in "xekb" or not user_id:
        await call.answer()
        return
    try:
        words, keyboard = await _decide(user_id, parts[1], int(parts[2]), int(parts[3]))
    except Exception as e:  # noqa: BLE001
        logger.warning("memory clash answer failed (%s)", type(e).__name__)
        await call.answer("⚠️ Не получилось")
        return
    await call.answer()
    if call.message:
        await call.message.edit_text(f"{call.message.html_text}\n\n{escape(words)}",
                                     reply_markup=InlineKeyboardMarkup.model_validate(keyboard) if keyboard else None)


def register(router) -> None:
    router.callback_query(F.data.startswith(CALLBACK))(on_callback)
