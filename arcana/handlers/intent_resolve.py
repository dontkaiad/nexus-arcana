"""arcana/handlers/intent_resolve.py — разрешение неоднозначных интентов.

Кейсы:
1. «сделать ритуал на Нюше» без глагола времени и структуры —
   запланировать (Работа) или уже провела (Ритуал).
2. «сделать X» где X не похож на практику — это бытовая задача (Nexus)
   или общая работа практики? (по CLAUDE.md бытовое → редирект в Nexus).
"""
from __future__ import annotations

import hashlib
import logging
import re as _re
import time
from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from core import pending_kv
from core.utils import message_as_actor
from core.verb_tense import DONE, PLANNED, has_past_form, tense_of
from nexus.repos.pg_tasks_repo import PgTasksRepo
logger = logging.getLogger("arcana.intent_resolve")

_tasks_repo = PgTasksRepo()
_REDIRECT_TTL = 86400

router = Router()

# #154 стадия 4: явный маркер «это про меня» — тогда self/клиент не спрашиваем.
_SELF_MARKER = _re.compile(
    r"(\bсебе\b|на\s+себя|для\s+себя|\bсебя\b|\bмне\b|\bя\b|\bмой\b|\bмоя\b|"
    r"\bмоё\b|\bмоего\b|\bсвой\b|\bсвою\b|личн(ый|ая|ое|ым|ого))",
    _re.IGNORECASE,
)


def is_self_marked(text: str) -> bool:
    """Текст явно говорит, что расклад/ритуал для самой Кай."""
    return bool(_SELF_MARKER.search(text or ""))


def _slug(text: str) -> str:
    return hashlib.sha1(
        f"{text}{int(time.time())}".encode("utf-8")
    ).hexdigest()[:12]


def _disambig_kb(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="📅 Запланировать (Работа)",
            callback_data=f"intent_planned:{slug}",
        ),
        InlineKeyboardButton(
            text="✅ Уже провела (Ритуал)",
            callback_data=f"intent_done:{slug}",
        ),
    ]])


async def ask_ritual_disambiguation(
    message: Message, text: str, user_id: str,
) -> None:
    """Сохраняем text + user_id в pending_tarot, шлём 2 кнопки."""
    from arcana.pending_tarot import save_pending
    slug = _slug(text)
    await save_pending(message.from_user.id, {
        "type": "intent_resolve_pending",
        "slug": slug,
        "text": text,
        "user_id": user_id,
    })
    await message.answer(
        "🤔 Это надо запланировать или уже сделала?",
        reply_markup=_disambig_kb(slug),
    )


async def _resume_with_handler(
    call: CallbackQuery, slug: str, handler_kind: str,
) -> None:
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "intent_resolve_pending":
        return
    text = pending.get("text") or ""
    user_id = pending.get("user_id") or ""
    await delete_pending(call.from_user.id)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    message_as_actor(call)
    if handler_kind == "planned":
        from arcana.handlers.works import handle_add_work
        await handle_add_work(call.message, text, user_id)
    elif handler_kind == "done":
        from arcana.handlers.rituals import handle_add_ritual
        await handle_add_ritual(call.message, text, user_id)


# ── Practice vs Nexus redirect ───────────────────────────────────────────────

_PRACTICE_KEYWORDS = _re.compile(
    r"\b("
    r"ритуал\w*|расклад\w*|разложит\w*|разложу|сеанс\w*|приворот\w*|"
    r"очищен\w+|очистит\w*|защит\w+|гадан\w+|погадат\w*|таро|"
    r"гримуар\w*|свеч\w+|колод\w+|заговор\w*|руни\w+|"
    r"финансов\w+|любовн\w+|защитн\w+|отворот\w*|клиент\w*|"
    r"триплет\w*|дно\s+колоды|карты"
    r")\b",
    _re.IGNORECASE,
)


# ── Детерминированный pre-filter (как regex-pre-filter'ы Nexus classify) ─────
# Решение «ритуал/расклад/сеанс …» не должно зависеть от LLM: при сбое/лимите API
# роутер возвращал "" и пользователь получал меню «Не поняла». Принцип проекта —
# детерминизм там, где признак читается из текста.

