"""arcana/handlers/delete.py — generic /delete (PG soft-archive)."""
from __future__ import annotations

import logging
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram import Router, F
from core import pending_kv
from core.deleter import (
    parse_delete_intent, select_records, archive_records, format_record,
    GATED_DOMAINS, restore_rituals,
)
from core import pending_kv

router = Router()
logger = logging.getLogger("arcana.delete")

# target (domain) → human label
ARCANA_DOMAINS = {
    "sessions": "🃏 Сеансы",
    "rituals":  "🕯️ Ритуалы",
    "clients":  "👤 Клиенты",
}

PARSE_TARGET_SYSTEM = """Определи что удаляем в боте Arcana. Ответь ТОЛЬКО одним словом:
sessions — сеансы, расклады, таро
rituals  — ритуалы
clients  — клиенты
unknown  — непонятно"""

# uid → (domain, [ids], scope) — domain хранится ВМЕСТЕ с ids (проверка на confirm)
_KIND = "delete_arcana"      # переживает деплой между вопросом и нажатием (#369)
_TTL = 3600

_UNDO = "ritual_delete_undo"
_UNDO_TTL = 86400


async def handle_delete(message: Message, text: str, user_id: str = "") -> None:
    from core.claude_client import ask_claude

    # fail-closed: без пользователя ничего не выбираем/не удаляем
    if not user_id:
        await message.answer("⚠️ Не могу определить пользователя — удаление отменено.")
        return

    target = (await ask_claude(text, system=PARSE_TARGET_SYSTEM, max_tokens=10, temperature=0, role="parse")).strip().lower()
    if target not in ARCANA_DOMAINS:
        await message.answer("⚠️ Уточни что удалить: сеансы, ритуалы или клиенты.")
        return

    if target in GATED_DOMAINS:
        await message.answer("🚫 Удаление клиентов пока недоступно.")
        return

    label = ARCANA_DOMAINS[target]
    intent = await parse_delete_intent(text)
    scope = intent["scope"]

    from core.location import get_user_tz
    tz_offset = await get_user_tz(message.from_user.id) if message.from_user else 3

    records = await select_records(
        target, scope,
        date=intent.get("date"), month=intent.get("month"),
        count=int(intent.get("count") or 1),
        user_id=user_id, tz_offset=tz_offset,
    )
    if not records:
        await message.answer("📭 Записей не найдено.")
        return

    previews = [format_record(r) for r in records[:10]]
    preview_text = "\n".join(f"• {p}" for p in previews if p)
    if len(records) > 10:
        preview_text += f"\n... и ещё {len(records) - 10}"

    uid = message.from_user.id
    pending_kv.save(uid, _KIND, {"domain": target, "ids": [r["id"] for r in records]}, ttl=_TTL)

    from core.utils import cancel_button
    confirm_cb = f"del_confirm_arcana:{target}"
    if scope == "all":
        prompt = f"⚠️ Удалить ВСЕ {len(records)} записей · {label}?\n\n{preview_text}"
        btn = f"⚠️ Да, удалить ВСЕ ({len(records)})"
    else:
        prompt = f"{label} — найдено {len(records)} записей:\n\n{preview_text}\n\nУдалить?"
        btn = f"🗑 Да, удалить ({len(records)})"
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        cancel_button(btn, confirm_cb),
        InlineKeyboardButton(text="❌ Отмена", callback_data="del_cancel_arcana"),
    ]])
    await message.answer(prompt, reply_markup=kb)


@router.callback_query(F.data.startswith("del_confirm_arcana"))
async def confirm_delete(call: CallbackQuery) -> None:
    uid = call.from_user.id
    pending = pending_kv.pop(uid, _KIND, ttl=_TTL)
    if not pending:
        await call.answer("Ничего не найдено.")
        return
    domain, ids = pending["domain"], pending["ids"]
    # guard: домен в кнопке должен совпасть с тем, что сохранено
    cb_domain = call.data.split(":", 1)[1] if ":" in call.data else ""
    if cb_domain != domain:
        await call.message.edit_text("⚠️ Сессия устарела — повтори /delete.")
        await call.answer()
        return

    from core.user_manager import get_user_id
    deleted = await archive_records(domain, ids, await get_user_id(uid) or "")
    back = None
    if domain == "rituals" and deleted:
        pending_kv.save(uid, _UNDO, {"ids": ids}, ttl=_UNDO_TTL)
        back = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩️ Вернуть", callback_data="del_restore_arcana"),
        ]])
    await call.message.edit_text(f"✅ Удалено (в архив): {deleted}", reply_markup=back)
    await call.answer()


@router.callback_query(F.data == "del_restore_arcana")
async def restore_deleted(call: CallbackQuery) -> None:
    undo = pending_kv.pop(call.from_user.id, _UNDO, ttl=_UNDO_TTL)
    if not undo:
        await call.answer("Возвращать уже нечего.")
        return
    from core.user_manager import get_user_id
    restored = await restore_rituals(undo["ids"], await get_user_id(call.from_user.id) or "")
    await call.message.edit_text(f"↩️ Вернула: {restored}")
    await call.answer()


@router.callback_query(F.data == "del_cancel_arcana")
async def cancel_delete(call: CallbackQuery) -> None:
    pending_kv.delete(call.from_user.id, _KIND)
    await call.message.edit_text("❌ Отмена. Ничего не удалено.")
    await call.answer()
