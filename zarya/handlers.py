"""zarya/handlers.py — Zarya's router, role middleware and flows.

Role comes from the shared `grants` table (`core.auth_grants.booking_role`),
keyed on the sender's tg_id. Nobody is blocked outright — a guest just gets
the public view and a nudge. What a group may see: zarya/privacy.py. Group chats: only replies to /commands, an
@mention or a reply to the bot (Telegram privacy mode does most of this).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, Optional

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup,
    Message, TelegramObject,
)

from core import login_tokens as login_tokens_mod
from core.booking.busy import busy_intervals, merge_intervals
from core.booking.linkage import link_booking, unlink_booking, update_linked_time, update_linked_title
from core.booking import trip as trip_mod
from core.booking.pending_purpose import get_pending, pop_pending, set_pending
from core.booking.repo import (
    create_booking, get_booking, list_bookings, reschedule_booking, set_booking_note, set_booking_status,
)
from core.booking.slots import free_slots
from core.config import config
from core.owner_chat import owner_chats
from zarya import history, privacy, scheduler
from zarya.people_door import booking_role
from zarya.privacy import PERSONAL, PUBLIC
from zarya.formatting import (
    MSK, day_phrase, epoch, extract_asked_date, from_epoch, group_slots_by_day,
    MAX_HOURS, OWNER_MAX_HOURS, agenda_range, date_from_bot_reply, day_shift, follow_up_day, format_agenda, free_day_phrase, parse_move, parse_quick_booking, slot_label, wants_agenda, wants_cancel, wants_move,
    wants_slots,
)

logger = logging.getLogger("zarya.handlers")
router = Router()
router.message.middleware(privacy.PrivacyMiddleware())
router.callback_query.middleware(privacy.PrivacyMiddleware())

_PUBLIC = {"audience": PUBLIC}
_PERSONAL = {"audience": PERSONAL}

_ZARYA_USERNAME = "heylark_booking_bot"
_SLOT_DAYS = 21
_MAX_SLOT_BUTTONS = 8
_FRIEND_HOURS = (1, 2, 3, 4)
_OWNER_HOURS = (*_FRIEND_HOURS, 5, 6, 8, 10, 12)          # 12: the most a booking may last

_QUICK_DEFAULT_HOURS = 4.0

# #239: друзья обязаны написать НА ЧТО бронируют (не просто "встреча с X") —
# tg_id → {ctx, ep, hours, role, chat_id, ts} между выбором часов и текстом цели.
# Живёт в Postgres (core/booking/pending_purpose.py, TTL 15 мин) — переживает
# рестарт бота. Недописанная бронь протухает, иначе через час случайное
# сообщение превращается в бронь.


async def _has_pending_purpose(message: Message) -> bool:
    """Ждём повод только в ТОМ ЖЕ чате, где нажали слот, и не дольше TTL.

    Баг: начала бронь в ЛС, не дописала повод, написала в общий чат где есть
    Заря — и та забронировала по тексту из чата. Команды тоже не перехватываем.
    """
    if not message.from_user:
        return False
    pending = await get_pending(message.from_user.id)
    if pending is None:
        return False
    chat_id = pending.get("chat_id")
    chat = getattr(message, "chat", None)
    if chat_id is not None and getattr(chat, "id", None) != chat_id:
        return False
    if (getattr(message, "text", None) or "").lstrip().startswith("/"):
        return False
    return True


class RoleMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        tg_id = user.id if user else 0
        data["tg_id"] = tg_id
        try:
            data["role"] = await booking_role(tg_id) if tg_id else "guest"
        except Exception as e:
            logger.warning("role resolve failed for %s: %s", tg_id, e)
            data["role"] = "guest"
        return await handler(event, data)


# ── память разговора (#498) ─────────────────────────────────────────────────

def _ids(msg) -> "tuple[Any, Any]":
    return (getattr(getattr(msg, "chat", None), "id", None), getattr(getattr(msg, "from_user", None), "id", None))


def _heard(msg, role: str) -> None:
    """Реплика, обращённая к Заре. Повторный вызов на то же сообщение ничего не пишет."""
    if privacy.active():
        return
    history.add(*_ids(msg), role, "user", getattr(msg, "text", None) or "", message_id=getattr(msg, "message_id", None))


def _did(msg, role: str, what: str, *, topic: str = "", day: Optional[date] = None) -> None:
    """Что она сделала без модели — одной строкой. msg — сообщение пользователя."""
    if privacy.active():
        return
    history.add(*_ids(msg), role, "zarya", what, topic=topic, day=day)


def _did_on_button(call, role: str, what: str) -> None:
    if privacy.active():
        return
    history.add(getattr(getattr(call.message, "chat", None), "id", None),
                getattr(getattr(call, "from_user", None), "id", None), role, "zarya", what)


def _ctx_for(role: str) -> str:
    return "friends" if role in ("friend", "admin") else "arcana"


# ── защита от добавления в чужие конфы ───────────────────────────────────────
# Заря теперь знает больше про Кай (#228) — её нельзя пускать в группу, куда
# добавила не сама Кай, иначе личный контекст утечёт кому попало.

@router.my_chat_member(flags=_PUBLIC)
async def on_membership_changed(update: ChatMemberUpdated) -> None:
    if update.chat.type not in ("group", "supergroup"):
        return
    if update.new_chat_member.status not in ("member", "administrator"):
        return  # не "добавили", а что-то другое (кикнули/вышла и т.п.)
    adder_id = update.from_user.id if update.from_user else 0
    if adder_id in config.allowed_ids:
        return
    logger.warning("Zarya added to chat %s by non-owner tg_id=%s — leaving", update.chat.id, adder_id)
    try:
        await update.bot.send_message(update.chat.id, "Меня добавляет только Кай 💅 Ухожу.")
    except Exception:
        pass
    try:
        await update.bot.leave_chat(update.chat.id)
    except Exception as e:
        logger.warning("leave_chat(%s) failed: %s", update.chat.id, e)


async def _owner_user_id() -> Optional[str]:
    from zarya.people_door import owner_key
    for tg in config.allowed_ids:
        try:
            uid = await owner_key(tg)
        except Exception:
            uid = None
        if uid:
            return uid
    return None


async def _booking(booking_id: int):
    """A booking of the calendar Zarya shows, by its number; None for anything else."""
    uid = await _owner_user_id()
    return await get_booking(booking_id=booking_id, user_id=uid) if uid else None


async def _set_status(booking_id: int, status: str):
    uid = await _owner_user_id()
    return await set_booking_status(booking_id, status, user_id=uid) if uid else None


async def _dm(bot, tg_id: int, text: str, kb=None) -> bool:
    """Send a DM, swallowing 'chat not found' / blocked-bot errors."""
    if not tg_id:
        return False
    try:
        await bot.send_message(tg_id, text, reply_markup=kb, disable_web_page_preview=True)
        return True
    except Exception as e:  # noqa: BLE001
        logger.info("dm to %s failed: %s", tg_id, e)
        return False


async def _notify_owner(text: str, bot=None) -> None:
    """Booking event → DM to every owner tg_id + an audit line in topic 1182 (in the background)."""
    if bot:
        for owner in await owner_chats(config.allowed_ids):
            await _dm(bot, owner, text)
    try:
        from core.bot_notify import notify_booking_log_background
        notify_booking_log_background(text)
    except Exception as e:  # noqa: BLE001
        logger.warning("owner log-topic notify failed (%s)", type(e).__name__)


def _cancel_kb(booking_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ Отменить бронь", callback_data=f"z:cx:{booking_id}"),
    ]])


async def _confirm_flow(b, bot) -> None:
    """Shared: booking just became confirmed → link to task/work + arm reminders."""
    linked = await link_booking(b)
    scheduler.schedule(linked)


def _slots_kb(ctx: str, slots) -> InlineKeyboardMarkup:
    rows = []
    for s in slots[:_MAX_SLOT_BUTTONS]:
        rows.append([InlineKeyboardButton(
            text=slot_label(s), callback_data=f"z:slot:{ctx}:{epoch(s)}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── /start ──────────────────────────────────────────────────────────────────

async def _call_name(user, role: str) -> str:
    """The name the owner wrote for this person; for a friend without one, their name in Telegram."""
    from zarya.people_door import call_name, get_display_name
    if user is None:
        return ""
    name = call_name(await get_display_name(user.id))
    return name or (call_name(str(getattr(user, "first_name", "") or "")) if role == "friend" else "")


def _login_kb(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Войти", callback_data=f"z:login_ok:{token}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"z:login_no:{token}"),
    ]])


# #239: ЗАРЕГИСТРИРОВАН ПЕРВЫМ среди @router.message — если у юзера висит
# незакрытый вопрос "на что бронируешь", следующее его сообщение ВСЕГДА
# уходит сюда, а не в nl_slots/on_unrecognized (иначе "шашлыки в среду"
# улетело бы в показ слотов по слову "сред").
@router.message(_has_pending_purpose, flags=_PUBLIC)
async def on_purpose_text(msg: Message, role: str = "guest") -> None:
    pending = await pop_pending(msg.from_user.id)
    if not pending:
        return
    purpose = (msg.text or "").strip()
    if not purpose:
        await set_pending(msg.from_user.id, pending)
        await msg.answer("Текстом, пожалуйста — на что бронируешь? Например: «шашлыки»." if pending["ctx"] == "friends"
                         else "Текстом, пожалуйста — с чем идёшь? Хватит пары слов.")
        return
    _heard(msg, pending["role"])
    await _do_book(
        pending["ctx"], pending["ep"], pending["hours"], pending["role"],
        from_user=msg.from_user, chat_type=msg.chat.type, reply=msg.answer,
        bot=msg.bot, purpose=purpose, chat_id=getattr(msg.chat, "id", None),
    )


# ── reply на бронь = цель встречи ────────────────────────────────────────────
# ЗАРЕГИСТРИРОВАН СРАЗУ ПОСЛЕ on_purpose_text и ДО nl_slots / on_unrecognized — иначе
# «шашлыки» в ответ на бронь уйдёт в показ слотов. Id брони берём из кнопки
# «❌ Отменить бронь» (callback_data `z:cx:{id}`) на сообщении, на которое ответили —
# отдельная таблица mapping не нужна.

_NOTE_MAX = 200


def _booking_id_from_markup(markup) -> Optional[int]:
    for row in getattr(markup, "inline_keyboard", None) or []:
        for btn in row:
            data = getattr(btn, "callback_data", None) or ""
            if data.startswith("z:cx:"):
                try:
                    return int(data.split(":")[2])
                except (ValueError, IndexError):
                    return None
    return None


def _is_booking_reply(message: Message):
    """Reply на сообщение ЭТОГО бота с кнопкой отмены брони → {"booking_id": id}."""
    reply = getattr(message, "reply_to_message", None)
    if not reply or not message.from_user:
        return False
    sender = getattr(reply, "from_user", None)
    if not sender or sender.id != message.bot.id:
        return False
    text = getattr(message, "text", None) or ""
    if not text.strip() or text.lstrip().startswith("/"):
        return False
    bid = _booking_id_from_markup(getattr(reply, "reply_markup", None))
    return {"booking_id": bid} if bid else False


@router.message(_is_booking_reply, flags=_PUBLIC)
async def on_booking_reply(msg: Message, booking_id: int, role: str = "guest", tg_id: int = 0) -> None:
    b = await _booking(booking_id)
    if not b:
        await msg.answer("Не нашла эту бронь 💅")
        return
    if b.status not in ("pending", "confirmed"):
        await msg.answer("Бронь уже неактуальна 💅")
        return
    is_owner = role == "admin"
    if not (is_owner or (tg_id and tg_id == b.requester_tg_id)):
        await msg.answer("Это не твоя бронь 🙂")
        return
    if wants_move(msg.text or ""):                        # a command is never written as what the meeting is for
        await _move_by_words(msg, b, role)
        return
    if wants_cancel(msg.text or ""):
        await msg.answer("Чтобы отменить, нажми «❌ Отменить бронь» под тем сообщением 💅")
        return
    note = " ".join((msg.text or "").split())[:_NOTE_MAX].rstrip()
    b2 = await set_booking_note(booking_id, note, user_id=b.user_id) or b
    await update_linked_title(b2)
    when = slot_label(b2.start_at, hours=b2.hours or 1)
    try:
        await msg.reply_to_message.edit_text(
            f"✅ {when}" if privacy.is_group(msg.chat) else f"✅ {when}\n💬 {html.escape(note)}",
            reply_markup=_cancel_kb(booking_id),
        )
    except Exception as e:  # noqa: BLE001 — сообщение могло устареть / текст не изменился
        logger.info("booking #%s reply edit failed: %s", booking_id, e)
    await msg.answer("Дописала 💅")
    _heard(msg, role)
    _did(msg, role, f"дописала цель к брони на {when}")
    if not is_owner:
        await _notify_owner(
            f"⭐ <b>{html.escape(b2.requester_name)}</b> уточнил(а) цель · {when}\n💬 {html.escape(note)}",
            bot=msg.bot,
        )


async def _move_by_words(msg: Message, b, role: str) -> None:
    if role != "admin":
        await msg.answer("Переношу только по слову Кай. Отмени бронь кнопкой и выбери другое время, или напиши ей 💅")
        return
    length = b.hours or 1
    asked = parse_move(msg.text or "", datetime.now(MSK).date(), b.start_at, length, OWNER_MAX_HOURS)
    if asked is None:
        await msg.answer("Не поняла, на когда. Напиши, например: «перенеси на пятницу в 19» или «перенеси на сегодня до завтра» 💅")
        return
    start, hours = asked
    if start <= datetime.now(timezone.utc):
        await msg.answer("Это время уже пролетело 💅")
        return
    end = start + timedelta(hours=hours)
    clash = [iv for iv in await busy_intervals(b.user_id, start, end)
             if iv.overlaps(start, end) and not (iv.source == "booking" and iv.ref_id == str(b.id))]
    moved = await reschedule_booking(b.id, start, end, user_id=b.user_id)
    if not moved:
        await msg.answer("Не нашла эту бронь 💅")
        return
    await update_linked_time(moved)
    scheduler.schedule(moved)
    _heard(msg, role)
    when, in_group = slot_label(start, hours=hours), privacy.is_group(msg.chat)
    try:
        await msg.reply_to_message.edit_text(
            f"✅ {when}" if in_group or not moved.note else f"✅ {when}\n💬 {html.escape(moved.note)}", reply_markup=_cancel_kb(b.id))
    except Exception as e:  # noqa: BLE001 — the message may be too old
        logger.info("booking #%s reply edit failed: %s", b.id, e)
    warn = "".join(f"\n⚠️ пересекается с: {'занято' if in_group else html.escape(iv.label or 'занято')} "
                   f"{iv.start.astimezone(MSK):%H:%M}–{iv.end.astimezone(MSK):%H:%M}" for iv in clash[:3])
    await msg.answer(f"Перенесла: {when} 💅{warn}")
    _did(msg, role, f"перенесла бронь на {when}")
    from core.booking.owner_cancel import notify_friend
    await notify_friend(moved, f"🔄 Кай перенесла встречу на {when} (МСК). Если не подходит, напиши ей.", cancel_kb=True)


# ── «уезжаю с X по Y» (только admin): блок в букинге + задача «Выбрать ситтера для котов» ───────────

_TRIP_ERRORS = {
    "reversed": "«по» раньше «с» — проверь даты 💅",
    "past": "Эти даты уже прошли — проверь год 💅",
    "too_long": "Больше полугода? Проверь даты 💅",
    "month": "Не поняла месяц. Напиши, например: «уезжаю с 20 ноября по 5 декабря» 💅",
    "date": "Такой даты нет в календаре — проверь число и месяц 💅",
}


_TRIP_HINT = "Про отъезд поняла, а даты нет. Напиши так: «уезжаю с 20 ноября по 5 декабря» 💅"


def _is_trip(message: Message, role: str = "guest") -> bool:
    if role != "admin" or not message.from_user:
        return False
    text = getattr(message, "text", None) or ""
    return not text.lstrip().startswith("/") and trip_mod.is_trip_text(text)


def _trip_kb(block_id: int, task_id) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ Отменить", callback_data=f"z:trip_cx:{block_id}:{task_id or 0}"),
    ]])


# Регистрируется ДО быстрой брони: «уезжаю с 20 по 25 ноября» не должно уйти в показ слотов.
@router.message(_is_trip, flags=_PERSONAL)
async def on_trip(msg: Message, role: str = "guest") -> None:
    if not _bot_addressed(msg):
        return
    _heard(msg, role)
    today = datetime.now(MSK).date()
    try:
        trip = trip_mod.parse_trip(msg.text or "", today)
    except trip_mod.TripError as e:
        await msg.answer(_TRIP_ERRORS.get(e.code, _TRIP_ERRORS["date"]))
        return
    if trip is None:
        return
    uid = await _owner_user_id()
    if not uid:
        await msg.answer("Так, минутку — данные Кай сейчас недоступны. Загляни чуть позже 💅")
        return
    res = await trip_mod.create_trip(uid, trip, today)
    again = "Это уже было записано, ничего не дублирую. " if not (res.block_created or res.task_created) else ""
    await msg.answer(
        f"✅ {again}Отъезд {trip.start:%d.%m}–{trip.end:%d.%m} ({trip.days} дн.): занято в букинге, слоты закрыла.\n"
        f"Напомню выбрать ситтера для котов {res.reminder.astimezone(MSK):%d.%m в %H:%M} МСК.",
        reply_markup=_trip_kb(res.block_id, res.task_id))
    _did(msg, role, f"записала отъезд {trip.start:%d.%m}–{trip.end:%d.%m}")


@router.callback_query(F.data.startswith("z:trip_cx:"), flags=_PERSONAL)
async def on_trip_cancel(call: CallbackQuery, role: str = "guest") -> None:
    if role != "admin":
        await call.answer("Это не твоё", show_alert=True)
        return
    parts = (call.data or "").split(":")
    try:
        block_id, task_id = int(parts[2]), int(parts[3])
        if len(parts) != 4 or block_id <= 0 or task_id < 0:
            raise ValueError
    except (ValueError, IndexError):
        await call.answer("Кнопка устарела", show_alert=True)
        return
    uid = await _owner_user_id()
    if not uid:
        await call.answer("Данные Кай недоступны, попробуй позже", show_alert=True)
        return
    block_gone, task_gone = await trip_mod.cancel_trip(uid, block_id, task_id or None)
    try:
        await call.message.edit_text("❌ Отъезд отменён: блок убрала, задачу про ситтера закрыла." if (block_gone or task_gone)
                                     else "Уже отменено 💅")
    except Exception:  # noqa: BLE001 — сообщение могло устареть
        pass
    _did_on_button(call, role, "отменила отъезд")
    await call.answer("Отменено" if (block_gone or task_gone) else "Уже отменено")


# ── one-shot: «завтра в 19 шашлыки» → бронь без кнопок (admin / friend) ─────

def _longest(role: str) -> float:
    return OWNER_MAX_HOURS if role == "admin" else MAX_HOURS


def _is_quick_booking(message: Message, role: str = "guest") -> bool:
    if role not in ("friend", "admin") or not message.from_user:
        return False
    text = getattr(message, "text", None) or ""
    if text.lstrip().startswith("/"):
        return False
    return parse_quick_booking(text, datetime.now(MSK).date(), _longest(role)) is not None


@router.message(_is_quick_booking, flags=_PERSONAL)
async def on_quick_booking(msg: Message, role: str = "guest") -> None:
    # Тот же гейт, что у nl_slots: в группе с выключенным Privacy не реагируем
    # на обычную болтовню, пока к Заре не обратились.
    if not _bot_addressed(msg):
        return
    q = parse_quick_booking(msg.text or "", datetime.now(MSK).date(), _longest(role))
    if q is None:
        return
    _heard(msg, role)
    start = q.start()
    hours = q.hours or _QUICK_DEFAULT_HOURS
    if start <= datetime.now(timezone.utc):
        await msg.answer("Это время уже пролетело 💅")
        return
    if role == "admin":
        # Кай бронирует себе сама: сразу confirmed, без слотов и без уведомления.
        uid = await _owner_user_id()
        if not uid:
            await msg.answer("Так, минутку — данные Кай сейчас недоступны. Загляни чуть позже 💅")
            return
        from zarya.people_door import get_display_name
        name = (await get_display_name(msg.from_user.id)
                or (msg.from_user.full_name or "").strip() or f"tg:{msg.from_user.id}")
        end = start + timedelta(hours=hours)
        # Пересечение не блокирует (Кай решает сама), но предупреждаем.
        clash = [iv for iv in await busy_intervals(uid, start, end) if iv.overlaps(start, end)]
        b = await create_booking(
            user_id=uid, context="friends", start_at=start,
            end_at=end, status="confirmed", hours=hours,
            requester_tg_id=msg.from_user.id, requester_name=name, note=q.note,
            source="tg_group" if msg.chat.type in ("group", "supergroup") else "tg_dm",
        )
        await _confirm_flow(b, msg.bot)
        privacy.set_stub("Записала 💅")
        note_line = f"\n💬 {html.escape(q.note)}" if q.note else ""
        warn = "".join(
            f"\n⚠️ пересекается с: {html.escape(iv.label or 'занято')} "
            f"{iv.start.astimezone(MSK):%H:%M}–{iv.end.astimezone(MSK):%H:%M}"
            for iv in clash[:3]
        )
        await msg.answer(f"✅ {slot_label(start, hours=hours)}{note_line}{warn}",
                         reply_markup=_cancel_kb(b.id))
        _did(msg, role, f"записала встречу на {slot_label(start, hours=hours)}")
        return
    ep = str(epoch(start))
    if not q.note:  # друг: не хватает только повода — спрашиваем ровно его
        await _ask_purpose(msg.from_user.id, "friends", ep, hours, role, getattr(msg.chat, "id", None))
        await msg.answer(
            f"Записываю на {slot_label(start, hours=hours)}. На что бронируешь? "
            "Одним сообщением — станет названием встречи (например: «шашлыки»)."
        )
        _did(msg, role, "спросила, на что бронировать")
        return
    await _do_book(
        "friends", ep, hours, role,
        from_user=msg.from_user, chat_type=msg.chat.type, reply=msg.answer,
        bot=msg.bot, purpose=q.note, chat_id=getattr(msg.chat, "id", None),
    )


@router.message(Command("start"), flags=_PUBLIC)
async def cmd_start(msg: Message, command: CommandObject = None, role: str = "guest") -> None:
    # #23 follow-up: /start login_<token> deep link from login.heylark.dev —
    # Заря подтверждает вход вместо номера телефона в Telegram Login Widget.
    payload = (command.args if command else None) or ""
    if payload.startswith("wip_"):
        # ?start=wip_<source>: came from the practice site (witchinprod.heylark.dev). Only the
        # source is logged, never who it was; the greeting below stays the usual one.
        source = re.sub(r"[^A-Za-z0-9_-]", "", payload[len("wip_"):])[:60] or "unknown"
        logger.info("start from witchinprod: source=%s", source)
    if payload.startswith("login_"):
        token = payload[len("login_"):]
        pending = await login_tokens_mod.get_pending(token)
        if pending is None:
            await msg.answer("⚠️ Ссылка на вход не найдена — попробуй войти заново на сайте.")
            return
        if pending["status"] == "expired":
            await msg.answer("⏱ Ссылка на вход устарела — обнови страницу логина и попробуй снова.")
            return
        if pending["status"] != "pending":
            await msg.answer("Эта ссылка уже использована.")
            return
        await msg.answer(
            "⭐ Привет! Я Заря — личный ассистент Кай Ларк.\n"
            "Жми кнопку ниже, чтобы войти в сервисы heylark.dev 👇",
            reply_markup=_login_kb(token),
        )
        return
    _heard(msg, role)
    _did(msg, role, "поздоровалась и рассказала, что умею")
    if role == "admin":
        await msg.answer(
            "⭐ Привет, это я! У Кай под контролем 💅\n\n"
            "/requests — заявки, которые ждут подтверждения\n"
            "/bookings — что уже подтверждено (можно отменить)\n"
            "/slots — глянуть свободное время\n"
            "/help — если забыла, что я умею"
        )
        return
    who = "друг" if role == "friend" else "гость"
    name = await _call_name(getattr(msg, "from_user", None), role)
    await msg.answer(
        f"⭐ {f'{name}, привет' if name else 'Привет'}! Я Заря — личная ассистентка Кай.\n"
        f"Сейчас ты у меня как <b>{who}</b>.\n\n"
        "Спроси «когда у Кай окно» или напиши /slots — покажу свободное время "
        "и помогу записаться. /help — если что-то непонятно."
    )


@router.message(Command("help"), flags=_PUBLIC)
async def cmd_help(msg: Message, role: str = "guest") -> None:
    _heard(msg, role)
    _did(msg, role, "показала, что умею и как записаться")
    if role == "admin":
        await msg.answer(
            "⭐ Вот что я умею:\n\n"
            "/requests — заявки на подтверждение (от гостей — из Арканы)\n"
            "/bookings — подтверждённые встречи, отмена по кнопке\n"
            "/slots — твоё свободное время как ты его увидят другие\n"
            "«Уезжаю с 20 ноября по 5 декабря» — закрою эти даты в букинге и поставлю задачу выбрать ситтера для котов\n"
            "Или через браузер — <a href=\"https://booking.heylark.dev\">booking.heylark.dev</a> "
            "(там же настройки окон).\n\n"
            "Подтверждённым — напоминаю за сутки и за 2 часа, обеим сторонам. "
            "Отмена — кнопкой у брони, с обеих сторон.\n"
            "Ответь на бронь — допишу цель.\n\n"
            "И вообще — можешь просто поболтать со мной, не только по делу 💅"
        )
        return
    who = "как другу" if role == "friend" else "как гостю"
    tail = (
        "\n\nИ можно просто поболтать 💅 не только по записи."
        if role == "friend" else ""
    )
    await msg.answer(
        f"⭐ Вот что я умею ({who}):\n\n"
        "/slots — покажу свободные окна у Кай\n"
        "Просто спроси «когда у Кай окно» — тоже сработает.\n"
        "Выбираешь слот → жмёшь кнопку → готово, я записала.\n\n"
        "Или удобнее через браузер — <a href=\"https://booking.heylark.dev\">booking.heylark.dev</a>, "
        "как тебе больше нравится.\n\n"
        "Захочешь отменить — кнопка «❌ Отменить бронь» будет прямо у записи.\n"
        "Ответь на бронь — допишу цель."
        + tail
    )


# ── show slots ──────────────────────────────────────────────────────────────

async def _show_slots(msg: Message, role: str, model_day: Optional[date] = None) -> None:
    uid = await _owner_user_id()
    if not uid:
        await msg.answer("Так, минутку — данные Кай сейчас недоступны. Загляни чуть позже 💅")
        return
    ctx = _ctx_for(role)
    today = date.today()
    # #235: «есть слоты на вторник» раньше игнорировался — отдавала общий
    # список на _SLOT_DAYS дней вперёд, даже если вторник туда не попадал.
    # Явно назван день → отвечаем прямо про него (да/нет), без общего дампа.
    # #498: дополнение («и где») берёт день из памяти, и только потом — из ответа модели.
    named = extract_asked_date(msg.text or "", today)
    remembered = history.last_day(*_ids(msg), role, "slots")
    _heard(msg, role)
    # окна показанного дня уже названы все: «попозже» / «пораньше» идут к соседнему дню с окнами, только правилами
    shift = day_shift(msg.text or "")
    if named is None and remembered is not None and shift:
        await _show_slots_beyond(msg, role, ctx, uid, remembered, shift, today)
        return
    asked = named or follow_up_day(msg.text or "", today, remembered) or model_day
    if asked is not None:
        await _show_slots_for_day(msg, role, ctx, uid, asked)
        return
    # #229: free_slots() возвращает Slot(start, end) объекты, а весь
    # zarya/formatting.py (group_slots_by_day/slot_label/epoch) исторически
    # писан под голые datetime — .astimezone() падал с AttributeError. Раньше
    # сюда просто никогда не доходило (identity_repo падал раньше, #228).
    slots = [s.start for s in await free_slots(uid, ctx, day_from=today, day_to=today + timedelta(days=_SLOT_DAYS))]
    _did(msg, role, "показала список свободных окон" if slots else "ответила, что свободных окон нет", topic="slots")
    if not slots:
        # gib the opaque busy view as a fallback so the answer isn't empty
        now = datetime.now(timezone.utc)
        merged = merge_intervals(await busy_intervals(uid, now, now + timedelta(days=7)))
        if role == "guest" or privacy.is_group(msg.chat):
            await msg.answer(
                "Свободных окон под запись сейчас нет 💅\n"
                "Публичная запись: <a href=\"https://booking.heylark.dev\">booking.heylark.dev</a>"
            )
        else:
            busy_txt = "\n".join(
                f"• занято {s.astimezone(MSK):%d.%m %H:%M}–{e.astimezone(MSK):%H:%M}"
                for s, e in merged[:6]
            ) or "• ничем не занята, но свободного часа в диапазоне не нашла — странно 🤔"
            await msg.answer("Забита под завязку в ближайшую неделю:\n" + busy_txt)
        return

    by_day = group_slots_by_day(slots)
    flat = [s for _, day in by_day for s in day]
    lines = ["🗓 <b>Свободно:</b>"]
    for header, day in by_day:
        lines.append(f"\n<b>{header}</b>: " + ", ".join(f"{s.astimezone(MSK):%H:%M}" for s in day))
    kb = _slots_kb(ctx, flat)
    tail = "\n\nВыбери слот 👇" if kb.inline_keyboard else ""
    await msg.answer("\n".join(lines) + tail, reply_markup=kb, disable_web_page_preview=True)


async def _show_slots_for_day(msg: Message, role: str, ctx: str, uid: str, asked) -> None:
    """#235: спросили про конкретный день — прямой да/нет, без общего дампа."""
    when = f"{day_phrase(asked)} ({asked:%d.%m})"
    slots = [s.start for s in await free_slots(uid, ctx, day_from=asked, day_to=asked)]
    _did(msg, role, f"показала окна {when}" if slots else f"ответила, что {when} всё занято", topic="slots", day=asked)
    if not slots:
        await msg.answer(f"Не, {when} не выйдет — плотно занята 💅")
        return
    times = ", ".join(f"{s.astimezone(MSK):%H:%M}" for s in slots)
    kb = _slots_kb(ctx, slots)
    tail = "\n\nВыбери слот 👇" if kb.inline_keyboard else ""
    await msg.answer(f"Да! {when} свободна: {times}{tail}", reply_markup=kb)


