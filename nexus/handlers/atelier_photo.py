"""nexus/handlers/atelier_photo.py — a photo of a thing → an Atelier item (issue #349).

Preview flow as in Nexus tasks: photo → vision → preview → [✅ В гардероб] / [🔖 В вишлист] / [Нет] → write.
Nothing is written before the button. A photo reaches this flow when its caption names the Atelier, or from the
«👗 В ателье» button that Nexus offers when a captionless photo turned out not to be a receipt.
The Atelier is reached through core.atelier.gateway(); recognition stays here.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import Any, Dict, List, Optional

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from core import pending_kv as _pkv
from core.atelier import AtelierRejected, AtelierUnavailable, gateway, recognize
from core.atelier.vocab import ITEM_TYPES, UNDO_WORDS
from core.error_log import log_error
from core.utils import cancel_button, react

logger = logging.getLogger("nexus.atelier_photo")

router = Router()

_PK_PREVIEW = "nexus_atelier_photo"    # {"file_id": str, "item": {...}, "user_id": str}
_PK_OFFER = "nexus_atelier_offer"      # {"file_id": str, "user_id": str}
_TTL = 3600

_TRIGGER = re.compile(r"(?<!\w)(ателье|гардероб\w*|вишлист\w*)(?!\w)", re.IGNORECASE)
_SEASONS_RU = {"winter": "зима", "spring": "весна", "summer": "лето", "autumn": "осень"}


def wants_atelier(caption: Optional[str]) -> bool:
    """A caption that names the Atelier sends the photo here instead of the receipt parser."""
    return bool(caption and _TRIGGER.search(caption))


def preview_text(item: Dict[str, Any], similar: Optional[List[Dict[str, Any]]] = None) -> str:
    facts = [ITEM_TYPES.get(item.get("type"), ""), item.get("brand"), item.get("color"), item.get("material"),
             ", ".join(_SEASONS_RU[s] for s in item.get("seasons") or [])]
    lines = ["👗 <b>В ателье</b>", html.escape(item.get("name") or "")]
    facts_line = " · ".join(html.escape(f) for f in facts if f)
    if facts_line:
        lines.append(f"<i>{facts_line}</i>")
    if similar:
        names = ", ".join(f"«{html.escape(s['name'])}»" for s in similar)
        lines.append(f"\n⚠️ Похожее уже есть в ателье: {names}. Если это она, лучше не добавлять копию.")
    lines.append("\nКуда записать? Остальное можно поправить в ателье.")
    return "\n".join(lines)


def _preview_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ В гардероб", callback_data="atelier_photo_owned"),
        InlineKeyboardButton(text="🔖 В вишлист", callback_data="atelier_photo_wishlist"),
        cancel_button("Нет", "atelier_photo_cancel"),
    ]])


def offer_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👗 В ателье", callback_data="atelier_photo_offer"),
        cancel_button("Нет", "atelier_photo_cancel"),
    ]])


def remember_offer(uid: int, file_id: str, user_id: str) -> None:
    """The photo was not a receipt: keep it for the «👗 В ателье» button."""
    _pkv.save(uid, _PK_OFFER, {"file_id": file_id, "user_id": user_id}, ttl=_TTL)


async def _download(bot, file_id: str) -> bytes:
    file = await bot.get_file(file_id)
    return (await bot.download_file(file.file_path)).read()


async def start(msg: Message, user_id: str, file_id: str, caption: str = "", *, uid: Optional[int] = None) -> None:
    """Recognise the thing and show the preview. `msg` is where to answer; `uid` defaults to its sender."""
    uid = uid or msg.from_user.id
    try:
        content = await _download(msg.bot, file_id)
        item = await recognize.describe(content, hint=caption)
    except Exception as e:
        logger.error("atelier photo describe: %s", e)
        await log_error("atelier_photo", "atelier_photo_describe", traceback=type(e).__name__)
        item = None
    if not item:
        await msg.answer("📸 Не разглядел вещь на фото. Пришли другое фото или добавь её в ателье руками.")
        return
    _pkv.save(uid, _PK_PREVIEW, {"file_id": file_id, "item": item, "user_id": user_id}, ttl=_TTL)
    note = ""
    try:
        similar = await asyncio.to_thread(gateway().similar, user_id, item)
    except Exception as e:  # noqa: BLE001 — a warning only: the preview goes on without it
        logger.warning("similar items lookup failed: %s", type(e).__name__)
        similar = []
        if isinstance(e, AtelierUnavailable):
            note = "\n\nНе смог посмотреть, есть ли уже похожее."
    await msg.answer(preview_text(item, similar) + note, parse_mode="HTML", reply_markup=_preview_kb())


@router.callback_query(F.data == "atelier_photo_offer")
async def on_offer(cb: CallbackQuery, user_id: str = "") -> None:
    state = _pkv.pop(cb.from_user.id, _PK_OFFER, ttl=_TTL)
    if not state:
        await cb.answer("Фото устарело, пришли его ещё раз", show_alert=True)
        return
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=None)
    await react(cb, "👀")
    await start(cb.message, state.get("user_id") or user_id, state["file_id"], uid=cb.from_user.id)


def _save_failed(e: Exception) -> str:
    if isinstance(e, AtelierUnavailable) and e.sent:          # it may have been written: a blind retry makes a copy
        return "⚠️ Ателье не ответило, не знаю, записалось ли. Проверь там, прежде чем нажимать ещё раз."
    if isinstance(e, AtelierUnavailable):
        return "⚠️ Ателье сейчас не отвечает, не записал. Нажми кнопку чуть позже."
    if isinstance(e, AtelierRejected):
        return "⚠️ Ателье не приняло эту вещь, не записал."
    return "⚠️ Не получилось записать. Нажми кнопку ещё раз."


@router.callback_query(F.data.in_({"atelier_photo_owned", "atelier_photo_wishlist"}))
async def on_save(cb: CallbackQuery, user_id: str = "") -> None:
    state = _pkv.pop(cb.from_user.id, _PK_PREVIEW, ttl=_TTL)
    if not state:
        await cb.answer("Превью устарело, пришли фото ещё раз", show_alert=True)
        return
    await cb.answer()
    owner = state.get("user_id") or user_id
    wishlist = cb.data == "atelier_photo_wishlist"
    values = {**state["item"], "state": "wishlist" if wishlist else "owned"}
    try:
        content = await _download(cb.bot, state["file_id"])
        created, photo_stored = await gateway().create_from_photo(owner, values, content)
    except Exception as e:
        logger.error("atelier photo save: %s", e)
        await log_error("atelier_photo", "atelier_photo_save", traceback=type(e).__name__)
        _pkv.save(cb.from_user.id, _PK_PREVIEW, state, ttl=_TTL)          # the buttons still work for a retry
        await cb.message.answer(_save_failed(e))
        return
    where = "в вишлист" if wishlist else "в гардероб"
    text = f"✅ Добавил {where}: <b>{html.escape(created['name'])}</b>"
    if not photo_stored:
        text += "\nФото не сохранилось: хранилище не ответило. Его можно добавить в карточке вещи в ателье."
    await cb.message.edit_text(text, parse_mode="HTML", reply_markup=None)


@router.callback_query(F.data == "atelier_photo_cancel")
async def on_cancel(cb: CallbackQuery) -> None:
    _pkv.delete(cb.from_user.id, _PK_PREVIEW)
    _pkv.delete(cb.from_user.id, _PK_OFFER)
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=None)


# ── «↩️ Отменить» under «🪞 Claude …» about a wardrobe change made over MCP (#414) ─────────────────────────────────────

@router.callback_query(F.data.startswith("mcp_obraz_undo:"))
async def on_mcp_undo(cb: CallbackQuery) -> None:
    """The same undo as `POST /api/mcp/obraz/write/undo`. The owner is who pressed it."""
    from core.user_manager import get_user_id
    try:
        write_id = int(cb.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await cb.answer()
        return
    user_id = await get_user_id(cb.from_user.id)
    if not user_id:
        await cb.answer("Не нашёл владельца", show_alert=True)
        return
    try:
        res = await asyncio.to_thread(gateway().undo_write, user_id, write_id)
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        logger.warning("mcp obraz undo button failed: %s", type(e).__name__)
        await cb.answer("Ателье не отвечает, нажми позже" if isinstance(e, AtelierUnavailable)
                        else "Не вышло отменить, попробуй позже", show_alert=True)
        return
    word = UNDO_WORDS[res["outcome"]]
    await cb.answer(word)
    if res["outcome"] == "undone":
        await gateway().after_undo(res)
    if res["outcome"] != "not_found":
        try:
            await cb.message.edit_text((cb.message.html_text or "") + f"\n\n{word}", parse_mode="HTML", reply_markup=None)
        except Exception as e:  # noqa: BLE001 — the message may be old; the undo is done
            logger.debug("mcp obraz undo button: edit failed (%s)", type(e).__name__)
