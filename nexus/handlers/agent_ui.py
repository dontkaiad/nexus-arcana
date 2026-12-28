"""Buttons of the agent's replies, the rules made of her answers and the pile «Не разобрано»."""
from __future__ import annotations

import logging
from html import escape

from aiogram import Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from core.utils import message_as_actor
from nexus.agent import act, live
from nexus.repos import agent_repo

logger = logging.getLogger("nexus.agent")

router = Router()


def _rules_keyboard(rules: list) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✖️ {r['text']}"[:60], callback_data=f"{live.CB}:r:{r['id']}")] for r in rules])


async def show_rules(msg: Message, user_id: str) -> None:
    rules = await agent_repo.list_rules(user_id)
    if not rules:
        await msg.answer("Правил пока нет: они появляются из твоих ответов и «Не туда».")
        return
    lines = "\n".join(f"· {escape(r['text'])}" for r in rules)
    await msg.answer(f"Правила из твоих ответов (нажми, чтобы убрать):\n{lines}"[:live.REPLY_MAX],
                     reply_markup=_rules_keyboard(rules))


async def show_unsorted(msg: Message, user_id: str) -> None:
    texts = await agent_repo.unsorted(user_id)
    if not texts:
        await msg.answer("«Не разобрано» пусто.")
        return
    lines = "\n".join(f"· {escape(' '.join(t.split())[:150])}" for t in texts)
    n = await agent_repo.waiting(user_id) if live.enabled() else 0
    await msg.answer(f"Не разобрано:\n{lines}"[:live.REPLY_MAX], reply_markup=live.sort_keyboard(n) if n else None)


async def _press(call: CallbackQuery, user_id: str) -> None:
    _, verb, ref, *rest = call.data.split(":")
    ref = int(ref)
    if verb == "r":
        await agent_repo.delete_rule(user_id, ref)
        rules = await agent_repo.list_rules(user_id)
        await call.message.edit_reply_markup(reply_markup=_rules_keyboard(rules) if rules else None)
        await call.answer("Убрал")
        return
    if verb in ("s", "n"):
        await call.answer()
        await call.message.edit_reply_markup(reply_markup=None)
        if verb == "s":
            await live.sort_waiting(message_as_actor(call, ""), user_id)
        return
    if verb == "e":                                      # «Изменить»: «Не туда» живёт здесь (#693)
        await call.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [live._button("Не туда", "w", ref)], [live._button("← Назад", "k", ref)]]))
        await call.answer("Или ответь на это сообщение: что поменять.")
        return
    if verb == "k":
        await call.message.edit_reply_markup(reply_markup=await live._record_keyboard(user_id, ref))
        await call.answer()
        return
    if verb == "w":
        await call.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"{live.CB}:p:{ref}:{code}")]
            for code, (label, _kind) in live.PLACES.items()]))
        await call.answer()
        return
    thought = await agent_repo.get(user_id, ref)          # bound to the owner: another's number finds nothing
    if thought is None:
        await call.answer("Не нашёл эту запись")
        return
    actor = message_as_actor(call, thought.text)
    if verb == "o" and rest:                              # one record of several: the others stay
        done, stayed = await act.undo(user_id, ref, call.from_user.id, only=int(rest[0]))
        if stayed:
            await call.answer("Не вернулось")
            await call.message.answer(live.not_all_back(done, stayed))
            return
        keyboard = await live._record_keyboard(user_id, ref)
        asked = [row for row in getattr(call.message.reply_markup, "inline_keyboard", None) or []
                 if str(row[0].callback_data).startswith(f"{live.CB}:a:")]          # the open question keeps its buttons
        if asked:
            keyboard = InlineKeyboardMarkup(inline_keyboard=asked + (keyboard.inline_keyboard if keyboard else []))
        if keyboard is None:
            await agent_repo.move(user_id, ref, "undone", frm=("new", "placed", "asked", "unsorted"))
        await call.message.edit_reply_markup(reply_markup=keyboard)
        await call.answer("↩️ Вернул" if done else "Уже вернул")
        return
    if verb == "u":
        done, stayed = await act.undo(user_id, ref, call.from_user.id)
        if stayed:
            await call.answer("Не всё вернулось")
            await call.message.answer(live.not_all_back(done, stayed))
            return
        await agent_repo.move(user_id, ref, "undone", frm=("new", "placed", "asked", "unsorted"))
        await call.message.edit_reply_markup(reply_markup=None)
        await call.answer("↩️ Вернул" if done else "Уже вернул")
        return
    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)
    if verb == "p" and rest and rest[0] in live.PLACES:
        await live.place(actor, user_id, ref, rest[0], in_place=call.message.message_id)
    elif verb == "a" and rest:
        options = (thought.result or {}).get("options") or []
        if int(rest[0]) < len(options):
            await live.answer(actor, user_id, ref, options[int(rest[0])])


@router.callback_query(lambda c: c.data and c.data.startswith(f"{live.CB}:"))
async def on_button(call: CallbackQuery, user_id: str = "") -> None:
    try:
        await _press(call, user_id)
    except Exception as e:  # noqa: BLE001 — a press is never silent
        logger.warning("agent button failed (%s)", type(e).__name__)
        await call.message.answer("Не получилось. Нажми ещё раз.")
