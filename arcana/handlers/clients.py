"""arcana/handlers/clients.py — Client CRUD + multi-step creation flow."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from core.client_resolve import is_valid_client_name
from core.claude_client import ask_claude, ask_claude_vision
from arcana.handlers import practice_undo
from core.arcana_gate import clients as clients_gate
from arcana.repos.clients_repo import ClientsRepo, CLIENT_TYPE_PAID, CLIENT_TYPE_FREE, NOT_SAVED

logger = logging.getLogger("arcana.clients")
_repo = ClientsRepo()
MOSCOW_TZ = timezone(timedelta(hours=3))  # серверный fallback, не граница дня юзера


router = Router()

# ── Parse systems ─────────────────────────────────────────────────────────────

PARSE_CLIENT_SYSTEM = (
    "Извлеки данные нового клиента. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"name": "имя", "contact": "@ник или телефон или null", '
    '"request": "запрос или null", "client_type": "Платный" | "Бесплатный" | null}'
    "\n\nclient_type:\n"
    "- 'бесплатно', 'без оплаты', 'по дружбе', 'просто так', 'в подарок' → 'Бесплатный'\n"
    "- иначе → null (код подставит дефолт «Платный»).\n"
    "Никогда не возвращай 'Self' — Self ставится только вручную в Notion."
)

PARSE_CLIENT_INFO = (
    "Извлеки ВСЕ данные о клиенте из текста. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"contacts": [{"value": "@ник или телефон", "label": "личный/рабочий/null"}], '
    '"request": "запрос/тема обращения или null", '
    '"notes": "заметки о характере/подходе или null"}'
)

VISION_CONTACT = (
    "Это скриншот профиля из Telegram, соцсети или контакта телефона. "
    "Извлеки имя/username, день рождения если виден, контакты, заметки. "
    "Ответь ТОЛЬКО JSON без markdown:\n"
    '{"name": "имя если видно или null", '
    '"birthday": "YYYY-MM-DD если видна дата, иначе null", '
    '"contacts": [{"value": "@username или номер", "label": "описание если есть или null"}], '
    '"notes": "любые заметки или null"}'
)

# ── Keyboards ─────────────────────────────────────────────────────────────────

def _confirm_kb(uid: int) -> InlineKeyboardMarkup:
    """«Не найден. Создать?» — из client_info."""
    from core.utils import cancel_button
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="➕ Создать", callback_data=f"client_create_from_search:{uid}"),
        cancel_button("❌ Нет", f"client_cancel:{uid}"),
    ]])


def _duplicate_kb(uid: int) -> InlineKeyboardMarkup:
    """«Нашла совпадение» — из new_client."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Да, это она",  callback_data=f"client_update_existing:{uid}"),
        InlineKeyboardButton(text="➕ Нет, новый",   callback_data=f"client_create_new:{uid}"),
    ]])