async def _show_slots_beyond(msg: Message, role: str, ctx: str, uid: str, shown: date, shift: int, today: date) -> None:
    """Ближайший после (shift=1) или перед (shift=-1) показанным днём день с окнами, в пределах _SLOT_DAYS и не раньше сегодня."""
    lo, hi = (max(shown, today), today + timedelta(days=_SLOT_DAYS)) if shift > 0 else (today, shown)
    by_day: Dict[date, list] = {}
    if lo <= hi:
        for s in await free_slots(uid, ctx, day_from=lo, day_to=hi):
            by_day.setdefault(s.start.astimezone(MSK).date(), []).append(s.start)
    side = "Позже" if shift > 0 else "Раньше"
    seen = by_day.get(shown)
    if seen:
        edge = max(seen) if shift > 0 else min(seen)
        head = f"{side} {edge.astimezone(MSK):%H:%M} {day_phrase(shown)} ничего"
    else:
        head = f"{day_phrase(shown).capitalize()} всё занято"
    days = sorted(d for d in by_day if (d - shown).days * shift > 0)
    if not days:
        tail = "в следующие дни" if shift > 0 else "в дни до этого"
        await msg.answer(f"{head}, и {tail} тоже пусто 💅")
        _did(msg, role, f"ответила, что {side.lower()} {day_phrase(shown)} окон нет", topic="slots", day=shown)
        return
    day = days[0] if shift > 0 else days[-1]
    slots = by_day[day]
    times = ", ".join(f"{s.astimezone(MSK):%H:%M}" for s in slots)
    lead = "Дальше" if shift > 0 else "До этого"
    kb = _slots_kb(ctx, slots)
    await msg.answer(f"{head} 💅 {lead} {free_day_phrase(day)} ({day:%d.%m}): {times}\n\nВыбери слот 👇", reply_markup=kb)
    _did(msg, role, f"показала окна {day_phrase(day)} ({day:%d.%m})", topic="slots", day=day)


