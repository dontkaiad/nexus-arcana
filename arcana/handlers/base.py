"""arcana/handlers/base.py"""
from __future__ import annotations

import logging
import re
import traceback as tb

from aiogram import Router
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, PhotoSize
from core import memory_secrets
from arcana import intake
from arcana.handlers.reactions import reaction_for
from arcana.repos import thoughts_repo
from core import llm_health, said_at
from core.verb_tense import DONE, PLANNED, tense_of
from core.claude_client import LLMUnavailable, ask_claude
from core.config import config as _cfg
from core.error_log import log_error
from core.utils import message_as_actor, react

router = Router()
logger = logging.getLogger("arcana.base")

# #206/#208: «не поняла, висят кнопки» — на SQLite (core.pending_kv), не в
# память: частый auto-reload на деплое иначе роняет диалог.
from core import pending_kv as _pkv
_PK_UNKNOWN = "arcana_unknown_clarify"   # {"text": str, "user_id": str}
_UNKNOWN_TTL = 300  # 5 мин

ROUTER_SYSTEM = """Сначала исправь опечатки, потом определи тип. Ответь ТОЛЬКО одним словом.

Примеры исправлений: расклд→расклад, ртуал→ритуал, клент→клиент, сенс→сеанс, расклд→расклад, клиент→клиент, ртуал→ритуал.

ВАЖНО: глагол в инфинитиве («сделать», «провести», «разложить», «закупить», «подготовить») = ЗАПЛАНИРОВАНО (*_planned). Прошедшее время («сделала», «провела», «разложила», «отработала», «закупила») = СДЕЛАНО (*_done). НИКОГДА не выбирай *_done для инфинитива.

Типы:
new_client   — явное создание клиента: «создай», «добавь клиента», «новый клиент»
client_info  — поиск/просмотр клиента: просто «клиент Имя», «что у Ани», «покажи клиента»
session_search — поиск прошлых раскладов: «что падало на X», «расклады на X», «расклады про X», «покажи расклад про»
session_done — РАСКЛАД УЖЕ СДЕЛАН: ввод с картами триплета («шут маг жрица», «1) что думает — карты»), ИЛИ прошедшее время («разложила», «выпало», «делала расклад»).
session_planned — РАСКЛАД ЗАПЛАНИРОВАН: инфинитив «разложить X», «сделать расклад X», «надо разложить», БЕЗ карт.
ritual_done  — РИТУАЛ УЖЕ ПРОВЕДЁН: ТОЛЬКО прошедшее время «провела», «сделала ритуал», «отработала», «закончила», «вчера делала», + детали структуры/сил.
ritual_planned — РИТУАЛ ЗАПЛАНИРОВАН: инфинитив «сделать ритуал», «провести», «надо сделать», «нужно провести», «запланировать», «хочу сделать», обычно без структуры. ВКЛЮЧАЕТ «закупить свечи», «подготовить колоду» если связано с ритуалом.
ritual_ambiguous — НЕОДНОЗНАЧНО: «ритуал на нюше» / «приворот для Нюши» БЕЗ глагола вообще — нужно переспросить planned vs done.
debt         — долги клиентов
tarot_interp — трактовка таро
delete       — удалить записи («удали», «удалить», «убери»)
work_done    — работа ПО ПРАКТИКЕ сделана (прошедшее время) с эзо-маркером.
work_list    — список работ, что делать по практике
nexus_redirect — БЫТОВЫЕ задачи и финансы. Любое «сделать X», «купить Y», «позвонить Z», «написать», «починить», «созвон», «миниапп», «код», «запись врача» БЕЗ слов про практику (ритуал/расклад/таро/клиент/свечи/колода) → nexus_redirect. Слово «задача» — всегда nexus_redirect. Бытовые покупки → nexus_redirect. НО: упоминание места практики (кладбище/погост/могила, перекрёсток/распутье, водоём/озеро/пруд/речка, церковь/храм/часовня, лес/роща/чаща) = это Аркана (ritual_planned / ritual_done), НЕ nexus_redirect.
finance      — финансы практики, сколько заработала, расходы, прибыль
grimoire_add    — записать в гримуар (заговор, рецепт, комбинация, заметка)
grimoire        — открыть гримуар, посмотреть записи
grimoire_search — поиск в гримуаре
memory_save     — «запомни …», «запиши в память …», «не забудь что …»
memory_search   — «что я помню о X», «помнишь про X», «напомни про X»
memory_deactivate — «забудь X», «X больше неактуально», «отметь как старое»
memory_delete   — «удали из памяти X», «вычеркни из памяти X»
verify       — отметить что расклад/ритуал сбылся/не сбылся
stats        — статистика, процент сбывшихся
unknown      — остальное

ПРИМЕРЫ (Haiku — следуй паттерну строго):
Вход: «сделать ритуал нюше»
Выход: ritual_planned
Вход: «провела нюше ритуал на защиту»
Выход: ritual_done
Вход: «разложу нюше на работу завтра»
Выход: session_planned
Вход: «разложила нюше три карты: шут маг жрица»
Выход: session_done
Вход: «провести очищение в субботу»
Выход: ritual_planned
Вход: «себе на месяц»
Выход: session_planned
Вход: «сделать миниапп»
Выход: nexus_redirect
Вход: «починить погоду на сайте»
Выход: nexus_redirect
Вход: «работа на кладбище сегодня в 17»
Выход: ritual_planned
Вход: «сделала на перекрёстке откуп»
Выход: ritual_done
Вход: «занести на погост в субботу»
Выход: ritual_planned
Вход: «запиши в гримуар: тест — заговор на деньги, читать на убывающую луну»
Выход: grimoire_add
Вход: «в гримуар: рецепт масла защиты»
Выход: grimoire_add
Вход: «найди в гримуаре заговор на любовь»
Выход: grimoire_search
Вход: «запомни Уля любит таро Уэйт»
Выход: memory_save
Вход: «что я помню про Улю»
Выход: memory_search
Вход: «забудь про колоду Lenormand для Ули»
Выход: memory_deactivate
Вход: «удали из памяти Lenormand»
Выход: memory_delete"""

