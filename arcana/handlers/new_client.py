"""A name with no card yet, said with a reading, a ritual, a work or a client photo: the bot asks and never creates the card by itself
(ADR-0083, answer 5). What was already read from the message waits in arcana/pending_new_client.py and is written after
the answer, without reading the message again."""
from __future__ import annotations

import html
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from arcana import pending_new_client as held_store
from core import name_case, said_at
from core.arcana_gate import clients as clients_gate
from core.client_resolve import CLIENT_TYPE_FREE, CLIENT_TYPE_PAID, resolve_self_client
from core.message_pages import save_message_page
from core.utils import cancel_button, message_as_actor

logger = logging.getLogger("arcana.new_client")
router = Router()

_TYPES = {"paid": CLIENT_TYPE_PAID, "free": CLIENT_TYPE_FREE}


_NO = {"reply": "❌ Не менять", "photo": "❌ Не добавлять"}


def _keyboard(slug: str, similar: list, kind: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"👤 {c.name}", callback_data=f"ncl:use:{slug}:{c.id}")] for c in similar]
    rows.append([InlineKeyboardButton(text="🤝 Завести · платный", callback_data=f"ncl:paid:{slug}")])
    rows.append([InlineKeyboardButton(text="🎁 Завести · бесплатный", callback_data=f"ncl:free:{slug}")])
    rows.append([InlineKeyboardButton(text="🌟 Это мне", callback_data=f"ncl:self:{slug}"),
                 cancel_button(_NO.get(kind, "❌ Не записывать"), f"ncl:no:{slug}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def ask(message: Message, name: str, *, user_id: str, kind: str, payload: Dict[str, Any]) -> None:
    similar = await clients_gate.similar(user_id, name)
    slug = held_store.hold(message.from_user.id, {
        "kind": kind, "name": name, "user_id": user_id, "payload": payload,
        "at": said_at.now(timezone.utc).isoformat(),     # the record is of the day it was said, not of the answer
    })
    lines = [f"Клиента «{html.escape(name)}» у меня нет. Завести клиента?"]
    if sum(name_case.same_name(name, c.name) for c in similar) > 1:
        lines = [f"Карточек на имя «{html.escape(name)}» несколько. Какая нужна?"]
    elif similar:
        lines.append("Есть похожее имя, оно первой кнопкой.")
    if kind == "photo":
        lines.append("<i>Фото пришлёшь после ответа.</i>")
    elif kind != "reply":
        lines.append("<i>Пока не ответишь, запись ждёт и ещё не записана.</i>")
    await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=_keyboard(slug, similar, kind))


async def known_or_ask(message: Message, name: str, *, user_id: str, kind: str,
                       payload: Dict[str, Any]) -> Optional[str]:
    """The id of the client with this name; None when the question was asked instead."""
    found = await clients_gate.find(user_id, name)
    if found:
        return found.id
    await ask(message, name, user_id=user_id, kind=kind, payload=payload)
    return None


async def _make(message: Message, user_id: str, name: str, type_key: str) -> Optional[str]:
    """Create the card she asked for and say so; a reply to that line still changes the type."""
    outcome, client_id, write_id = await clients_gate.create(user_id, name=name, client_type=_TYPES[type_key])
    if not client_id:
        return None
    from core.preprocess import invalidate_whitelist
    invalidate_whitelist(user_id)
    if write_id:
        from arcana.handlers import practice_undo
        sent = await message.answer(
            f"🆕 Завела клиента <b>{html.escape(name)}</b> ({_TYPES[type_key]})\n"
            "<i>↩️ Реплай: «🌟», «🎁», «бесплатный» сменит тип</i>",
            parse_mode="HTML", reply_markup=practice_undo.keyboard("client_undo", write_id))
        try:
            await save_message_page(chat_id=sent.chat.id, message_id=sent.message_id, page_id=client_id,
                                    page_type="client", bot="arcana")
        except Exception as e:
            logger.warning("new client reply mapping failed: %s", type(e).__name__)
    return client_id


async def _write(message: Message, held: Dict[str, Any], client_id: str, client_name: Optional[str]) -> bool:
    """Write the held record; client_name None means her own. True when it is in."""
    kind, payload, user_id = held["kind"], held["payload"], held["user_id"]
    at = datetime.fromisoformat(held["at"])
    if kind == "reading":
        from arcana.handlers.sessions import resume_reading
        return await resume_reading(message, payload, user_id, client_id, client_name, at=at)
    if kind == "reading_multi":
        from arcana.handlers.sessions import resume_multi
        return await resume_multi(message, payload, user_id, client_id, client_name, at=at)
    if kind == "ritual":
        from arcana.handlers.rituals import handle_add_ritual
        return await handle_add_ritual(message, payload["text"], user_id,
                                       parsed=payload["data"], chosen=(client_id, client_name), at=at)
    if kind == "work":
        from arcana.handlers.work_preview import show_preview
        own = client_name is None
        await show_preview(message, {**payload["data"], "client_id": None if own else client_id,
                                     "client_name": client_name, "user_id": user_id,
                                     **({"work_type": "🌟 Личная"} if own else {})})
        return True
    if kind == "photo":
        from arcana.handlers.client_photo import await_photo
        await await_photo(message, client_id, client_name or "Кай")
        return True
    if kind == "reply":
        from arcana.repos.sessions_repo import SessionsRepo
        ok = await SessionsRepo().set_props(payload["page_id"], user_id, client_id=client_id,
                                            type_code="personal" if client_name is None else "client")
        if ok:
            await message.answer(f"✏️ Клиент расклада: {html.escape(client_name or 'я')}")
        return bool(ok)
    logger.warning("unknown held kind %s", kind)
    return False


@router.callback_query(F.data.startswith("ncl:"))
async def cb_new_client(call: CallbackQuery) -> None:
    _, action, slug, *rest = call.data.split(":")
    held = held_store.claim(slug, call.from_user.id)
    if held is None:
        await call.answer("Эту запись уже разобрали или разбирают.")
        return
    await call.answer()
    message = message_as_actor(call)
    ok = False
    try:
        if action == "no":
            ok = True
            await message.answer("❌ Хорошо, не добавляю." if held["kind"] == "photo" else "❌ Не записала.")
        else:
            user_id, name = held["user_id"], held["name"]
            client_id, client_name = None, None
            if action == "use":
                card = await clients_gate.get(user_id, rest[0])
                if card:
                    client_id, client_name = card.id, card.name
            elif action == "self":
                client_id = await resolve_self_client(user_id=user_id)
            elif action in _TYPES:
                client_id, client_name = await _make(message, user_id, name, action), name
            if client_id:
                ok = await _write(message, held, client_id, client_name)
    except Exception as e:                        # the record holds client data: only the class goes to the log
        logger.error("held record failed: %s", type(e).__name__)
    if not ok:
        held_store.release(slug)
        await message.answer("⚠️ Не получилось. Запись ждёт, нажми кнопку ещё раз.")
        return
    held_store.drop(slug)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
