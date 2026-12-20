"""core/memory_proposal_ui.py — the buttons under a change of Memory (ADR-0058 §6), shared by Nexus, Arcana, MCP and the
Mini App: «↩️ Отменить» for what was done at once, «Объединить / Оставить отдельно» for what waits for the owner."""
from __future__ import annotations

import logging
from html import escape
from typing import List

from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

logger = logging.getLogger("core.memory_proposal_ui")
CALLBACK = "mp:"
_ACTIONS = {"u": "undo", "k": "keep", "m": "merge", "s": "separate"}
_DONE = {"undo": "↩️ Отменено", "keep": "Оставлены оба факта", "merge": "✅ Объединено", "separate": "Оставлены отдельно"}
_WORDS = {"already": "Уже решено", "not_found": "Не найдено", "changed_since": "Факт уже менялся, кнопка не сработала"}


def rows(proposal_id: int, *, ask: bool = False, replaced: bool = False) -> List[list]:
    """Rows of the inline keyboard as Bot API dicts (the MCP and Mini App messages are sent this way)."""
    def button(text: str, action: str) -> dict:
        return {"text": text, "callback_data": f"{CALLBACK}{action}:{int(proposal_id)}"}
    if ask:
        return [[button("🔗 Объединить", "m"), button("Оставить отдельно", "s")]]
    if replaced:
        return [[button("↩️ Отменить", "u"), button("Оставить отдельно", "k")]]
    return [[button("↩️ Отменить", "u")]]


def keyboard(written: dict) -> dict | None:
    """The keyboard for the result of a write (`core.memory.parse_and_store`); None — nothing to decide."""
    out = []
    if written.get("proposal_id"):
        out = rows(written["proposal_id"], ask=bool(written.get("ask_merge")), replaced=written.get("outcome") == "replace")
    # written on the owner without asking: a new row can be taken back (a change of an old fact has its own undo above)
    if written.get("assumed") and written.get("outcome") == "new" and written.get("memory_id"):
        out = out + [[{"text": "↩️ Отменить", "callback_data": f"mr:undo:{int(written['memory_id'])}"}]]
    return {"inline_keyboard": out} if out else None


def markup(written: dict):
    data = keyboard(written)
    return InlineKeyboardMarkup.model_validate(data) if data else None


def note(written: dict) -> str:
    """The message of a write that changed or questions an older fact (HTML); empty — an ordinary write."""
    fact, old = escape(written.get("fact") or ""), escape(written.get("old_fact") or "")
    if written.get("outcome") == "detail":
        return f"🧠 Добавлено к тому, что уже было:\n<b>{fact}</b>\nбыло: {old}"
    if written.get("outcome") == "replace":
        return f"🔄 Обновлено: <b>{fact}</b>\nбыло (ушло в историю): {old}"
    if written.get("ask_merge"):
        return f"🧠 Записано: <b>{fact}</b>\n≈ похоже на #{int(written['similar_to'])}: {old}"
    return ""


async def tell(tg_id: int, stored) -> None:
    """A card of the Mini App changed or questioned an older fact: the buttons go to the owner's chat.
    `stored` — `core.memory_write.Stored`."""
    if not stored.proposal_id:
        return
    written = {"fact": stored.fact, "old_fact": stored.old_fact, "outcome": stored.outcome, "ask_merge": stored.ask,
               "similar_to": stored.similar_to, "proposal_id": stored.proposal_id}
    try:
        from core.bot_notify import notify_user
        await notify_user(tg_id, note(written), "nexus", reply_markup=keyboard(written))
    except Exception:  # noqa: BLE001 — the write is done
        logger.warning("proposal notify failed")


async def on_callback(call: CallbackQuery) -> None:
    from core import memory_write
    from core.user_manager import get_user_id
    _, letter, proposal_id = call.data.split(":", 2)
    action = _ACTIONS.get(letter)
    user_id = await get_user_id(call.from_user.id)
    if not action or not user_id:
        await call.answer()
        return
    try:
        outcome = await memory_write.answer(user_id, int(proposal_id), action)
    except Exception:  # noqa: BLE001
        await call.answer("⚠️ Не получилось")
        return
    words = _DONE[action] if outcome == "done" else _WORDS[outcome]
    await call.answer(words)
    if call.message and outcome != "not_found":
        # under an MCP write there are two keyboards: only the row of this proposal goes away
        left = [row for row in (call.message.reply_markup.inline_keyboard if call.message.reply_markup else [])
                if not any((b.callback_data or "").startswith(CALLBACK) for b in row)]
        await call.message.edit_text(f"{call.message.html_text}\n\n{words}",
                                     reply_markup=InlineKeyboardMarkup(inline_keyboard=left) if left else None)


def register(router) -> None:
    router.callback_query(F.data.startswith(CALLBACK))(on_callback)