@router.message(Command("slots"), flags=_PUBLIC)
async def cmd_slots(msg: Message, role: str = "guest") -> None:
    await _show_slots(msg, role)


# ── admin agenda: задачи/брони/работы Кай по дням (read-only) ───────────────
# Названия задач видит ТОЛЬКО admin: фильтр режет friend/guest ещё до хендлера,
# а классификатор/on_unrecognized дублируют проверку роли.

def _is_agenda(message: Message, role: str = "guest") -> bool:
    if role != "admin":
        return False
    text = getattr(message, "text", None) or ""
    return not text.lstrip().startswith("/") and wants_agenda(text)


async def _show_agenda(msg: Message, model_day: Optional[date] = None) -> None:
    async with privacy.personal(msg.chat, msg.bot, msg.from_user.id):
        await _agenda_answer(msg, model_day)


async def _agenda_answer(msg: Message, model_day: Optional[date]) -> None:
    from core.booking.agenda import day_agenda
    uid = await _owner_user_id()
    if not uid:
        await msg.answer("Так, минутку — данные Кай сейчас недоступны. Загляни чуть позже 💅")
        return
    today = datetime.now(MSK).date()
    # reply на сообщение самой Зари с датой («(02.12)») — «а что у меня в этот день?»
    reply = getattr(msg, "reply_to_message", None)
    reply_text = ""
    if reply and getattr(reply, "from_user", None) and reply.from_user.id == getattr(msg.bot, "id", None):
        reply_text = reply.text or ""
    text = msg.text or ""
    day_from, day_to = agenda_range(text, today, reply_text)
    if day_from == day_to and extract_asked_date(text, today) is None and date_from_bot_reply(reply_text, today) is None:
        day = follow_up_day(text, today, history.last_day(*_ids(msg), "admin", "agenda")) or model_day
        if day:
            day_from = day_to = day
    _heard(msg, "admin")
    # в память идут только даты: названия дел там не хранятся
    one_day = day_from == day_to
    _did(msg, "admin", f"показала дела на {day_from:%d.%m}" if one_day else f"показала дела с {day_from:%d.%m} по {day_to:%d.%m}",
         topic="agenda", day=day_from if one_day else None)
    items = await day_agenda(uid, day_from, day_to)
    await msg.answer(format_agenda(items, day_from, day_to, today))