@router.message(Command("tz"))
async def cmd_tz(message: Message, user_id: str = "") -> None:
    """Установить часовой пояс. /tz UTC+5 или /tz Екатеринбург"""
    from core.shared_handlers import handle_tz_command
    await handle_tz_command(message, user_id)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, user_id: str = "") -> None:
    """Сбросить активный pending (partial / preview / уточнение)."""
    from arcana.handlers.work_preview import drop_pending, has_pending
    uid = message.from_user.id
    had = has_pending(uid)
    drop_pending(uid)
    await message.answer("❌ Отменено" if had else "ℹ️ Нечего отменять")


@router.message(Command("clear_pending"))
async def cmd_clear_pending(message: Message, user_id: str = "") -> None:
    """Дебаг: дропнуть все pending состояния пользователя
    (work_preview, tarot). Доступ ограничен whitelist'ом Арканы."""
    from arcana.handlers.work_preview import drop_pending as drop_work
    from arcana.pending_tarot import delete_pending as drop_tarot

    uid = message.from_user.id
    cleared = 0
    try:
        from arcana.handlers.work_preview import _pending_get
        if _pending_get(uid):
            cleared += 1
        drop_work(uid)
    except Exception:
        pass
    try:
        from arcana.pending_tarot import get_pending
        if await get_pending(uid):
            cleared += 1
        await drop_tarot(uid)
    except Exception:
        pass
    await message.answer(f"✅ Очищено pending: {cleared}")


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(
        "🌒 <b>Привет! Я Arcana — твой цифровой гримуар и CRM практики.</b>\n\n"
        "Я умею:\n"
        "👥 <b>Клиенты</b> — вести базу, историю, долги\n"
        "🃏 <b>Расклады</b> — записывать, трактовать, статистика сбывшегося\n"
        "🕯️ <b>Ритуалы</b> — структурировать, отслеживать результаты\n"
        "💰 <b>Финансы</b> — доходы/расходы практики\n"
        "🗒️ <b>Списки</b> — расходники, инвентарь, чеклисты\n\n"
        "Пиши текстом или <code>/help</code> для команд."
    )