_COMMAND_START_RE = _re.compile(r"^\s*(ритуал|расклад|сеанс)\b", _re.IGNORECASE)
# Поиск/удаление/статистика/вопрос — не создание: оставляем LLM (как исключения в Nexus).
_NOT_CREATE_RE = _re.compile(
    r"(удали\w*|убери|покажи\w*|найди|поищи|статистик\w*|сколько|что\s+(было|падало|выпадало)|\?)",
    _re.IGNORECASE,
)
def deterministic_intent(text: str):
    """Intent без LLM для сообщений, начинающихся с «ритуал / расклад / сеанс».

    Возвращает intent роутера или None (тогда решает LLM). Время берётся из формы глагола и даты
    (core/verb_tense.py, #541):
      - сделано                   → ritual_done / session_done
      - запланировано             → ritual_planned / session_planned
      - «ритуал …» без того и другого → ritual_ambiguous (переспрос)
      - «расклад/сеанс …»: инфинитив тут может быть вопросом расклада, поэтому «запланировано» только по дате,
        иначе None (может быть ввод карт — решает LLM)
    """
    m = _COMMAND_START_RE.match(text or "")
    if not m or _NOT_CREATE_RE.search(text):
        return None
    if m.group(1).lower() == "ритуал":
        return {DONE: "ritual_done", PLANNED: "ritual_planned"}.get(tense_of(text), "ritual_ambiguous")
    if has_past_form(text):
        return "session_done"
    from arcana.handlers.work_preview import looks_like_deadline_clarification
    return "session_planned" if looks_like_deadline_clarification(text) else None


def looks_like_practice(text: str) -> bool:
    """Текст содержит хотя бы один маркер эзотерической практики.

    Маркер — явное слово (ритуал/расклад/таро/…) ИЛИ упоминание места
    практики из закрытой таксономии ``ritual_place`` (кладбище/перекрёсток/
    водоём/церковь/лес — см. core/ritual_places.py). «Работа на кладбище» —
    это практика, не бытовая задача.
    """
    from core.ritual_places import mentions_ritual_place
    return bool(_PRACTICE_KEYWORDS.search(text or "")) or mentions_ritual_place(text)


def _practice_kb(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✨ Практика (Аркана)",
            callback_data=f"intent_practice:{slug}",
        ),
        InlineKeyboardButton(
            text="☀️ Общая (в Nexus)",
            callback_data=f"intent_nexus:{slug}",
        ),
    ]])


async def ask_practice_or_nexus(
    message: Message, text: str, user_id: str,
) -> None:
    """Текст похож на бытовую задачу — переспросить куда записать."""
    from arcana.pending_tarot import save_pending
    slug = _slug(text)
    await save_pending(message.from_user.id, {
        "type": "practice_or_nexus_pending",
        "slug": slug,
        "text": text,
        "user_id": user_id,
    })
    await message.answer(
        "❓ Это про практику или общая задача?",
        reply_markup=_practice_kb(slug),
    )


def _redirect_kind(slug: str) -> str:
    return f"nexus_redirect:{slug}"


async def send_nexus_redirect(message: Message, original_text: str, user_id: str = "") -> None:
    """«Это бытовая задача»: ничего не записываем, но текст держим под двумя кнопками (#541)."""
    from core.utils import react
    slug = _slug(original_text)
    pending_kv.save(message.from_user.id, _redirect_kind(slug),
                    {"text": original_text, "user_id": user_id}, ttl=_REDIRECT_TTL)
    await message.answer(
        "☀️ Это похоже на бытовую задачу. Куда записать?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✨ Это практика", callback_data=f"redir_practice:{slug}"),
            InlineKeyboardButton(text="☀️ В Nexus", callback_data=f"redir_nexus:{slug}"),
        ]]),
    )
    await react(message, "😈")


async def _go_practice(message: Message, text: str, user_id: str) -> None:
    """Тот же текст дальше по пути практики: сделано → запись, в планах → работа, непонятно → вопрос."""
    low = text.lower()
    cards = "расклад" in low or "карт" in low
    tense = tense_of(text)
    if tense == DONE:
        if cards:
            from arcana.handlers.sessions import handle_add_session
            await handle_add_session(message, text, user_id)
        else:
            from arcana.handlers.rituals import handle_add_ritual
            await handle_add_ritual(message, text, user_id)
    elif tense == PLANNED:
        from arcana.handlers.works import handle_add_work
        await handle_add_work(message, text, user_id)
    else:
        await ask_ritual_disambiguation(message, text, user_id)


