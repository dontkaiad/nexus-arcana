"""arcana/handlers/memory.py — тонкий слой Arcana (вся логика в core/memory.py)."""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Dict

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery

import core.memory as mem
from core.repos.memory_repo import _repo as _mem_repo

logger = logging.getLogger("arcana.memory")
router = Router()

BOT_LABEL = "🌒 Arcana"

# Pending auto-suggest: uid → {"text": ..., "user_id": ...}
_pending_auto: Dict[int, dict] = {}

# Auto-suggest счётчик повторений (in-memory как в Nexus tasks).
# Ключ: (uid, intent, нормализованный признак темы) → счётчик.
_autosuggest_counts: dict = defaultdict(lambda: defaultdict(int))
_AUTOSUGGEST_MIN_REPEATS = 3


def _norm_topic(text: str) -> str:
    """Грубый нормализатор «темы»: lowercase, токены ≥3 букв через пробел."""
    return " ".join(re.findall(r"\w{3,}", (text or "").lower()))


async def maybe_auto_suggest(
    message: Message,
    intent: str,
    text: str,
    user_id: str = "",
) -> None:
    """Бамп счётчика повторений по (intent, тема). На 3-м повторении предлагает
    запомнить через handle_memory_auto_suggest. Триггерится только для
    session_done / client_info / ritual_done."""
    if intent not in ("session_done", "session", "client_info",
                       "ritual", "ritual_done"):
        return
    topic = _norm_topic(text)
    if len(topic) < 4:
        return
    uid = message.from_user.id
    bucket = _autosuggest_counts[uid]
    key = f"{intent}::{topic}"
    bucket[key] += 1
    if bucket[key] == _AUTOSUGGEST_MIN_REPEATS:
        try:
            await handle_memory_auto_suggest(message, text, user_id)
        except Exception as e:
            logger.warning("maybe_auto_suggest failed: %s", e)


# ── Handlers (вызываются из arcana/handlers/base.py) ──────────────────────────

async def handle_memory_save(
    message: Message,
    data: dict,
    user_id: str = "",
) -> None:
    text = data.get("text", message.text or "")
    await mem.save_memory(message, text, user_id, BOT_LABEL)


async def handle_memory_search(
    message: Message,
    data: dict,
    user_id: str = "",
) -> None:
    # Исходный текст сообщения, а не `query` классификатора (см. core.classifier.process_item).
    query = (data.get("text") or data.get("query") or "").strip()
    await mem.search_memory(message, query, user_id, del_prefix="arcmem_del")


async def handle_memory_deactivate(
    message: Message,
    data: dict,
    user_id: str = "",
) -> None:
    hint = (data.get("hint") or data.get("text") or "").strip()
    await mem.deactivate_memory(message, hint, user_id)


async def handle_memory_delete(
    message: Message,
    data: dict,
    user_id: str = "",
) -> None:
    hint = (data.get("hint") or data.get("text") or "").strip()
    await mem.delete_memory(
        message, hint, user_id,
        del_prefix="arcmem_del", cancel_cb="arcmem_cancel",
    )


async def handle_memory_auto_suggest(
    message: Message,
    text: str,
    user_id: str = "",
) -> None:
    await mem.auto_suggest_memory(
        message, text, user_id, BOT_LABEL, _pending_auto,
        yes_prefix="arcmem_auto_yes", no_prefix="arcmem_auto_no",
    )


# ── Callbacks ────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("arcmem_del:"))
async def cb_arcmem_del(call: CallbackQuery, user_id: str = "") -> None:
    await call.answer()
    page_id = call.data.split(":", 1)[1]
    try:
        await _mem_repo.archive(page_id, user_id=user_id)
        await call.message.edit_text("🗑 Запись удалена из памяти.")
    except Exception as e:
        logger.error("cb_arcmem_del: %s", e)
        await call.message.edit_text(f"⚠️ Ошибка удаления: {e}")


@router.callback_query(F.data == "arcmem_cancel")
async def cb_arcmem_cancel(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.edit_text("❌ Отмена.")


@router.callback_query(F.data.startswith("arcmem_auto_yes:"))
async def cb_arcmem_auto_yes(call: CallbackQuery) -> None:
    await call.answer()
    uid = int(call.data.split(":", 1)[1])
    pending = _pending_auto.pop(uid, None)
    if not pending:
        await call.message.edit_text("⏱ Сессия истекла.")
        return
    user_id = pending.get("user_id", "")

    async def save(fact, category, link, key):
        return await _mem_repo.save_parsed(fact, category, link, key, BOT_LABEL, user_id=user_id)

    message, keyboard = await mem.store_suggested(pending["text"], user_id, save, "Запомнила")
    if message:
        await call.message.edit_text(message, reply_markup=keyboard)
    else:
        await call.message.edit_text("⚠️ Ошибка записи в базу")


@router.callback_query(F.data.startswith("arcmem_auto_no:"))
async def cb_arcmem_auto_no(call: CallbackQuery) -> None:
    await call.answer()
    uid = int(call.data.split(":", 1)[1])
    _pending_auto.pop(uid, None)
    await call.message.edit_text("✗ Не сохраняю.")


@router.callback_query(F.data.startswith("memall:"))
async def cb_memall(call: CallbackQuery, user_id: str = "") -> None:
    """«Все факты (N)» под ответом своими словами (общая логика — core.memory.expand_all_facts)."""
    await mem.expand_all_facts(call, user_id)


# ── Список найденных записей: чекбоксы / «неактуально» / восстановить / закрыть ─────
# core.memory.search_memory строит клавиатуру (`_build_delete_keyboard`) с callback'ами mem_toggle / mem_deactivate_* /
# mem_reactivate_* / mem_del* / mem_cancel одинаково для обоих ботов, а обработчики жили только в Nexus — в Arcana нажатия на
# галочки не обрабатывались. Регистрируем ТЕ ЖЕ функции (общая логика, без копирования): они работают только с
# общим состоянием core.memory и репозиторием памяти.
from nexus.handlers import memory as _nexus_mem  # noqa: E402

for _prefix, _handler in (
    ("mem_toggle:", _nexus_mem.cb_mem_toggle),
    ("mem_deactivate_selected:", _nexus_mem.cb_mem_deactivate_selected),
    ("mem_deactivate_all:", _nexus_mem.cb_mem_deactivate_all),
    ("mem_reactivate_selected:", _nexus_mem.cb_mem_reactivate_selected),
    ("mem_reactivate_all:", _nexus_mem.cb_mem_reactivate_all),
    ("mem_cancel:", _nexus_mem.cb_mem_cancel),
    ("mem_del_toggle:", _nexus_mem.cb_mem_del_toggle),
    ("mem_delete_selected:", _nexus_mem.cb_mem_delete_selected),
    ("mem_delete_all:", _nexus_mem.cb_mem_delete_all),
):
    router.callback_query(F.data.startswith(_prefix))(_handler)


# Диалог маршрута «Запомни …» (тёзки / создать карточку?) — общий код в core.memory_route_ui
from core import memory_route_ui  # noqa: E402
from core import memory_clash, memory_proposal_ui  # noqa: E402

memory_proposal_ui.register(router)     # «Отменить» / «Объединить» под изменением памяти
memory_clash.register(router)           # «исключение / уже ем» под спором с запретом
memory_route_ui.register(router, "Запомнила")