@router.message(Command("help"))
async def cmd_help(message: Message, user_id: str = "") -> None:
    await message.answer(
        "🌒 <b>Arcana</b> — цифровой гримуар\n\n"

        "<b>Клиенты:</b>\n"
        "• «клиент Анна» — создать/найти\n"
        "• «что у Анны?» — досье\n"
        "• «сколько мне должны?» — долги\n\n"

        "<b>Расклады:</b>\n"
        "• «триплет, уэйт — шут, маг, жрица»\n"
        "• Фото расклада → трактовка\n"
        "• ✏️ Поправить → дополнить текстом\n\n"

        "<b>Ритуалы:</b>\n"
        "• «ритуал: очищение, дома, свечи»\n\n"

        "<b>Работы:</b>\n"
        "• «работа: расклад для Анны»\n\n"

        "<b>Поиск:</b>\n"
        "• «что падало на Олега»\n"
        "• «расклады про отношения»\n\n"

        "<b>Ещё:</b>\n"
        "/list — расходники\n"
        "/finance — аналитика\n"
        "/stats — точность\n"
        "/grimoire — гримуар\n"
        "/tz UTC+3 — часовой пояс\n\n"

        "↩️ Реплай на любой ответ = дополнить\n\n"

        "Задачи/финансы/заметки → ☀️ @nexus_kailark_bot",
        parse_mode="HTML",
    )


async def _answered_a_dialog(message: Message, text: str, user_id: str) -> bool:
    """The message was taken by a waiting dialog or is small talk: it is no thought and no model reads it."""
    uid = message.from_user.id

    # ── Pending: ждём имя клиента после /client_photo ───────────────
    from arcana.handlers.client_photo import handle_pending_text as _hp_text
    if await _hp_text(message, text, user_id):
        return True

    # ── Pending: правка списка списания после ритуала ────────────────
    from arcana.handlers.ritual_writeoff import handle_pending_edit as _wo_edit
    if await _wo_edit(message, text, user_id):
        return True

    # ── Pending: ответ на «Что в бартере?» ───────────────────────────
    from arcana.handlers.barter_prompt import handle_pending_text as _bp_text
    if await _bp_text(message, text, user_id):
        return True

    # ── Pending: режим сбора инфы о клиенте ─────────────────────────
    from arcana.pending_clients import get_pending_client
    pending_client = await get_pending_client(uid)
    if pending_client and pending_client.get("step") == "collecting":
        from arcana.handlers.clients import _handle_collecting
        await _handle_collecting(message, text, pending_client, user_id)
        await react(message, reaction_for("new_client"))
        return True

    # ── Pending: поиск в гримуаре ────────────────────────────────────
    from arcana.handlers.grimoire import check_pending_search
    if await check_pending_search(message, text):
        await react(message, reaction_for("grimoire_search"))
        return True

    # ── Pending: ввод суммы оплаты / бартера ──────────────────────────
    from arcana.pending_tarot import get_pending
    pending = await get_pending(uid)
    _PAYMENT_PENDING_TYPES = {
        "awaiting_payment_amount", "awaiting_debt_amount",
        "awaiting_barter_what", "awaiting_barter_money",
    }
    if pending and (pending.get("type") or "") in _PAYMENT_PENDING_TYPES:
        from arcana.handlers.payment import handle_payment_text
        handled = await handle_payment_text(message, text, pending, user_id)
        if handled:
            await react(message, "🏆")
            return True

    # ── Pending: уточнение ритуала (after needs_clarification) ────────
    if pending and pending.get("type") == "awaiting_ritual_clarification":
        from arcana.handlers.rituals import handle_add_ritual
        await handle_add_ritual(message, text, user_id)
        await react(message, reaction_for("ritual"))
        return True

    # ── Pending: имя клиента для ритуала (#154 стадия 4) ──────────────
    if pending and pending.get("type") == "awaiting_ritual_client_name":
        from arcana.handlers.intent_resolve import handle_ritual_client_name
        if await handle_ritual_client_name(message, text, user_id):
            await react(message, reaction_for("ritual"))
            return True

    # ── Pending: пошаговый отчёт по Работе-ритуалу (#301) ──────────────
    if pending and pending.get("type") == "work_report":
        from arcana.handlers.work_report import handle_pending_text
        if await handle_pending_text(message, text, user_id):
            await react(message, reaction_for("ritual"))
            return True

    # ── Pending: правка трактовки уже сохранённого триплета ───────────
    if pending and pending.get("awaiting_triplet_edit"):
        from arcana.handlers.sessions import handle_triplet_correction
        await handle_triplet_correction(message, text, pending, user_id)
        await react(message, reaction_for("session"))
        return True

    # ── Pending: ввод подзадач после кнопки «📋 Подзадачи» ────────────
    from arcana.handlers.lists import handle_list_pending
    if await handle_list_pending(message, user_id):
        return True

    # ── Pending: перенос Work-напоминания (work_wip / work_reschedule) ──
    from arcana.handlers.work_reminder_kb import (
        has_pending_reschedule as _has_work_reschedule,
        handle_work_reschedule_text as _handle_work_reschedule,
    )
    if _has_work_reschedule(uid):
        await _handle_work_reschedule(message)
        return True

    # ── Pending: превью работы (preview-flow, паритет с Nexus) ────────
    from arcana.handlers.work_preview import (
        has_pending as has_work_pending, handle_work_clarification,
    )
    if has_work_pending(uid):
        handled = await handle_work_clarification(message)
        if handled:
            return True

    # A greeting, a thanks, a laugh: a word back in her manner, no model and no «Не поняла» (as in Nexus, #658)
    from core import faces, manner
    talk = manner.small_talk(text)
    if talk:
        said = manner.line("arcana", talk)
        if said:
            await message.answer(said)
            await faces.show(message.bot, message.chat.id, "arcana", talk)
        else:
            await react(message, "🤝")
        return True
    return False