@router.message(_is_agenda, flags=_PERSONAL)
async def nl_agenda(msg: Message, role: str = "guest") -> None:
    if not _bot_addressed(msg):
        return
    await _show_agenda(msg)


@router.message(F.text.func(lambda t: wants_slots(t or "")), flags=_PUBLIC)
async def nl_slots(msg: Message, role: str = "guest") -> None:
    # #228: с выключенным Group Privacy бот видит ВСЮ переписку группы — обычная
    # реплика ("открой окно", "у меня свободное время сегодня") легко матчит
    # regex без всякого обращения к боту. Тот же гейт, что и в on_unrecognized.
    if not _bot_addressed(msg):
        return
    await _show_slots(msg, role)


# ── slot picked ─────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("z:slot:"), flags=_PUBLIC)
async def on_slot(call: CallbackQuery, role: str = "guest") -> None:
    _, _, ctx, ep = call.data.split(":", 3)
    if ctx == "friends" and role not in ("friend", "admin"):
        await call.answer("Для этого нужен доступ друга — напиши Кай 🙂", show_alert=True)
        return
    if ctx == "friends":
        buttons = [InlineKeyboardButton(text=f"{h} ч", callback_data=f"z:book:{ctx}:{ep}:{h}")
                   for h in (_OWNER_HOURS if role == "admin" else _FRIEND_HOURS)]
        rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
        await call.message.edit_text(
            f"Отлично! На сколько часов тебя занять? ({slot_label(from_epoch(ep))})",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        _did_on_button(call, role, "спросила, на сколько часов записать")
    else:
        await _ask_purpose_on_button(call, ctx, ep, 1.0, role)
    await call.answer()


@router.callback_query(F.data.startswith("z:book:"), flags=_PUBLIC)
async def on_book(call: CallbackQuery, role: str = "guest") -> None:
    parts = call.data.split(":")
    ctx, ep = parts[2], parts[3]
    hours = float(parts[4]) if len(parts) > 4 else 1.0
    await _ask_purpose_on_button(call, ctx, ep, hours, role)
    await call.answer()


async def _ask_purpose_on_button(call: CallbackQuery, ctx: str, ep: str, hours: float, role: str) -> None:
    """#239: без темы бронь не создаём, ни встречу, ни запись к практике. Следующее сообщение этого
    юзера ловит on_purpose_text (зарегистрирован рано, до nl_slots/фолбэка)."""
    await _ask_purpose(call.from_user.id, ctx, ep, hours, role, getattr(call.message.chat, "id", None))
    await call.message.edit_text(
        "На что бронируешь? Опиши коротко одним сообщением — станет "
        "названием встречи у Кай (например: «шашлыки», «созвон по проекту», «др у Ромы»)."
        if ctx == "friends" else
        "С чем идёшь? Напиши пару слов одним сообщением — передам Кай вместе с заявкой."
    )
    _did_on_button(call, role, "спросила, на что бронировать" if ctx == "friends" else "спросила, с чем человек идёт")


async def _ask_purpose(tg_id: int, ctx: str, ep: str, hours: float, role: str, chat_id) -> None:
    await set_pending(tg_id, {
        "ctx": ctx, "ep": ep, "hours": hours, "role": role, "chat_id": chat_id,
        "ts": datetime.now(timezone.utc).timestamp(),
    })


async def _do_book(ctx: str, ep: str, hours: float, role: str, *,
                    from_user, chat_type: str, reply, bot, purpose: str = "", chat_id=None) -> None:
    uid = await _owner_user_id()
    start = from_epoch(ep)
    end = start + timedelta(hours=hours)
    if start <= datetime.now(timezone.utc):
        await reply("Этот слот уже пролетел 💅")
        return
    clash = await busy_intervals(uid, start, end)
    if any(iv.overlaps(start, end) for iv in clash):
        await reply("Слот только что увели из-под носа. Спроси окна ещё раз — /slots 💅")
        history.add(chat_id, getattr(from_user, "id", None), role, "zarya", "ответила, что выбранный слот уже заняли")
        return

    status = "confirmed" if ctx == "friends" else "pending"
    # #237: имя, которое Кай сама вписала (people.display_name) — вместо
    # ника/имени в Telegram, чтобы не путать друзей.
    from zarya.people_door import get_display_name
    override_name = await get_display_name(from_user.id)
    name = override_name or (from_user.full_name or "").strip() or f"tg:{from_user.id}"
    b = await create_booking(
        user_id=uid, context=ctx, start_at=start, end_at=end, status=status,
        hours=hours, requester_tg_id=from_user.id, requester_name=name, note=purpose,
        requester_contact=f"@{from_user.username}" if getattr(from_user, "username", None) else "",
        source="tg_group" if chat_type in ("group", "supergroup") else "tg_dm",
    )
    when = slot_label(start, hours=hours)
    history.add(chat_id, getattr(from_user, "id", None), role, "zarya",
                f"записала встречу на {when}" if status == "confirmed" else f"отправила заявку на {when}")
    in_group = chat_type in ("group", "supergroup")
    purpose_line = f"\n💬 {html.escape(purpose)}" if purpose else ""
    shown_purpose = "" if in_group else purpose_line      # в группе цель встречи не повторяем
    if status == "confirmed":
        await reply(
            f"✅ Записала: {when}{shown_purpose}\nНапомню за сутки и за 2 часа 💫\n"
            "Ответь на бронь — допишу цель.",
            reply_markup=_cancel_kb(b.id),
        )
        await _confirm_flow(b, bot)
        # Кай, бронирующая сама, не получает уведомление о собственной брони.
        if from_user.id not in config.allowed_ids:
            await _notify_owner(f"⭐ Новая бронь: <b>{html.escape(name)}</b> · {when}{purpose_line}", bot=bot)
        if in_group:  # requester booked in a group chat → confirm in DM too
            await _dm(
                bot, from_user.id,
                f"✅ Записала тебя к Кай: {when} (МСК).{purpose_line}\nНапомню заранее.",
                _cancel_kb(b.id),
            )
    else:
        await reply(
            f"📝 Заявка на {when} принята!{shown_purpose}\nКак только Кай подтвердит — сразу напишу тебе."
        )
        if from_user.id not in config.allowed_ids:
            await _notify_owner(
                f"🃏 <b>Заявка</b>: {html.escape(name)} · {when}{purpose_line}\n"
                f"/requests чтобы подтвердить (#{b.id})",
                bot=bot,
            )


# ── admin cockpit ───────────────────────────────────────────────────────────

@router.message(Command("requests"), flags=_PERSONAL)
async def cmd_requests(msg: Message, role: str = "guest") -> None:
    if role != "admin":
        await msg.answer("Это только для Кай 🙂")
        return
    uid = await _owner_user_id()
    pend = await list_bookings(uid, statuses=("pending",), upcoming_only=True) if uid else []
    _heard(msg, role)
    _did(msg, role, "показала заявки на подтверждение")
    if not pend:
        await msg.answer("Заявок на подтверждение нет ✨")
        return
    for b in pend:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"z:ok:{b.id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"z:no:{b.id}"),
        ]])
        await msg.answer(
            f"🃏 #{b.id} · <b>{html.escape(b.requester_name or '')}</b> · {slot_label(b.start_at, hours=b.hours or 1)}"
            + (f"\n💬 {html.escape(b.note)}" if b.note else "")
            + (f"\n✉️ {html.escape(b.requester_contact)}" if b.requester_contact else ""),
            reply_markup=kb,
        )


