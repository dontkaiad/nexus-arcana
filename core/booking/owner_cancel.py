"""core/booking/owner_cancel.py — Кай убирает своё дело, а к нему привязана запись (#492).

Общее для Nexus (задача) и Arcana (работа): есть ли впереди запись, отменить её и сообщить другу от имени Зари.
"""
from __future__ import annotations

import html
import logging
from datetime import datetime, timezone
from typing import Optional

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger("core.booking.owner_cancel")


async def notify_friend(b, text: str, *, cancel_kb: bool = False, bot_cls=None) -> Optional[bool]:
    """DM другу от имени Зари о том, что Кай сдвинула/отменила его встречу.

    None — уведомлять некого (нет requester_tg_id или это сама Кай);
    True — отправлено; False — не вышло (нет токена / Telegram отказал).
    Никогда не бросает: перенос/отмена от ошибки отправки не откатываются."""
    from core.config import config
    tg = getattr(b, "requester_tg_id", None)
    if not tg or tg in config.allowed_ids:
        return None
    if not config.booking_bot_token:
        logger.warning("notify friend: BOOKING_BOT_TOKEN not set (booking #%s)", b.id)
        return False
    kb = None
    if cancel_kb:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="❌ Отменить бронь", callback_data=f"z:cx:{b.id}"),
        ]])
    bot = (bot_cls or Bot)(token=config.booking_bot_token)
    try:
        await bot.send_message(tg, text, reply_markup=kb, disable_web_page_preview=True)
        return True
    except Exception as e:
        logger.warning("notify friend via Zarya failed (booking #%s): %s", b.id, type(e).__name__)
        return False
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass


async def booking_ahead(*, user_id: str, **link):
    """Действующая запись на будущее по ссылке (nexus_task_id / arcana_work_id) → бронь или None.
    Ошибка чтения не глотается: молча убрать дело с записью нельзя."""
    from core.booking.repo import get_booking_by_link
    from core.booking.tables import BLOCKING_BOOKING_STATUSES
    b = await get_booking_by_link(user_id=user_id, **link)
    if not b or b.status not in BLOCKING_BOOKING_STATUSES or b.start_at <= datetime.now(timezone.utc):
        return None
    return b


async def cancel_linked(*, user_id: str, notify=None, **link) -> Optional[str]:
    """Слинкованная бронь → cancelled_by_owner + DM другу. Хвост для ответа Кай ('' если отменять нечего),
    None — отменить не вышло (другу ничего не ушло). Не бросает."""
    try:
        from core.booking.repo import get_booking_by_link, set_booking_status
        from core.booking.tables import BLOCKING_BOOKING_STATUSES
        from zarya.formatting import slot_label
        b = await get_booking_by_link(user_id=user_id, **link)
        if not b or b.status not in BLOCKING_BOOKING_STATUSES:
            return ""
        when = slot_label(b.start_at, hours=b.hours or 1)     # до отмены: после неё падать уже нечему
        await set_booking_status(b.id, "cancelled_by_owner", user_id=b.user_id)
        extra = "\n🗓 Бронь тоже отменена"
        sent = await (notify or notify_friend)(b, f"❌ Кай отменила встречу {when} (МСК). Извини!")
        if sent is False:
            extra += f"\n⚠️ не {'смогла' if 'arcana_work_id' in link else 'смог'} уведомить {html.escape(b.requester_name or 'друга')}"
        elif sent is None and not b.requester_tg_id:     # no telegram of theirs; None with one is Kai herself
            extra += f"\n⚠️ сообщение не ушло, написать некуда: предупреди {html.escape(b.requester_name or 'друга')}"
        return extra
    except Exception as e:
        logger.warning("cancel_linked %s: %s", sorted(link), type(e).__name__)
        return None