async def _place(message: Message, text: str, user_id: str, _raw: str = "") -> None:
    """The old path: the model says what the words are, the handler of that does it. LLMUnavailable goes to the caller."""
    uid = message.from_user.id
    _final_emoji = "⚡"

    # ── Классификация intent ─────────────────────────────────────────────
    # Сначала детерминированный pre-filter («ритуал/расклад/сеанс …») — без LLM;
    # LLM-роутер только если правило не сработало (или вернул пусто при сбое API).
    from arcana.handlers.intent_resolve import deterministic_intent
    intent = deterministic_intent(text)
    if intent:
        logger.info("deterministic intent=%s", intent)
    else:
        await intake.asking(True)
        intent = (await ask_claude(
            text, system=ROUTER_SYSTEM, max_tokens=10,
            role="route",
            temperature=0,
            strict=True,          # no answer is not «не поняла»: the caller keeps the thought
        )).strip().lower()
        await intake.asking(False)

    logger.info("intent=%s", intent)

    from arcana.handlers.clients import handle_add_client, handle_client_info, handle_debts
    from arcana.handlers.sessions import handle_add_session, handle_session_search, handle_tarot_interpret
    from arcana.handlers.rituals import handle_add_ritual
    from arcana.handlers.delete import handle_delete
    from arcana.handlers.works import handle_add_work, handle_work_done, handle_works_list
    from arcana.handlers.stats import handle_verify, handle_stats
    from arcana.handlers.finance import handle_arcana_finance
    from arcana.handlers.grimoire import handle_grimoire_add, handle_grimoire_menu, handle_grimoire_search, check_pending_search
    from arcana.handlers.memory import (
        handle_memory_save, handle_memory_search,
        handle_memory_deactivate, handle_memory_delete,
        maybe_auto_suggest,
    )

    from arcana.handlers.intent_resolve import (
        grimoire_button, looks_like_practice, remember_asked, send_nexus_redirect,
    )

    # Место практики (кладбище/перекрёсток/водоём/церковь/лес — закрытая
    # таксономия ritual_place) = сильный сигнал Арканы. Haiku иногда всё
    # равно кидает такое в nexus_redirect / work / unknown — перехватываем.
    from core.ritual_places import mentions_ritual_place
    if intent in ("nexus_redirect", "work", "task", "unknown", "") \
            and mentions_ritual_place(text):
        intent = "ritual_done" if tense_of(text) == DONE else "ritual_planned"
        logger.info("ritual-place signal → intent=%s", intent)

    # Legacy/неоднозначные алиасы → нормализуем в актуальные intent'ы.
    if intent in ("work", "task"):
        if looks_like_practice(text):
            # Карты/расклад → session_planned, иначе ritual/work_planned.
            if "расклад" in text.lower() or "карт" in text.lower():
                intent = "session_planned"
            else:
                intent = "ritual_planned"
        else:
            intent = "nexus_redirect"

    # Сделано или запланировано решает форма глагола, а не ответ модели (#541).
    # Нет ни глагола, ни будущей даты → спрашиваем.
    if intent in ("ritual", "ritual_done", "ritual_planned"):
        intent = {DONE: "ritual_done", PLANNED: "ritual_planned"}.get(tense_of(text), "ritual_ambiguous")

    dispatch = {
        "new_client":   lambda: handle_add_client(message, text, user_id),
        # session_done и session — расклад со всеми деталями (multi/single)
        "session":        lambda: handle_add_session(message, text, user_id, ground_ref=_raw),
        "session_done":   lambda: handle_add_session(message, text, user_id, ground_ref=_raw),
        "session_search": lambda: handle_session_search(message, text, user_id),
        # session_planned — это работа с категорией 🃏 Расклад (через preview)
        "session_planned": lambda: handle_add_work(message, text, user_id),
        # ritual_done — фактический ритуал
        "ritual":       lambda: handle_add_ritual(message, text, user_id),
        "ritual_done":  lambda: handle_add_ritual(message, text, user_id),
        # ritual_planned — это работа с категорией ✨ Ритуал (через preview)
        "ritual_planned": lambda: handle_add_work(message, text, user_id),
        "client_info":  lambda: handle_client_info(message, text, user_id),
        "debt":         lambda: handle_debts(message, user_id),
        "tarot_interp": lambda: handle_tarot_interpret(message, text),
        "delete":       lambda: handle_delete(message, text, user_id),
        "work_done":    lambda: handle_work_done(message, text, user_id),
        "work_list":    lambda: handle_works_list(message, user_id),
        "finance":         lambda: handle_arcana_finance(message, user_id, text),
        "grimoire_add":    lambda: handle_grimoire_add(message, text, user_id),
        "grimoire":        lambda: handle_grimoire_menu(message, user_id),
        "grimoire_search": lambda: handle_grimoire_search(message, text, user_id),
        "memory_save":       lambda: handle_memory_save(message, {"text": text}, user_id),
        "memory_search":     lambda: handle_memory_search(message, {"text": text}, user_id),
        "memory_deactivate": lambda: handle_memory_deactivate(message, {"hint": text}, user_id),
        "memory_delete":     lambda: handle_memory_delete(message, {"hint": text}, user_id),
        "verify":          lambda: handle_verify(message, text, user_id),
        "stats":        lambda: handle_stats(message, user_id),
        "nexus_redirect": lambda: send_nexus_redirect(message, text, user_id),
    }

    # Ambiguous: «ритуал на нюше» без глагола времени и без структуры —
    # переспрашиваем planned vs done.
    if intent == "ritual_ambiguous":
        from arcana.handlers.intent_resolve import ask_ritual_disambiguation
        await ask_ritual_disambiguation(message, text, user_id)
        _final_emoji = reaction_for("ritual")
        await react(message, _final_emoji)
        return

    # Guard CLAUDE.md: «работа» без эзотерических маркеров — это бытовуха,
    # её место в Nexus. Если интент попал в work/ritual_planned/session_planned
    # но в тексте НЕТ практических ключей — переспросим.
    from arcana.handlers.intent_resolve import (
        ask_practice_or_nexus, looks_like_practice,
    )
    if intent in ("work", "ritual_planned", "session_planned"):
        if not looks_like_practice(text):
            await ask_practice_or_nexus(message, text, user_id)
            await react(message, "🤔")
            return

    handler = dispatch.get(intent)
    if handler:
        await handler()
        _final_emoji = reaction_for(intent)
        # Auto-suggest памяти после 3+ повторений по теме intent'а.
        try:
            await maybe_auto_suggest(message, intent, text, user_id)
        except Exception as e:
            logger.warning("maybe_auto_suggest hook: %s", e)
    elif intent == "nexus":
        # Legacy alias на nexus_redirect — отдаём полное сообщение редиректа.
        await send_nexus_redirect(message, text, user_id)
        _final_emoji = reaction_for("nexus")
    elif intent in ("unknown", "") or not intent:
        # Первый раз не поняла — показать кнопки
        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        _pkv.save(uid, _PK_UNKNOWN, {"text": text, "user_id": user_id or ""},
                  ttl=_UNKNOWN_TTL)
        short = text[:60]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🔮 Сеанс", callback_data=f"aunk_session_{uid}"),
                InlineKeyboardButton(text="✨ Ритуал", callback_data=f"aunk_ritual_{uid}"),
            ],
            [
                InlineKeyboardButton(text="👤 Клиент", callback_data=f"aunk_client_{uid}"),
                InlineKeyboardButton(text="🃏 Расклад", callback_data=f"aunk_tarot_{uid}"),
            ],
            [grimoire_button(remember_asked(uid, text, user_id))],
        ])
        await message.answer(
            f"🤔 Не поняла «<b>{short}</b>»\nЧто сделать?",
            reply_markup=kb,
        )
        _final_emoji = reaction_for("unknown")
    else:
        await log_error("", "parse_error", bot_label="🌒 Arcana", error_code="–")
        await message.answer("❌ Не так ответил Claude · пусть Кай правит промпт · залогировано")
        _final_emoji = reaction_for("parse_error")

    await react(message, _final_emoji)