async def _mark(call: CallbackQuery, text: str) -> None:
    """Write the outcome on the owner's message. Only the look: everything that matters is already done."""
    try:
        await call.message.edit_text(text)
    except Exception as e:  # noqa: BLE001
        logger.warning("booking message edit failed (%s)", type(e).__name__)


@router.callback_query(F.data.startswith("z:ok:"), flags=_PERSONAL)
async def on_approve(call: CallbackQuery, role: str = "guest") -> None:
    if role != "admin":
        await call.answer("Это не тебе 🙂", show_alert=True)
        return
    b = await _set_status(int(call.data.split(":")[2]), "confirmed")
    if not b:
        await call.answer("Не нашла заявку", show_alert=True)
        return
    when = slot_label(b.start_at, hours=b.hours or 1)
    await _confirm_flow(b, call.bot)
    _did_on_button(call, role, f"подтвердила заявку на {when}")
    await _dm(
        call.bot, b.requester_tg_id or 0,
        f"✅ Кай подтвердила твою запись: {when} (МСК).\n"
        f"Напомню за сутки и за 2 часа 💫",
        _cancel_kb(b.id),
    )
    await _mark(call, f"✅ #{b.id} подтверждена — {html.escape(b.requester_name or '')} · {when}")
    await call.answer()