def _collecting_kb(uid: int) -> InlineKeyboardMarkup:
    """Режим сбора — всегда виден [✅ Готово]."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Готово", callback_data=f"client_done:{uid}"),
    ]])


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_contacts(contacts: List[Dict[str, str]]) -> str:
    if not contacts:
        return "—"
    parts = []
    for c in contacts:
        val = c.get("value", "")
        label = c.get("label") or ""
        parts.append(f"{val} ({label})" if label else val)
    return ", ".join(parts)


def _card(pending: dict) -> str:
    """Текущее состояние карточки клиента."""
    bday = pending.get("birthday")
    return (
        f"👤 <b>{pending.get('name') or '—'}</b>\n"
        f"📱 {_format_contacts(pending.get('contacts') or [])}\n"
        + (f"🎂 {bday}\n" if bday else "")
        + f"💬 {pending.get('request') or '—'}\n"
        f"📝 {pending.get('notes') or '—'}"
    )


def _parse_json_safe(raw: str) -> dict:
    try:
        cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        return json.loads(cleaned)
    except Exception:
        return {}


def _with_undo(kb: InlineKeyboardMarkup, write_id: int) -> InlineKeyboardMarkup:
    if not write_id:
        return kb
    return InlineKeyboardMarkup(inline_keyboard=[*kb.inline_keyboard, [practice_undo.button("client_undo", write_id)]])


@router.callback_query(F.data.startswith("client_undo:"))
async def cb_client_undo(query: CallbackQuery, user_id: str = "") -> None:
    async def take_back(owner: str, write_id: int) -> str:
        from arcana.pending_clients import delete_pending_client, get_pending_client
        outcome, card = await clients_gate.undo(owner, write_id)
        # the collecting mode still holds what was just taken back and would write it again
        pending = await get_pending_client(query.from_user.id) if card else None
        if pending and str(pending.get("page_id")) == card:
            await delete_pending_client(query.from_user.id)
        return outcome

    await practice_undo.press(query, user_id, take_back)


async def _update_notion(page_id: str, pending: dict) -> "tuple[bool, int]":
    """Записать все накопленные поля в карточку. Заметки дописываются к тому, что в ней есть, а не заменяют:
    там могут лежать строки, перенесённые из «Людей» (#561)."""
    notes = (pending.get("notes") or "").strip()
    if notes:
        card = await _repo.find_by_id(page_id, user_id=pending.get("user_id") or "")
        had = [x for x in ((card.notes if card else "") or "").split("\n") if x.strip()]
        new = [x for x in notes.split("\n") if x.strip() and x not in had]
        notes = "\n".join(had + new) if new else ""
    contact_str = _format_contacts(pending.get("contacts") or [])
    return await clients_gate.change(
        pending.get("user_id") or "",
        page_id,
        contact=contact_str if contact_str and contact_str != "—" else None,
        request=pending.get("request") or None,
        notes=notes or None,
        birthday=pending.get("birthday") or None,
    )


# ── Main handlers ─────────────────────────────────────────────────────────────

_NO_NAME = "⚠️ Не поняла имя клиента. Напиши так: «клиент Имя»."


async def handle_client_info(message: Message, text: str, user_id: str = "") -> None:
    """«клиент Уля» / «что у Ули» → поиск. Найден: полное досье. Нет: предложить создать."""
    from arcana.pending_clients import save_pending_client

    name = (await ask_claude(
        text,
        system="Извлеки только имя клиента. Ответь ТОЛЬКО именем.",
        max_tokens=30,
        role="parse",
        temperature=0,
    )).strip()

    if not is_valid_client_name(name):                    # модель ответила отказом, а не именем (#359)
        await message.answer(_NO_NAME)
        return

    client = await _repo.find(name, user_id=user_id)
    if not client:
        uid = message.from_user.id
        await save_pending_client(uid, {
            "step": "confirm_create",
            "name": name,
            "contacts": [],
            "request": "",
            "notes": "",
            "user_id": user_id,
        })
        await message.answer(
            f"❌ Не нашла «<b>{name}</b>» в базе. Создать?",
            reply_markup=_confirm_kb(uid),
            parse_mode="HTML",
        )
        return

    sessions = await _repo.sessions_for(client.id, user_id=user_id)
    rituals = await _repo.rituals_for(client.id, user_id=user_id)

    total = 0.0
    debt = 0.0
    history = []
    for item in sessions + rituals:
        total += item.amount
        debt += max(0, item.amount - item.paid)
        history.append(f"  {item.date} — {item.description} — {item.amount:.0f}₽")

    debt_str = f"⚠️ {debt:,.0f}₽" if debt > 0 else "✅ 0₽"
    hist_str = "\n".join(history[:5]) or "  (нет записей)"

    # #561: nothing from Memory here — only that the person has a card of their own.
    from arcana.client_side import in_people
    people_line = "\n\n👥 Есть в Людях" if await in_people(user_id, client.id) else ""

    n_sessions = len(sessions)
    n_rituals = len(rituals)

    # #154 C4: Работы клиента (активные + счётчик завершённых).
    works_block = ""
    try:
        from arcana.repos.pg_works_repo import PgWorksRepo
        import html as _html
        from arcana.repos.works_repo import work_deadline_str
        from core.shared_handlers import get_user_tz
        _tz = int(await get_user_tz(message.from_user.id))
        cw = await PgWorksRepo().list_by_client(client.id, user_id)
        active = [w for w in cw if w.status not in ("done", "archived")]
        done_n = len(cw) - len(active)
        if active or done_n:
            lines = [
                f"  ◦ {_html.escape(w.title)}"
                + (f" — до {work_deadline_str(w, _tz).replace(' · 📅 ', '')}" if w.deadline_dt else "")
                for w in active[:5]
            ]
            tail = f"\n  ✅ завершено: {done_n}" if done_n else ""
            body = ("\n".join(lines) or "  (активных нет)") + tail
            works_block = f"\n\n🔮 <b>Работы:</b>\n{body}"
    except Exception as e:
        logger.warning("client card works block failed: %s", e)

    await message.answer(
        f"👤 <b>{client.name}</b>\n"
        f"📱 {client.contact or '—'} · с {client.since or '—'}\n"
        f"💬 {client.request or '—'}\n"
        f"📝 {client.notes or '—'}\n\n"
        f"💰 Всего: {total:,.0f}₽ | Долг: {debt_str}\n"
        f"🃏 Сеансов: {n_sessions} | 🕯 Ритуалов: {n_rituals}\n\n"
        f"<b>История:</b>\n{hist_str}"
        f"{works_block}"
        f"{people_line}",
        parse_mode="HTML",
    )


async def handle_add_client(message: Message, text: str, user_id: str = "") -> None:
    """«создай клиента Уля» → проверка дублей → создать / дополнить / сбор инфы."""
    from arcana.pending_clients import save_pending_client

    raw = await ask_claude(text, system=PARSE_CLIENT_SYSTEM, max_tokens=256,
                           role="parse", temperature=0)
    data = _parse_json_safe(raw)
    name = data.get("name") or ""
    if not is_valid_client_name(name):
        await message.answer(_NO_NAME)
        return

    uid = message.from_user.id

    # ── Проверка дублей ──────────────────────────────────────────────────────
    # her own «new client»: a card with a part of the name is offered too, and she answers by a button
    existing = await clients_gate.find(user_id, name) or await _repo.find(name, user_id=user_id)
    if existing:
        await save_pending_client(uid, {
            "step": "confirm_duplicate",
            "name": existing.name,
            "page_id": existing.id,
            "contacts": [{"value": existing.contact, "label": ""}] if existing.contact else [],
            "request": existing.request,
            "notes": "",
            "user_id": user_id,
        })
        await message.answer(
            f"👤 Нашла <b>{existing.name}</b>\n"
            f"📱 {existing.contact or '—'} · с {existing.since or '—'}\n"
            f"💬 {existing.request or '—'}\n\n"
            f"Дополнить карточку?",
            reply_markup=_duplicate_kb(uid),
            parse_mode="HTML",
        )
        return

    # ── Не найден — создаём сразу ────────────────────────────────────────────
    contact = data.get("contact") or ""
    request = data.get("request") or ""
    parsed_type = (data.get("client_type") or "").strip().lower()
    client_type = (
        CLIENT_TYPE_FREE if parsed_type == "бесплатный"
        else CLIENT_TYPE_PAID
    )
    _, page_id, write_id = await clients_gate.create(
        user_id, name=name, contact=contact, request=request, client_type=client_type)
    if not page_id:
        await message.answer("⚠️ Ошибка записи в Notion.")
        return

    contacts_list = [{"value": contact, "label": ""}] if contact else []

    type_glyph = "🎁" if client_type == CLIENT_TYPE_FREE else "🤝"
    if not contact or not request:
        # Нет всей инфы — режим сбора
        await save_pending_client(uid, {
            "step": "collecting",
            "name": name,
            "page_id": page_id,
            "contacts": contacts_list,
            "request": request,
            "notes": "",
            "user_id": user_id,
        })
        pending_stub = {"name": name, "contacts": contacts_list, "request": request, "notes": ""}
        bot_msg = await message.answer(
            f"👥 Клиент создан · {type_glyph}\n🔮 <b>{name}</b>\n🟢 Активный\n\n{_card(pending_stub)}\n\n"
            f"Скинь инфу: контакт, запрос, заметки.",
            reply_markup=_with_undo(_collecting_kb(uid), write_id),
            parse_mode="HTML",
        )
    else:
        pending_stub = {"name": name, "contacts": contacts_list, "request": request, "notes": ""}
        bot_msg = await message.answer(
            f"👥 Клиент создан · {type_glyph}\n🔮 <b>{name}</b>\n🟢 Активный\n\n{_card(pending_stub)}",
            parse_mode="HTML",
            reply_markup=practice_undo.keyboard("client_undo", write_id),
        )

    # Сохраняем msg → page_id, чтобы reply на это сообщение мог менять тип/имя.
    try:
        from core.message_pages import save_message_page
        await save_message_page(
            chat_id=bot_msg.chat.id,
            message_id=bot_msg.message_id,
            page_id=page_id,
            page_type="client",
            bot="arcana",
        )
    except Exception:
        pass

    # Auto-attach фото если оно пришло в этом же сообщении (caption + photo).
    if getattr(message, "photo", None):
        try:
            from arcana.handlers.client_photo import attach_photo_to_client
            ok = await attach_photo_to_client(message, page_id, user_id=user_id, silent=True)
            if ok:
                await message.answer(f"✨ Создана: <b>{name}</b>. Фото добавлено.", parse_mode="HTML")
        except Exception:
            logger.exception("auto-attach photo on create failed")


async def _handle_collecting(
    message: Message, text: str, pending: dict, user_id: str = ""
) -> None:
    """Режим сбора инфы — каждый текст дополняет карточку и сразу пишет в Notion."""
    from arcana.pending_clients import update_pending_client, get_pending_client

    uid = message.from_user.id
    page_id = pending.get("page_id")

    raw = await ask_claude(text, system=PARSE_CLIENT_INFO, max_tokens=300,
                           role="parse", temperature=0)
    data = _parse_json_safe(raw)

    updates: Dict[str, Any] = {}
    new_contacts = data.get("contacts") or []
    if new_contacts:
        updates["contacts"] = new_contacts  # накапливается в update_pending_client
    if data.get("request"):
        updates["request"] = data["request"]
    if data.get("notes"):
        # #101: передаём только НОВЫЙ фрагмент — мерж с текущим значением
        # делает update_pending_client на свежем state (как contacts), чтобы
        # параллельное сообщение не затёрло заметку по устаревшему pending.
        updates["notes"] = data["notes"]

    if updates:
        await update_pending_client(uid, updates)

    fresh = await get_pending_client(uid) or {**pending, **updates}

    write_id = 0
    if page_id:
        saved, write_id = await _update_notion(page_id, fresh)
        if not saved:
            await message.answer(NOT_SAVED)
            return

    await message.answer(
        f"👥 Клиент обновлён!\n🔮 <b>{fresh.get('name')}</b>\n\n{_card(fresh)}\n\n"
        f"Можешь прислать ещё или нажать Готово.",
        reply_markup=_with_undo(_collecting_kb(uid), write_id),
        parse_mode="HTML",
    )


async def handle_client_photo_input(message: Message, image_b64: str, pending: dict) -> None:
    """Фото в режиме collecting — Vision извлекает контакты, накапливает."""
    from arcana.pending_clients import update_pending_client, get_pending_client

    uid = message.from_user.id
    page_id = pending.get("page_id")

    raw = await ask_claude_vision(
        "Извлеки контакты, имя и день рождения если видны.",
        image_b64,
        system=VISION_CONTACT,
        temperature=0,
    )
    data = _parse_json_safe(raw) if raw else {}

    updates: Dict[str, Any] = {}
    new_contacts = data.get("contacts") or []
    if new_contacts:
        updates["contacts"] = new_contacts  # накапливается
    if data.get("name") and not pending.get("name"):
        updates["name"] = data["name"]

    # #102: ДР — единичное значение. Пусто → пишем сразу. Совпадает → no-op.
    # Отличается → НЕ перезатираем молча (кривой OCR второго скрина), спрашиваем.
    bday = (data.get("birthday") or "").strip()
    existing_bday = (pending.get("birthday") or "").strip()
    bday_conflict = ""
    if bday and bday != existing_bday:
        if not existing_bday:
            updates["birthday"] = bday
        else:
            bday_conflict = bday
            updates["birthday_new"] = bday  # держим до ответа на кнопку

    if updates:
        await update_pending_client(uid, updates)

    fresh = await get_pending_client(uid) or {**pending, **updates}

    write_id = 0
    if page_id:
        saved, write_id = await _update_notion(page_id, fresh)
        if not saved:
            await message.answer(NOT_SAVED)
            return

    await message.answer(
        f"📸 Контакт добавлен\n\n{_card(fresh)}\n\n"
        f"Добавь ещё или нажми Готово.",
        reply_markup=_with_undo(_collecting_kb(uid), write_id),
        parse_mode="HTML",
    )

    if bday_conflict:
        await message.answer(
            f"📅 На фото другая дата рождения: <b>{bday_conflict}</b> "
            f"(сейчас <b>{existing_bday}</b>). Обновить?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Обновить", callback_data=f"client_bday_yes:{uid}"),
                InlineKeyboardButton(text="↩️ Оставить", callback_data=f"client_bday_no:{uid}"),
            ]]),
            parse_mode="HTML",
        )