async def _failed(message: Message, e: Exception) -> None:
    trace = tb.format_exc()
    logger.error("route_message error: %s", trace)
    err_str = str(e)
    if "529" in err_str:
        code, suffix = "529", "серверная ошибка Anthropic · попробуй позже"
    elif any(x in err_str for x in ("500", "502", "503")):
        code, suffix = "5xx", "серверная ошибка · попробуй позже"
    elif "timeout" in err_str.lower():
        code, suffix = "timeout", "запрос завис · попробуй ещё раз"
    elif any(x in err_str for x in ("401", "403", "404")):
        code, suffix = "4xx", "ошибка конфигурации · пусть Кай правит код"
    else:
        code, suffix = "–", "что-то сломалось · пусть Кай правит код"
    await log_error(
        "", "processing_error",
        traceback=trace, bot_label="🌒 Arcana", error_code=code
    )
    await message.answer(f"❌ {suffix} · залогировано")
    await react(message, reaction_for("error"))


async def _model_silent(message: Message, words: str, user_id: str, kept) -> None:
    """Nothing is guessed: an explicit «в гримуар: …» is written by code, everything else waits as a kept thought."""
    from arcana.handlers.grimoire import said_to_grimoire, write_without_model
    from core.layout import maybe_convert
    grimoire_words = said_to_grimoire(maybe_convert(words.strip()))
    if grimoire_words:
        await write_without_model(message, grimoire_words, user_id)
        await intake.settle(kept, "placed")
    elif await intake.settle(kept, "unsorted"):
        await intake.offer(message, user_id)
    else:
        await message.answer(llm_health.UNAVAILABLE_REPLY)
    llm_health.mark_notified()