@router.callback_query(F.data.startswith("z:no:"), flags=_PERSONAL)
async def on_reject(call: CallbackQuery, role: str = "guest") -> None:
    if role != "admin":
        await call.answer("Это не тебе 🙂", show_alert=True)
        return
    b = await _set_status(int(call.data.split(":")[2]), "declined")
    if b:
        when = slot_label(b.start_at, hours=b.hours or 1)
        _did_on_button(call, role, f"отклонила заявку на {when}")
        await _dm(
            call.bot, b.requester_tg_id or 0,
            f"К сожалению, {when} не выйдет 🙏\nПосмотри другие окна: /slots",
        )
        await _mark(call, f"❌ #{b.id} отклонена — {html.escape(b.requester_name or '')}")
    await call.answer()


@router.callback_query(F.data.startswith("z:cx:"), flags=_PUBLIC)
async def on_cancel(call: CallbackQuery, role: str = "guest", tg_id: int = 0) -> None:
    bid = int(call.data.split(":")[2])
    b = await _booking(bid)
    if not b:
        await call.answer("Бронь не найдена", show_alert=True)
        return
    if b.status not in ("pending", "confirmed"):
        await call.answer("Бронь уже неактуальна", show_alert=True)
        return
    is_owner = role == "admin"
    is_requester = bool(tg_id) and tg_id == b.requester_tg_id
    if not (is_owner or is_requester):
        await call.answer("Это не твоя бронь", show_alert=True)
        return
    status = "cancelled_by_owner" if is_owner else "cancelled_by_requester"
    b2 = await _set_status(bid, status) or b
    scheduler.cancel(bid)
    await unlink_booking(b2)
    when = slot_label(b.start_at, hours=b.hours or 1)
    try:
        await call.message.edit_text(f"❌ Бронь #{bid} отменена — {when}")
    except Exception:  # noqa: BLE001 — message may be too old to edit
        pass
    if is_owner:
        await _dm(
            call.bot, b.requester_tg_id or 0,
            f"❌ Кай отменила встречу {when} (МСК). Извини!\nМожно выбрать другое: /slots",
        )
    else:
        await _notify_owner(
            f"❌ <b>{html.escape(b.requester_name or '')}</b> отменил(а) бронь · {when}", bot=call.bot
        )
    _did_on_button(call, role, f"отменила бронь на {when}")
    await call.answer("Отменено")


