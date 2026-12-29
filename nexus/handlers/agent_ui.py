"""Buttons of the agent's replies, the rules made of her answers and the pile «Не разобрано»."""
from __future__ import annotations

import logging
import re
from html import escape

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from core.record_card import plain
from core.utils import message_as_actor
from nexus.agent import act, live
from nexus.repos import agent_repo
from nexus.repos.notes_repo import NotesRepo

logger = logging.getLogger("nexus.agent")

router = Router()
_notes = NotesRepo()
_NOTE_LINE = re.compile(r"^заметка(?::.*)?$", re.MULTILINE)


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


# a press that Telegram has nothing to do about: the same keyboard twice, or an answer to a press made before a restart
_HARMLESS = ("message is not modified", "query is too old", "query ID is invalid")


async def _quiet(sending) -> None:
    try:
        await sending
    except TelegramBadRequest as e:
        if not any(x in str(e) for x in _HARMLESS):
            raise


async def _toast(call: CallbackQuery, text: str = "") -> None:
    await _quiet(call.answer(text))


async def _markup(call: CallbackQuery, keyboard) -> None:
    await _quiet(call.message.edit_reply_markup(reply_markup=keyboard))


TAGS_SHOWN = 10


async def _only_note(user_id: str, thought_id: int):
    """The note, when the thought left exactly one record and it is a note."""
    left = await agent_repo.standing(user_id, thought_id)
    return await _notes.get_own(left[0]["ref"], user_id) if len(left) == 1 and left[0]["kind"] == "note" else None


async def _tag_rows(user_id: str, thought_id: int) -> list:
    """Her tags under a note: the ones it has are ticked and stand first, then the most used."""
    note = await _only_note(user_id, thought_id)
    if note is None:
        return []
    tags = sorted(await _notes.tags_by_use(user_id), key=lambda t: t[1] not in note.tags)[:TAGS_SHOWN]
    buttons = [live._button(f"{'✓ ' if code in note.tags else ''}{code}", "t", thought_id, tag_id) for tag_id, code in tags]
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


async def _turn_tag(call: CallbackQuery, user_id: str, thought_id: int, tag_id: int) -> None:
    note = await _only_note(user_id, thought_id)
    code = dict(await _notes.tags_by_use(user_id)).get(tag_id)
    if note is None or code is None:
        await _toast(call, "Не нашёл эту запись")
        return
    tags = [t for t in note.tags if t != code] if code in note.tags else [*note.tags, code]
    if not tags:
        await _toast(call, "Хотя бы один тег нужен: сначала поставь другой")
        return
    # the way back stays open: it is still the same record of the agent
    await _notes.update_tags(note.id, tags, user_id, hers=False)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[*await _tag_rows(user_id, thought_id), [live._button("📂 Переложить", "w", thought_id)],
                                                     [live._button("← Готово", "k", thought_id)]])
    said = _NOTE_LINE.sub(lambda _: "заметка: " + escape(", ".join(plain(t) for t in tags)), call.message.html_text or "", count=1)
    await _quiet(call.message.edit_text(said, reply_markup=keyboard, parse_mode="HTML"))
    await _toast(call)


async def _press(call: CallbackQuery, user_id: str) -> None:
    _, verb, ref, *rest = call.data.split(":")
    ref = int(ref)
    if verb == "r":
        await agent_repo.delete_rule(user_id, ref)
        rules = await agent_repo.list_rules(user_id)
        await _markup(call, _rules_keyboard(rules) if rules else None)
        await _toast(call, "Убрал")
        return
    if verb in ("s", "n"):
        await _toast(call)
        await _markup(call, None)
        if verb == "s":
            await live.sort_waiting(message_as_actor(call, ""), user_id)
        return
    if verb == "e":                                      # «Изменить»: «Не туда» живёт здесь (#693)
        await _markup(call, InlineKeyboardMarkup(inline_keyboard=[
            *await _tag_rows(user_id, ref), [live._button("📂 Переложить", "w", ref)], [live._button("← Готово", "k", ref)]]))
        await _toast(call, "Или ответь на это сообщение: что поменять.")
        return
    if verb == "t" and rest:
        await _turn_tag(call, user_id, ref, int(rest[0]))
        return
    if verb == "k":
        await _markup(call, await live._record_keyboard(user_id, ref))
        await _toast(call)
        return
    if verb == "w":
        await _markup(call, InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"{live.CB}:p:{ref}:{code}")]
            for code, (label, _kind) in live.PLACES.items()]))
        await _toast(call)
        return
    if verb == "q" and rest:                             # words kept unsorted: one of the four places
        if await live.sort_kept(message_as_actor(call, ""), user_id, ref, rest[0], in_place=call.message.message_id):
            await _toast(call)
        else:
            await _toast(call, "Уже записано")
        return
    thought = await agent_repo.get(user_id, ref)          # bound to the owner: another's number finds nothing
    if thought is None:
        await _toast(call, "Не нашёл эту запись")
        return
    actor = message_as_actor(call, thought.text)
    if verb == "o" and rest:                              # one record of several: the others stay
        done, stayed = await act.undo(user_id, ref, call.from_user.id, only=int(rest[0]))
        if stayed:
            await _toast(call, "Не вернулось")
            await call.message.answer(live.not_all_back(done, stayed))
            return
        keyboard = await live._record_keyboard(user_id, ref)
        asked = [row for row in getattr(call.message.reply_markup, "inline_keyboard", None) or []
                 if str(row[0].callback_data).startswith(f"{live.CB}:a:")]          # the open question keeps its buttons
        if asked:
            keyboard = InlineKeyboardMarkup(inline_keyboard=asked + (keyboard.inline_keyboard if keyboard else []))
        if keyboard is None:
            await agent_repo.move(user_id, ref, "undone", frm=("new", "placed", "asked", "unsorted"))
        await _markup(call, keyboard)
        await _toast(call, "↩️ Вернул" if done else "Уже вернул")
        return
    if verb == "u":
        done, stayed = await act.undo(user_id, ref, call.from_user.id)
        if stayed:
            await _toast(call, "Не всё вернулось")
            await call.message.answer(live.not_all_back(done, stayed))
            return
        await agent_repo.move(user_id, ref, "undone", frm=("new", "placed", "asked", "unsorted"))
        await _markup(call, None)
        await _toast(call, "↩️ Вернул" if done else "Уже вернул")
        return
    await _toast(call)
    await _markup(call, None)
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