@router.message()
async def route_message(
    message: Message, user_id: str = "", _text: str = "", _raw: str = "",
) -> None:
    # _raw — сырой Whisper-транскрипт ДО normalize_text (только голос). Реферренс
    # граундинга карт: сверяем карты парсера с тем, что реально сказано, а не со
    # спелл-выводом, который мог переписать мисхёрд. Пусто (текст) → граунд по text.
    try:
        # Начальная реакция «вижу сообщение»
        await react(message, "👀")

        # ── «это надо в гримуар»: место для слов, а не сами слова ──────
        from arcana.handlers.intent_resolve import handle_to_grimoire
        if await handle_to_grimoire(message, _text or message.text or "", user_id):
            await react(message, reaction_for("grimoire_add"))
            return

        # ── Reply на сообщение бота = дополнение записи ──────────────────
        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
            and (message.text or message.caption)
        ):
            # Сначала барtер-парсинг (отдала / вместо / закинула 1500₽).
            from arcana.handlers.barter_prompt import handle_reply_text as _bp_reply
            try:
                if await _bp_reply(
                    message, message.text or message.caption or "",
                    user_id,
                ):
                    return
            except Exception as e:
                logger.warning("barter reply failed: %s", e)

            from arcana.handlers.reply_update import handle_reply_update
            handled = await handle_reply_update(message, user_id=user_id)
            if handled:
                return

        if message.photo and not _text:
            # Сначала проверяем флоу /client_photo (или reply на сообщение клиента).
            from arcana.handlers.client_photo import handle_pending_photo
            if await handle_pending_photo(message, user_id):
                return
            # Если caption на фото — «новый клиент …» → создаём клиента и
            # автоматически прикрепим фото внутри handle_add_client.
            cap = (message.caption or "").strip()
            if cap and re.search(
                r"^(нов(ый|ая)|созда(й|ть)|добав(ь|те|ить))\b.*клиент",
                cap, re.IGNORECASE,
            ):
                pass  # fall through к текстовому роуту, photo поедет дальше как контекст
            else:
                from arcana.handlers.sessions import handle_tarot_photo
                await handle_tarot_photo(message, user_id)
                await react(message, reaction_for("session"))
                return

        from core.layout import maybe_convert
        text = _text or maybe_convert((message.text or message.caption or "").strip())
        if not text:
            await message.answer("Отправь текст или фото расклада.")
            await react(message, "🤔")
            return

        # ── Мысль: сохранить как пришла, до любой модели (ADR-0083) ──────
        words = _raw or _text or message.text or message.caption or ""
        kept = await intake.keep(message, user_id, words,
                                 "voice" if _raw else "photo" if message.photo else "text")
        if kept and kept.done:
            return

        # Spell-correction через Haiku с whitelist (карты, термины, клиенты).
        # Только для свежевведённого текста, не для уже обработанного _text.
        if not _text:
            try:
                from core.preprocess import normalize_text
                text = await normalize_text(text, user_id=user_id)
            except Exception as e:
                logger.warning("normalize_text failed (use raw): %s", e)

        # reply-контекст
        if message.reply_to_message and message.reply_to_message.text:
            prev = maybe_convert(message.reply_to_message.text.strip())
            text = f"[контекст: {prev[:100]}]\n{text}"

        if await _answered_a_dialog(message, text, user_id):
            await intake.forget(kept)
            return

        try:
            with intake.watching(kept):
                await _place(message, text, user_id, _raw)
        except LLMUnavailable:
            await _model_silent(message, words, user_id, kept)
            return
        await intake.settle(kept, "placed")

    except Exception as e:
        await _failed(message, e)