# ── /start login_<token> confirm/deny ────────────────────────────────────────

@router.callback_query(F.data.startswith("z:login_ok:"), flags=_PUBLIC)
async def on_login_confirm(call: CallbackQuery, tg_id: int = 0) -> None:
    token = call.data.split(":", 2)[2]
    ok = await login_tokens_mod.approve(token, tg_id)
    if not ok:
        await call.message.edit_text("⚠️ Ссылка уже неактуальна.")
        await call.answer()
        return
    name = await _call_name(getattr(call, "from_user", None), await booking_role(tg_id))
    await call.message.edit_text(f"✅ {f'{name}, вход' if name else 'Вход'} подтверждён! Возвращайся на сайт — там уже открыто.")
    await call.answer()


@router.callback_query(F.data.startswith("z:login_no:"), flags=_PUBLIC)
async def on_login_deny(call: CallbackQuery, tg_id: int = 0) -> None:
    token = call.data.split(":", 2)[2]
    await login_tokens_mod.deny(token, tg_id)
    await call.message.edit_text("❌ Вход отклонён.")
    await call.answer()


@router.message(Command("bookings"), flags=_PERSONAL)
async def cmd_bookings(msg: Message, role: str = "guest") -> None:
    if role != "admin":
        await msg.answer("Это только для Кай 🙂")
        return
    uid = await _owner_user_id()
    up = await list_bookings(uid, statuses=("confirmed",), upcoming_only=True) if uid else []
    _heard(msg, role)
    _did(msg, role, "показала подтверждённые встречи")
    if not up:
        await msg.answer("Подтверждённых встреч впереди нет ✨")
        return
    for b in up:
        when = slot_label(b.start_at, hours=b.hours or 1)
        await msg.answer(
            f"✅ #{b.id} · <b>{html.escape(b.requester_name or '')}</b> · {when}"
            + (f"\n💬 {html.escape(b.note)}" if b.note else ""),
            reply_markup=_cancel_kb(b.id),
        )