async def handle_debts(message: Message, user_id: str = "") -> None:
    items = await _repo.all_debts(user_id=user_id)
    if not items:
        await message.answer("✅ Долгов нет.")
        return

    total_debt = sum(i.debt for i in items)
    lines = [
        f"• {i.client_label} — {i.description}: <b>{i.debt:,.0f}₽</b>"
        for i in items
    ]
    await message.answer(
        "⚠️ <b>Долги клиентов:</b>\n\n" +
        "\n".join(lines) +
        f"\n\n💸 Итого: <b>{total_debt:,.0f}₽</b>",
        parse_mode="HTML",
    )


# ── Callback handlers ─────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("client_create_from_search:"))
async def cb_create_from_search(callback: CallbackQuery, user_id: str = "") -> None:
    """«Не найден» → юзер нажал [➕ Создать] → создаём в Notion → collecting."""
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    await callback.answer()

    from arcana.pending_clients import get_pending_client, update_pending_client

    pending = await get_pending_client(uid)
    if not pending:
        await callback.message.edit_text("⏱ Сессия истекла.")
        return

    name = pending.get("name") or ""
    if not is_valid_client_name(name):
        await callback.message.edit_text(_NO_NAME)
        return
    user_nid = pending.get("user_id") or user_id
    _, page_id, write_id = await clients_gate.create(user_nid, name=name)
    if not page_id:
        await callback.message.edit_text("⚠️ Ошибка создания в Notion.")
        return

    await update_pending_client(uid, {"step": "collecting", "page_id": page_id})
    pending_stub = {"name": name, "contacts": [], "request": "", "notes": ""}

    await callback.message.edit_text(
        f"👥 Клиент создан!\n🔮 <b>{name}</b>\n🟢 Активный\n\n{_card(pending_stub)}\n\n"
        f"Скинь инфу: контакт, запрос, заметки.",
        reply_markup=_with_undo(_collecting_kb(uid), write_id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("client_update_existing:"))
async def cb_update_existing(callback: CallbackQuery, user_id: str = "") -> None:
    """«Да, это она» → дополняем существующую карточку → collecting."""
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    await callback.answer()

    from arcana.pending_clients import update_pending_client, get_pending_client
    await update_pending_client(uid, {"step": "collecting"})
    pending = await get_pending_client(uid) or {}

    await callback.message.edit_text(
        f"👥 Дополняем карточку\n🔮 <b>{pending.get('name')}</b>\n\n{_card(pending)}\n\n"
        f"Скинь новые контакты, запрос или заметки.",
        reply_markup=_collecting_kb(uid),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("client_create_new:"))
async def cb_create_new(callback: CallbackQuery, user_id: str = "") -> None:
    """«Нет, новый клиент» → создаём нового → collecting."""
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    await callback.answer()

    from arcana.pending_clients import get_pending_client, update_pending_client

    pending = await get_pending_client(uid)
    if not pending:
        await callback.message.edit_text("⏱ Сессия истекла.")
        return

    name = pending.get("name") or ""
    if not is_valid_client_name(name):
        await callback.message.edit_text(_NO_NAME)
        return
    user_nid = pending.get("user_id") or user_id
    _, page_id, write_id = await clients_gate.create(user_nid, name=name)
    if not page_id:
        await callback.message.edit_text("⚠️ Ошибка создания.")
        return

    await update_pending_client(uid, {
        "step": "collecting",
        "page_id": page_id,
        "contacts": [],
        "request": "",
        "notes": "",
    })
    pending_stub = {"name": name, "contacts": [], "request": "", "notes": ""}

    await callback.message.edit_text(
        f"👥 Новый клиент создан!\n🔮 <b>{name}</b>\n🟢 Активный\n\n{_card(pending_stub)}\n\n"
        f"Скинь инфу: контакт, запрос, заметки.",
        reply_markup=_with_undo(_collecting_kb(uid), write_id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("client_done:"))
async def cb_done(callback: CallbackQuery, user_id: str = "") -> None:
    """Завершить сбор — показать итоговую карточку, очистить pending."""
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    from arcana.pending_clients import get_pending_client, delete_pending_client
    pending = await get_pending_client(uid) or {}
    await delete_pending_client(uid)
    if pending.get("page_id") and not await _repo.find_by_id(pending["page_id"], user_id=pending.get("user_id") or user_id):
        await callback.answer("Не записалось")
        await callback.message.edit_text(NOT_SAVED)
        return
    await callback.answer("Сохранено")

    await callback.message.edit_text(
        f"✅ <b>{pending.get('name') or 'Клиент'}</b> сохранён\n\n{_card(pending)}",
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("client_bday_yes:"))
async def cb_bday_yes(callback: CallbackQuery, user_id: str = "") -> None:
    """#102: подтверждение перезаписи дня рождения новым распознанным значением."""
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    from arcana.pending_clients import get_pending_client, update_pending_client
    pending = await get_pending_client(uid) or {}
    new_bday = (pending.get("birthday_new") or "").strip()
    if not new_bday:
        await callback.answer("Нечего обновлять")
        await callback.message.edit_text("📅 Дата рождения не изменена.")
        return
    await update_pending_client(uid, {"birthday": new_bday, "birthday_new": None})
    fresh = await get_pending_client(uid) or {}
    if fresh.get("page_id") and not (await _update_notion(fresh["page_id"], fresh))[0]:
        await callback.answer("Не записалось")
        await callback.message.edit_text(NOT_SAVED)
        return
    await callback.answer("Обновлено")
    await callback.message.edit_text(f"📅 Дата рождения обновлена: <b>{new_bday}</b>", parse_mode="HTML")


@router.callback_query(F.data.startswith("client_bday_no:"))
async def cb_bday_no(callback: CallbackQuery, user_id: str = "") -> None:
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    from arcana.pending_clients import update_pending_client
    await update_pending_client(uid, {"birthday_new": None})
    await callback.answer("Оставлено как есть")
    await callback.message.edit_text("↩️ Дата рождения не изменена.")


@router.callback_query(F.data.startswith("client_cancel:"))
async def cb_cancel(callback: CallbackQuery, user_id: str = "") -> None:
    uid = int(callback.data.split(":", 1)[1])
    if uid != callback.from_user.id:
        return
    await callback.answer("Отменено")

    from arcana.pending_clients import delete_pending_client
    await delete_pending_client(uid)
    await callback.message.edit_text("❌ Отменено.")