async def _a_question_waits(uid: int) -> bool:
    """A dialog with one slot is open: the next kept thought would take its place."""
    from arcana.handlers.barter_prompt import _load as barter_waits
    from arcana.handlers.grimoire import _PK_SPLIT, _SPLIT_TTL
    from arcana.handlers.ritual_writeoff import _load as writeoff_waits
    from arcana.handlers.work_preview import has_pending as has_work
    from arcana.pending_clients import get_pending_client
    from arcana.pending_tarot import get_pending
    return bool(has_work(uid) or writeoff_waits(uid) or barter_waits(uid) or await get_pending(uid)
                or await get_pending_client(uid) or _pkv.get(uid, _PK_UNKNOWN, ttl=_UNKNOWN_TTL)
                or _pkv.get(uid, _PK_SPLIT, ttl=_SPLIT_TTL))


def _as_said(query: CallbackQuery, thought) -> Message:
    """The kept message again: her words, its own id and date, the one who pressed."""
    message = message_as_actor(query, text=thought.text)
    changes = {"message_id": thought.message_id, "date": thought.said_at, "reply_to_message": None,
               "photo": [PhotoSize(file_id=thought.file_id, file_unique_id=thought.file_id, width=0, height=0)]
               if thought.file_id else None, "caption": thought.text if thought.file_id else None}
    if isinstance(message, Message):
        return message.model_copy(update=changes)
    for name, value in changes.items():
        setattr(message, name, value)
    return message