# ── fallback: любой текст, что не подошёл ни под одно из выше — ЗАРЕГИСТРИРОВАН
# ПОСЛЕДНИМ (aiogram матчит хендлеры по порядку сверху вниз, первый матч выигрывает).
# Без этого в группе (где Telegram и так фильтрует по privacy-mode — сюда доходит
# только команда/@упоминание/реплай боту) любое сообщение мимо wants_slots()
# просто пропадало без ответа. #226.
#
# #226 follow-up: ОДИН Haiku-вызов (zarya/classifier.py) только для того, что
# уже не поймал бесплатный regex/команды — обычный трафик по-прежнему стоит
# ноль токенов. Haiku либо роутит в существующий детерминированный хендлер
# (slots/help), либо сама пишет короткий ответ в характере (intent=chat).
def _bot_addressed(msg: Message) -> bool:
    """В группе — только явное обращение (тег/реплай боту), иначе она читает
    ВСЁ (Group Privacy теперь выключен, #226) и лезла бы с «не поняла» на
    любую реплику между людьми. В ЛС — всегда обращаются к ней."""
    if msg.chat.type not in ("group", "supergroup"):
        return True
    reply = getattr(msg, "reply_to_message", None)
    if reply and getattr(reply, "from_user", None) and reply.from_user.id == msg.bot.id:
        return True
    text_low = (msg.text or "").lower()
    for ent in msg.entities or []:
        if ent.type == "mention":
            mention = text_low[ent.offset:ent.offset + ent.length]
            if mention == f"@{_ZARYA_USERNAME}":
                return True
    return False


@router.message(F.text, flags=_PUBLIC)
async def on_unrecognized(msg: Message, role: str = "guest") -> None:
    if not _bot_addressed(msg):
        return
    text = msg.text or ""
    # Admin написала про отъезд, но диапазон не разобрался (иначе сообщение ушло бы в on_trip). Быстрая бронь и слоты уже обработаны выше
    # по порядку регистрации; сюда доходит только то, что осталось, и до платного вызова классификатора даём подсказку формата.
    if role == "admin" and not text.lstrip().startswith("/") and trip_mod.has_trip_verb(text):
        await msg.answer(_TRIP_HINT)
        return
    past = history.recent(*_ids(msg), role)      # прошлые реплики — до того, как добавить текущую
    _heard(msg, role)
    try:
        from zarya.classifier import classify_zarya
        result = await classify_zarya(text, role=role, history=past, public=privacy.is_group(msg.chat))
    except Exception as e:
        logger.warning("zarya classify failed (%s)", type(e).__name__)
        result = {"intent": "chat", "reply": ""}

    if result["intent"] == "agenda" and role == "admin":
        await _show_agenda(msg, model_day=result.get("day"))
    elif result["intent"] == "slots":
        await _show_slots(msg, role, model_day=result.get("day"))
    elif result["intent"] == "help":
        await cmd_help(msg, role=role)
    else:
        reply = result["reply"] or "Не уловила 💅 Тебе свободные окна показать или рассказать, что я умею (/help)?"
        await msg.answer(reply)
        _did(msg, role, reply)