async def _create_nexus_task(text: str, user_id: str) -> bool:
    """Задача в Nexus из того же текста, без перепечатывания и без модели."""
    if not user_id:
        return False  # дело без владельца не пишем
    from core.props import _relation, _select, _status, _title
    try:
        task_id = await _tasks_repo.create("", {
            "Задача": _title(text[:200]),
            "Статус": _status("Not started"),
            "Приоритет": _select("🟡 Важно"),
            "Категория": _select("💳 Прочее"),
            "Заметка": {"rich_text": [{"text": {"content": text}}]},
            "🪪 Пользователи": _relation(user_id),
        })
    except Exception as e:
        logger.error("nexus task from arcana failed: %s", type(e).__name__)
        return False
    return bool(task_id)


async def _save_to_nexus(call: CallbackQuery, text: str, user_id: str) -> bool:
    if not await _create_nexus_task(text, user_id):
        await call.message.answer("⚠️ Не получилось записать в Nexus. Нажми ещё раз.")
        return False
    await call.message.answer(f"☀️ Записала в задачи Nexus: «{text}»", parse_mode=None)
    return True


async def _take_redirect(call: CallbackQuery) -> tuple[str, dict | None]:
    await call.answer()
    kind = _redirect_kind(call.data.split(":", 1)[1])
    # pop before the await of the write: a second press must not make a second record
    pending = pending_kv.pop(call.from_user.id, kind, ttl=_REDIRECT_TTL)
    if not pending:
        await call.message.answer("⏰ Эта кнопка уже сработала или устарела. Напиши ещё раз.")
    return kind, pending


async def _drop_keyboard(call: CallbackQuery) -> None:
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("redir_practice:"))
async def cb_redirect_practice(call: CallbackQuery) -> None:
    _, pending = await _take_redirect(call)
    if not pending:
        return
    await _drop_keyboard(call)
    message_as_actor(call)
    await _go_practice(call.message, pending["text"], pending.get("user_id") or "")


@router.callback_query(F.data.startswith("redir_nexus:"))
async def cb_redirect_nexus(call: CallbackQuery) -> None:
    kind, pending = await _take_redirect(call)
    if not pending:
        return
    if await _save_to_nexus(call, pending["text"], pending.get("user_id") or ""):
        await _drop_keyboard(call)
    else:
        pending_kv.save(call.from_user.id, kind, pending, ttl=_REDIRECT_TTL)


@router.callback_query(F.data.startswith("intent_practice:"))
async def cb_intent_practice(call: CallbackQuery) -> None:
    await call.answer()
    slug = call.data.split(":", 1)[1]
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "practice_or_nexus_pending":
        return
    text = pending.get("text") or ""
    user_id = pending.get("user_id") or ""
    await delete_pending(call.from_user.id)
    await _drop_keyboard(call)
    from arcana.handlers.works import handle_add_work
    await handle_add_work(call.message, text, user_id)


@router.callback_query(F.data.startswith("intent_nexus:"))
async def cb_intent_nexus(call: CallbackQuery) -> None:
    await call.answer()
    slug = call.data.split(":", 1)[1]
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "practice_or_nexus_pending":
        return
    await delete_pending(call.from_user.id)
    if await _save_to_nexus(call, pending.get("text") or "", pending.get("user_id") or ""):
        await _drop_keyboard(call)
    else:
        from arcana.pending_tarot import save_pending
        await save_pending(call.from_user.id, pending)


# ── Pending: уточнение к старой работе vs новое сообщение ───────────────────

def _clarify_kb(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✏️ Уточнение",
            callback_data=f"clarify_keep:{slug}",
        ),
        InlineKeyboardButton(
            text="🆕 Новое",
            callback_data=f"clarify_new:{slug}",
        ),
    ]])


async def ask_clarify_or_new(message: Message, text: str, title: str) -> None:
    """У пользователя висит pending-работа, новый текст не похож ни на
    дедлайн-уточнение, ни на явный новый intent — переспросить."""
    from arcana.pending_tarot import save_pending
    slug = _slug(text)
    await save_pending(message.from_user.id, {
        "type": "clarify_or_new_pending",
        "slug": slug,
        "text": text,
    })
    await message.answer(
        f"❓ У тебя есть незавершённая работа «{title}».\n"
        f"Это уточнение к ней или новое сообщение?",
        reply_markup=_clarify_kb(slug),
    )