_sorting: set = set()          # chats being sorted now: a second press does nothing


@router.callback_query(lambda c: c.data == intake.SORT)
async def on_sort_thoughts(query: CallbackQuery, user_id: str = "") -> None:
    """«Разобрать N мыслей»: each kept message goes the old path, dated when it was said."""
    chat_id = query.message.chat.id
    if chat_id in _sorting:
        await query.answer("Уже разбираю.")
        return
    _sorting.add(chat_id)                      # before any await
    try:
        await _sort(query, user_id, chat_id)
    finally:
        _sorting.discard(chat_id)


async def _sort(query: CallbackQuery, user_id: str, chat_id: int) -> None:
    waiting = await thoughts_repo.waiting(user_id, chat_id) if user_id else []
    if waiting and await _a_question_waits(query.from_user.id):
        await query.answer("Сначала ответь на открытый вопрос.", show_alert=True)
        return                                  # the button stays
    await query.answer("Разбираю" if waiting else "Разбирать нечего.")
    said = None                                 # what is said above the button when something stays
    for thought in waiting:
        if not await thoughts_repo.claim(user_id, thought.id):
            said = said or "Не всё разобрала, остальное ждёт."     # held by a run a restart cut off
            continue
        message = _as_said(query, thought)
        try:
            with said_at.said(thought.said_at), intake.watching():
                text = thought.text
                if thought.source != "photo":
                    from core.layout import maybe_convert
                    from core.preprocess import normalize_text
                    text = await normalize_text(maybe_convert(text.strip()), user_id=user_id)
                if thought.context:
                    text = f"[контекст: {thought.context}]\n{text}"
                await _place(message, text, user_id, thought.text if thought.source == "voice" else "")
        except LLMUnavailable:
            await thoughts_repo.release(user_id, thought.id)
            llm_health.mark_notified()
            said = intake.SAID
            break
        except Exception as e:  # noqa: BLE001 — one that fails does not stand in the way of the rest
            await thoughts_repo.release(user_id, thought.id)
            await _failed(message, e)
            said = "Не всё разобрала, остальное ждёт."
            continue
        await thoughts_repo.move(user_id, thought.id, "unsorted", "placed")
        if await _a_question_waits(query.from_user.id):
            said = "Остальное разберу после ответа."
            break
    try:                                        # only now: a restart in the middle leaves the button to press
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    if said:
        await intake.offer(query.message, user_id, said)


@router.callback_query(lambda c: c.data and c.data.startswith("aunk_"))
async def on_arcana_unknown(query: CallbackQuery, user_id: str = "") -> None:
    """Handle arcana unknown text → user chose action type."""
    uid = query.from_user.id
    pending = _pkv.pop(uid, _PK_UNKNOWN, ttl=_UNKNOWN_TTL)
    if not pending:
        await query.answer("⏰ Время истекло, отправь текст ещё раз")
        return

    original_text = pending["text"]
    notion_id = pending.get("user_id") or user_id

    # Parse action: aunk_session_123, aunk_ritual_123, etc.
    action = query.data.split("_")[1]  # session, ritual, client, tarot
    message = message_as_actor(query)

    from arcana.handlers.clients import handle_add_client
    from arcana.handlers.sessions import handle_add_session, handle_tarot_interpret
    from arcana.handlers.rituals import handle_add_ritual

    if action == "session":
        await handle_add_session(message, original_text, notion_id)
        await query.answer("🔮 Записываю сеанс")
    elif action == "ritual":
        await handle_add_ritual(message, original_text, notion_id)
        await query.answer("✨ Записываю ритуал")
    elif action == "client":
        await handle_add_client(message, original_text, notion_id)
        await query.answer("👤 Добавляю клиента")
    elif action == "tarot":
        await handle_tarot_interpret(message, original_text)
        await query.answer("🃏 Трактую расклад")