@router.callback_query(F.data.startswith("clarify_keep:"))
async def cb_clarify_keep(call: CallbackQuery) -> None:
    """«✏️ Уточнение» — отдаём текст в work_preview clarification."""
    await call.answer()
    slug = call.data.split(":", 1)[1]
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "clarify_or_new_pending":
        return
    text = pending.get("text") or ""
    await delete_pending(call.from_user.id)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    # Эмулируем «уточнение» — подменяем text сообщения и зовём handler
    call.message.text = text
    call.message.from_user = call.from_user
    from arcana.handlers.work_preview import handle_work_clarification
    await handle_work_clarification(call.message, confirmed=True)


@router.callback_query(F.data.startswith("clarify_new:"))
async def cb_clarify_new(call: CallbackQuery) -> None:
    """«🆕 Новое» — дропаем work-pending, шлём текст в обычный route."""
    await call.answer()
    slug = call.data.split(":", 1)[1]
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "clarify_or_new_pending":
        return
    text = pending.get("text") or ""
    await delete_pending(call.from_user.id)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    from arcana.handlers.work_preview import drop_pending
    drop_pending(call.from_user.id)
    call.message.text = text
    call.message.from_user = call.from_user
    from arcana.handlers.base import route_message
    await route_message(call.message, user_id="")


# ── #154 стадия 4: ритуал — self или клиент ─────────────────────────────────

def _ritual_sc_kb(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🌟 Себе", callback_data=f"rit_sc_self:{slug}"),
        InlineKeyboardButton(text="👤 Для клиента", callback_data=f"rit_sc_client:{slug}"),
    ]])


async def ask_ritual_self_or_client(
    message: Message, text: str, user_id: str, subject: str,
) -> None:
    from arcana.pending_tarot import save_pending
    slug = _slug(text)
    await save_pending(message.from_user.id, {
        "type": "ritual_self_or_client_pending",
        "slug": slug,
        "text": text,
        "user_id": user_id,
        "subject": subject,
    })
    await message.answer(
        f"🕯️ Ритуал на «{subject}» — это для тебя или для клиента?",
        reply_markup=_ritual_sc_kb(slug),
    )


async def _ritual_sc_resume(call: CallbackQuery, slug: str, choice: str) -> None:
    from arcana.pending_tarot import get_pending, delete_pending, save_pending
    pending = await get_pending(call.from_user.id) or {}
    if pending.get("slug") != slug or pending.get("type") != "ritual_self_or_client_pending":
        return
    text = pending.get("text") or ""
    user_id = pending.get("user_id") or ""
    await delete_pending(call.from_user.id)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    call.message.from_user = call.from_user
    from arcana.handlers.rituals import handle_add_ritual
    if choice == "self":
        await handle_add_ritual(call.message, text, user_id, forced_self=True)
    else:
        # Просим имя клиента следующим сообщением.
        await save_pending(call.from_user.id, {
            "type": "awaiting_ritual_client_name",
            "text": text,
            "user_id": user_id,
        })
        await call.message.answer("👤 Напиши имя клиента:")


async def handle_ritual_client_name(message: Message, text: str, user_id: str) -> bool:
    """route_message: pending «жду имя клиента для ритуала» → досохранить."""
    from arcana.pending_tarot import get_pending, delete_pending
    pending = await get_pending(message.from_user.id) or {}
    if pending.get("type") != "awaiting_ritual_client_name":
        return False
    orig = pending.get("text") or ""
    uid = pending.get("user_id") or user_id
    await delete_pending(message.from_user.id)
    from arcana.handlers.rituals import handle_add_ritual
    await handle_add_ritual(message, orig, uid, forced_client_name=text.strip())
    return True


@router.callback_query(F.data.startswith("rit_sc_self:"))
async def cb_rit_sc_self(call: CallbackQuery) -> None:
    await call.answer()
    await _ritual_sc_resume(call, call.data.split(":", 1)[1], "self")


@router.callback_query(F.data.startswith("rit_sc_client:"))
async def cb_rit_sc_client(call: CallbackQuery) -> None:
    await call.answer()
    await _ritual_sc_resume(call, call.data.split(":", 1)[1], "client")


@router.callback_query(F.data.startswith("intent_planned:"))
async def cb_intent_planned(call: CallbackQuery) -> None:
    await call.answer()
    slug = call.data.split(":", 1)[1]
    await _resume_with_handler(call, slug, "planned")


@router.callback_query(F.data.startswith("intent_done:"))
async def cb_intent_done(call: CallbackQuery) -> None:
    await call.answer()
    slug = call.data.split(":", 1)[1]
    await _resume_with_handler(call, slug, "done")
