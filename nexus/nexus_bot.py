"""nexus_bot.py — Telegram-бот NEXUS. Claude — единственный роутер."""
from __future__ import annotations

import logging
import traceback as tb
from datetime import datetime, timezone, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from core import memory_secrets
from core.config import config
from core import failures
from core.middleware import LlmNoticeMiddleware, WhitelistMiddleware
from core.error_log import log_error
from core.bot_notify import log_version
from core.heartbeat import start_heartbeat
from core.classifier import classify, process_item

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("app.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
from core.log_setup import quiet_http_loggers  # noqa: E402

quiet_http_loggers()  # токен бота в URL httpx (#268)
logger = logging.getLogger("nexus")

from core.logging_notion import install as _install_notion_logging
_install_notion_logging(bot_label="☀️ Nexus")

bot = Bot(
    token=config.nexus.tg_token,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()
failures.install(dp, "nexus")      # a failed handler is never silent (#566)
dp.message.middleware(WhitelistMiddleware())
dp.callback_query.middleware(WhitelistMiddleware())
dp.message.middleware(LlmNoticeMiddleware())

from nexus.handlers.tasks import router as tasks_router
from nexus.handlers.finance import router as finance_router
from nexus.handlers.memory import router as memory_router
from nexus.handlers.notes import router as notes_router
from nexus.handlers.lists import router as lists_router
from nexus.handlers.atelier_photo import router as atelier_photo_router
from nexus.handlers import inbox
from core.subtasks_handler import make_subtasks_router
dp.include_router(make_subtasks_router())  # task_subtask_* (общий с Arcana)
from core.follow_up import make_follow_up_router
from nexus.handlers.tasks import _flow as _task_flow, _get_user_tz as _task_tz
dp.include_router(make_follow_up_router(_task_flow, _task_tz))  # кнопки под напоминаниями (#492)
dp.include_router(tasks_router)
dp.include_router(finance_router)
dp.include_router(memory_router)
dp.include_router(notes_router)
dp.include_router(lists_router)
from nexus.handlers.agent_ui import router as agent_router
dp.include_router(agent_router)  # кнопки агента (#552)
dp.include_router(atelier_photo_router)  # фото вещи → ателье (#349)

MOSCOW_TZ = timezone(timedelta(hours=3))  # серверный fallback, не граница дня юзера

from core.location import get_user_tz as _get_user_tz


def _user_tz(tz_offset: int) -> timezone:
    return timezone(timedelta(hours=tz_offset))
_last_finance_ts: dict = {}  # user_id → timestamp последней записанной финансовой записи

import re as _re_nexus
_TYPE_CORRECTION_RE = _re_nexus.compile(
    r"^\s*(нет[,\s]+)?(это|был[аи]?|на самом деле)?\s*(это\s+)?(доход|расход)\s*$",
    _re_nexus.IGNORECASE,
)
# clarify-pending — на SQLite (core.pending_kv), а не в память: это состояние
# «висит inline-кнопка, жду выбор», частый auto-reload на деплое иначе роняет
# диалог (#206/#208).
from core import pending_kv as _pkv
_PK_ARCANA = "nexus_arcana_clarify"    # {"text": str}
_PK_UNKNOWN = "nexus_unknown_clarify"  # {"text": str, "user_id": str}
_PK_FIN_TYPE = "nexus_fin_type"        # {"data": {...}, "text": str, "user_id": str}


@dp.message(Command("start"))
async def cmd_start(msg: Message, user_id: str = "") -> None:
    if not user_id:
        await msg.answer("⛔ У тебя нет доступа. Обратись к владельцу.")
        return
    await msg.answer(
        "☀️ <b>Привет! Я NEXUS — твой персональный ИИ-ассистент.</b>\n\n"
        "Понимаю естественный язык — команды учить не нужно, просто пиши.\n\n"
        "📋 <b>Задачи</b> — создавать, напоминать, повторять, стрики\n"
        "💸 <b>Финансы</b> — расходы, доходы, лимиты\n"
        "💰 <b>Бюджет</b> — планирование, долги, цели\n"
        "🗒️ <b>Списки</b> — покупки, чеклисты, инвентарь\n"
        "✍️ <b>Заметки</b> — сохранять и искать по тегам\n"
        "🧠 <b>Память</b> — запоминать предпочтения и привычки\n"
        "🦋 <b>СДВГ</b> — персональный профиль, нудж, поддержка\n"
        "📸 <b>Фото</b> — скрины из банка → автопарсинг, фото вещи с подписью «в ателье» → в гардероб\n"
        "🎤 <b>Голосовые</b> — надиктуй, я пойму\n\n"
        "Подробнее — /help\n\n"
        '👩‍💻 Создатель: <a href="https://github.com/dontkaiad">Кай Ларк</a>\n'
        '❓ Ошибки/вопросы? <a href="https://t.me/hey_lark">@hey_lark</a>',
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@dp.message(Command("help"))
async def cmd_help(msg: Message, user_id: str = "") -> None:
    await msg.answer(
        "☀️ <b>Nexus</b> — помощник на каждый день\n"
        "Пойму текст, голосовое 🎤 или скрин из банка 📸.\n\n"

        "<b>Задачи:</b>\n"
        "• «купить корм коту»\n"
        "• «напомни завтра в 10 созвон»\n"
        "• «напоминай пить воду каждый день в 9:00»\n"
        "• /tasks — все задачи, /today — день в одном экране\n\n"

        "<b>Финансы:</b>\n"
        "• «450р такси», «доход 50000»\n"
        "• 📸 скрин из банка → автопарсинг\n"
        "• /finance — сводка за месяц\n\n"

        "<b>Бюджет:</b>\n"
        "• «лимит привычки 15к», «закрыла долг ***»\n"
        "• /budget — бюджет + кнопка «Изменить»\n\n"

        "<b>Списки:</b>\n"
        "• «купить молоко, яйца» → покупки\n"
        "• «дома есть парацетамол 2 пачки» → инвентарь\n"
        "• «разбей задачу X на подзадачи» → чеклист\n"
        "• /list — покупки + чеклисты + инвентарь\n\n"

        "<b>Заметки и память:</b>\n"
        "• «запиши: идея для проекта»\n"
        "• «запомни: энергетики = привычки»\n"
        "• /notes · /memory · /adhd\n\n"

        "<b>Ещё:</b>\n"
        "/today — мой день\n"
        "/stats — статистика + стрики 🔥\n"
        "/tz UTC+3 — часовой пояс\n\n"

        "↩️ Реплай на любой ответ = дополнить\n\n"

        "Таро/ритуалы/клиенты → <a href=\"https://t.me/arcana_kailark_bot\">🌒 Arcana</a>\n\n"

        '👩‍💻 <a href="https://github.com/dontkaiad">Кай Ларк</a> · '
        '<a href="https://t.me/hey_lark">@hey_lark</a>',
        parse_mode="HTML",
        disable_web_page_preview=True,
    )



@dp.message(Command("tasks"))
async def cmd_tasks(msg: Message, user_id: str = "") -> None:
    """Задачи: СЕГОДНЯ + стрик + все остальные + СДВГ-совет."""
    import random
    from nexus.repos.tasks_repo import _repo

    uid = msg.from_user.id if msg.from_user else 0

    # fail-closed: пустой user в active("") вернул бы чужие задачи
    if not user_id:
        await msg.answer("⚠️ Не могу определить пользователя — задачи не показаны.")
        return

    # Все активные задачи из PG (active() исключает Done/Archived,
    # сортит priority asc — urgent first, как делал Notion-запрос).
    all_tasks = await _repo.active(user_id=user_id)
    if not all_tasks:
        await msg.answer("📭 Задач нет.")
        return

    # issue #143: считаем «сегодня» и показываем время в поясе пользователя,
    # а не на серверном времени.
    from nexus.handlers.tasks import _get_user_tz, _to_local_wall, _format_task_dates
    tz_offset = await _get_user_tz(uid)
    today_str = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d")
    _pri_icons = {"Срочно": "🔴", "Важно": "🟡", "Можно потом": "⚪"}
    _rep_labels = {"Ежедневно": "ежедневно", "Еженедельно": "еженедельно", "Ежемесячно": "ежемесячно"}

    overdue_items = []
    today_items = []
    daily_items = []
    other_items = []

    for t in all_tasks:
        title = t.title or "—"
        priority_raw = t.priority or "Важно"
        priority = priority_raw
        for _pk in _pri_icons:
            if _pk in priority_raw:
                priority = _pk
                break
        category = t.category or ""
        # issue #143: PG-строки несут UTC-offset → в локальное настенное время.
        deadline_raw = _to_local_wall(t.deadline, tz_offset) if t.deadline else ""
        reminder_raw = _to_local_wall(t.reminder, tz_offset) if t.reminder else ""
        repeat = t.repeat or ""
        is_repeat = repeat and repeat != "Нет"
        cat_icon = category[0] if category else "📌"

        deadline_date = deadline_raw[:10] if deadline_raw else ""
        reminder_date = reminder_raw[:10] if reminder_raw else ""

        # issue #169: дедлайн и напоминание — две независимые даты; разводим
        # визуально общим хелпером (⏰ дедлайн / 🔔 напоминание), а не гибридом.
        repeat_label = _rep_labels.get(repeat, repeat.lower())
        dl = _format_task_dates(deadline_raw, reminder_raw, is_repeat, repeat_label,
                                tz_offset=tz_offset, origin_tz=getattr(t, "tz_offset", None))

        pri_icon = _pri_icons.get(priority, "⚪")
        item = {"pri_icon": pri_icon, "cat_icon": cat_icon, "title": title, "dl": dl,
                "priority": priority, "is_repeat": is_repeat,
                "note": (getattr(t, "note", "") or "").strip()}

        # Разделяем: просроченные / сегодня / ежедневные / остальные
        if is_repeat and repeat == "Ежедневно":
            daily_items.append(item)
        elif deadline_date and deadline_date < today_str and not is_repeat:
            overdue_items.append(item)
        elif (deadline_date == today_str or reminder_date == today_str) and not is_repeat:
            today_items.append(item)
        else:
            other_items.append(item)

    _all_top = overdue_items + today_items + daily_items
    lines: list[str] = ["📋 <b>Задачи · ☀️ Nexus</b>\n"]

    # ПРОСРОЧЕНО
    if overdue_items:
        lines.append("<b>🔥 ПРОСРОЧЕНО</b>")
        for it in overdue_items:
            line = f"  <i>{it['pri_icon']} {it['title']} · {it['cat_icon']}"
            if it["dl"]:
                line += f" · {it['dl']} ⚠️"
            if it.get("note"):
                line += f" · 📝 {it['note']}"
            line += "</i>"
            lines.append(line)
        lines.append("")

    # СЕГОДНЯ
    lines.append("<b>📅 СЕГОДНЯ</b>")
    if today_items or daily_items:
        for it in today_items:
            line = f"  <i>{it['pri_icon']} {it['title']} · {it['cat_icon']}"
            if it["dl"]:
                line += f" · {it['dl']}"
            if it.get("note"):
                line += f" · 📝 {it['note']}"
            line += "</i>"
            lines.append(line)
        for it in daily_items:
            line = f"  <i>{it['pri_icon']} {it['title']} · {it['cat_icon']}"
            if it["dl"]:
                line += f" · {it['dl']}"
            if it.get("note"):
                line += f" · 📝 {it['note']}"
            line += "</i>"
            lines.append(line)
    else:
        _FREE_TIPS = [
            "🌟 На сегодня чисто — иди отдыхай!",
            "✨ Свободный день — можно просто быть.",
            "🎉 Ноль задач на сегодня — ты заслужила.",
            "🌈 Сегодня без дедлайнов — редкая радость.",
            "🦋 Ничего срочного — мозг скажет спасибо за паузу.",
        ]
        lines.append(f"  {random.choice(_FREE_TIPS)}")
    lines.append("")

    # Стрик
    streak_line = "🔥 Стрик: 0 — начни сегодня!"
    try:
        from core.day_streak import get_streak
        streak_data = get_streak(uid)
        s = streak_data.get("streak", 0) if streak_data else 0
        if s > 0:
            fire = "🔥" * min(s, 5)
            streak_line = f"{fire} {s} дней подряд"
    except Exception as e:
        logger.warning("tasks streak error: %s", e)
    lines.append(f"{streak_line}\n")

    # ВСЕ ОСТАЛЬНЫЕ
    if other_items:
        if _all_top:
            lines.append(f"<b>📋 ВСЕ ЗАДАЧИ</b> (ещё {len(other_items)})")
        else:
            lines.append(f"<b>📋 ВСЕ ЗАДАЧИ ({len(other_items)})</b>")
        for it in other_items[:10]:
            line = f"  <i>{it['pri_icon']} {it['title']} · {it['cat_icon']}"
            if it["dl"]:
                line += f" · {it['dl']}"
            if it.get("note"):
                line += f" · 📝 {it['note']}"
            line += "</i>"
            lines.append(line)
        if len(other_items) > 10:
            lines.append(f"  <i>...и ещё {len(other_items) - 10}</i>")

    # СДВГ-совет
    _TIPS = [
        "💡 Начни с одной задачи — не пытайся охватить всё сразу.",
        "🦋 Если задач много — выбери 3 главных, остальные подождут.",
        "⚡ Правило 2 минут: если можно сделать за 2 минуты — делай сейчас.",
        "🎯 Застрял? Разбей задачу на шаги поменьше.",
        "🌀 Переключение между задачами тратит энергию — заверши одну, потом следующую.",
        "✨ Не жди мотивации — начни делать, мотивация подтянется.",
        "🔥 Идеально не бывает. Сделано лучше чем идеально.",
    ]
    lines.append(f"\n{random.choice(_TIPS)}")

    text = "\n".join(lines)
    if len(text) <= 4000:
        await msg.answer(text)
    else:
        parts = text.split("\n")
        chunk = ""
        for line in parts:
            if len(chunk) + len(line) + 1 > 4000:
                await msg.answer(chunk)
                chunk = ""
            chunk += line + "\n"
        if chunk.strip():
            await msg.answer(chunk)


@dp.message(Command("today"))
async def cmd_today(msg: Message, user_id: str = "") -> None:
    """Экспресс: сегодня + стрик + бюджет + совет — всё в одном."""
    from nexus.handlers.tasks import handle_tasks_today
    await handle_tasks_today(msg, user_id=user_id)


@dp.message(Command("notes"))
async def cmd_notes(msg: Message, user_id: str = "") -> None:
    """Показать все заметки с пагинацией."""
    from nexus.handlers.notes import handle_note_search
    await handle_note_search(msg, {"query": ""}, user_id=user_id)


@dp.message(Command("memory"))
async def cmd_memory(msg: Message, user_id: str = "") -> None:
    """/memory [категория] — все активные записи памяти, сгруппированные по категориям."""
    from core.layout import maybe_convert
    text = maybe_convert(msg.text or "")
    parts = text.strip().split(maxsplit=1)
    category_filter = parts[1] if len(parts) > 1 else ""
    # Скрываем СДВГ и Лимит если не запрошены явно
    cat_low = category_filter.lower().strip()
    is_adhd_request = cat_low in ("сдвг", "adhd", "🧠 сдвг", "🦋 сдвг")
    is_budget_request = cat_low in ("лимит", "бюджет", "💰 лимит", "финансы")
    from nexus.handlers.memory import handle_memory_list
    await handle_memory_list(msg, category_filter=category_filter,
                             user_id=user_id,
                             exclude_adhd=not is_adhd_request,
                             exclude_budget=not is_budget_request)


@dp.message(Command("adhd"))
async def cmd_adhd(msg: Message, user_id: str = "") -> None:
    from nexus.handlers.memory import handle_adhd_command
    await handle_adhd_command(msg, user_id=user_id)


@dp.message(Command("budget"))
async def cmd_budget(msg: Message, user_id: str = "") -> None:
    """v2: всегда Sonnet-анализ с текущими данными."""
    from nexus.handlers.finance import start_budget_analysis
    await start_budget_analysis(msg, user_id)



@dp.message(Command("finance"))
async def cmd_finance(msg: Message, user_id: str = "") -> None:
    """Финансы: свободных/день + лимиты на грани + по категориям."""
    import random
    from nexus.handlers.finance import _calc_free_remaining, _get_limits, _cat_link
    from core.repos.pg_finance_repo import PgNexusBudgetRepo

    # fail-closed: пустой user в query_month вернул бы [] (#139), но явный
    # guard честнее — без юзера финансы не показываем.
    if not user_id:
        await msg.answer("⚠️ Не могу определить пользователя — финансы не показаны.")
        return

    tz_offset = await _get_user_tz(msg.from_user.id)

    _FINANCE_ADHD_TIPS = [
        "💡 Записал — значит контролируешь. Мозг с СДВГ не считает в фоне.",
        "🧠 Не ругай себя за траты — анализируй и корректируй.",
        "⚡ Лайфхак: записывай расход сразу, потом забудешь.",
        "🎯 Маленькие траты незаметны по одной, но складываются в тысячи.",
        "🌀 Импульсивная покупка? Подожди 24 часа — часто отпускает.",
        "✨ Каждая записанная трата — шаг к финансовой осознанности.",
    ]

    _RU_MONTHS_CMD = {1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель",
                      5: "Май", 6: "Июнь", 7: "Июль", 8: "Август",
                      9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь"}

    now = datetime.now(_user_tz(tz_offset))
    today = now.strftime("%Y-%m-%d")
    month = today[:7]
    month_label = f"{_RU_MONTHS_CMD.get(now.month, '')} {now.year}"

    # PG: только nexus_budget этого юзера (НЕ FinanceRepo.month — там union
    # с arcana_pnl = протечка P&L Арканы в личные финансы).
    records = await PgNexusBudgetRepo().query_month(month, user_id=user_id)

    # Считаем расходы по категориям + сегодня
    total_expense = 0.0
    by_cat: dict[str, float] = {}
    today_lines: list[str] = []
    today_total = 0.0
    for e in records:
        amount = e.amount or 0
        if "Расход" not in (e.type_ or ""):
            continue
        cat = e.category or ""
        total_expense += amount
        by_cat[cat] = by_cat.get(cat, 0) + amount
        if (e.date or "")[:10] == today:
            desc = e.description or "—"
            today_lines.append(f"  💸 {desc} · {cat} · {amount:,.0f}₽")
            today_total += amount

    # Свободных/день
    free_result = await _calc_free_remaining(user_id, tz_offset)
    if free_result:
        free_left, days_rem = free_result
        daily_budget = free_left / max(days_rem, 1)
    else:
        free_left, days_rem, daily_budget = 0, 0, 0

    # Лимиты (PG)
    limits: dict[str, float] = await _get_limits(user_id)

    lines: list[str] = [f"💰 <b>{month_label}</b>\n"]

    # Главная строка
    if free_result:
        lines.append(f"💳 Свободных: <b>{free_left:,.0f}₽</b> · {daily_budget:,.0f}₽/день")
    # Потрачено из планового бюджета (income)
    from nexus.handlers.finance import _load_budget_data
    budget = await _load_budget_data(user_id)
    plan_income = sum(d["amount"] for d in budget.get("доходы", []))
    if plan_income > 0:
        lines.append(f"📊 Потрачено: {total_expense:,.0f}₽ из {plan_income:,.0f}₽")
    else:
        lines.append(f"📊 Потрачено: {total_expense:,.0f}₽")

    # Сегодня
    if today_lines:
        lines.append(f"\n<b>💸 Сегодня ({today_total:,.0f}₽):</b>")
        lines.extend(today_lines)

    # На грани (>50% лимита)
    warns: list[str] = []
    for lim_key, lim_val in limits.items():
        if lim_val <= 0:
            continue
        spent = 0.0
        for cat_k, cat_s in by_cat.items():
            cl = _cat_link(cat_k)
            if lim_key in cl or cl in lim_key:
                spent += cat_s
        pct = int(spent / lim_val * 100)
        if pct >= 50:
            remaining = lim_val - spent
            color = "🔴" if pct >= 90 else "🟡"
            warns.append(f"  {lim_key.capitalize()}: {pct}% {color} (~{remaining:,.0f}₽ осталось)")
    if warns:
        lines.append(f"\n<b>🚨 На грани:</b>")
        lines.extend(warns)

    # По категориям (отсортированные по сумме)
    if by_cat:
        lines.append(f"\n<b>📋 По категориям:</b>")
        for cat, amt in sorted(by_cat.items(), key=lambda x: x[1], reverse=True):
            cl = _cat_link(cat)
            lim = None
            for lk, lv in limits.items():
                if lk in cl or cl in lk:
                    lim = lv
                    break
            if lim:
                lines.append(f"  {cat}: {amt:,.0f} / {lim:,.0f}₽")
            else:
                lines.append(f"  {cat}: {amt:,.0f}₽")

    # СДВГ-совет
    lines.append(f"\n{random.choice(_FINANCE_ADHD_TIPS)}")

    await msg.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("finance_stats"))
async def cmd_finance_stats(msg: Message, user_id: str = "") -> None:
    """Алиас → /finance."""
    await cmd_finance(msg, user_id=user_id)


@dp.message(Command("stats"))
async def cmd_stats(msg: Message, user_id: str = "") -> None:
    """Статистика задач и стрики."""
    from nexus.handlers.tasks import handle_task_stats
    await handle_task_stats(msg, user_id=user_id)



@dp.message(Command("tz"))
async def set_tz(msg: Message, user_id: str = "") -> None:
    """Установить часовой пояс. /tz UTC+5 или /tz Екатеринбург"""
    from nexus.handlers.tasks import _update_user_tz
    await _update_user_tz(msg, msg.text.replace("/tz", "").strip(), user_id=user_id)


@dp.message(Command("care_period"))
async def cmd_care_period(msg: Message, user_id: str = "") -> None:
    """Период ухода (ситтер активен): /care_period 2026-12-01 2027-01-31, /care_period (показать), /care_period off."""
    import asyncio as _aio
    from datetime import date as _date
    from core import care
    from core.location import get_user_tz
    parts = (msg.text or "").split()[1:]
    if not user_id:
        await msg.answer("⚠️ Не нашла твой профиль.")
        return
    if parts and parts[0].lower() in ("off", "стоп", "нет"):
        cleared = await _aio.to_thread(care.clear_period, user_id)
        await msg.answer("Период ухода снят. Если у ситтеров есть даты доступа, период снова подтянется из них при следующей синхронизации."
                         if cleared else "Периода и не было.")
        return
    if len(parts) == 2:
        try:
            a, b = _date.fromisoformat(parts[0]), _date.fromisoformat(parts[1])
            await _aio.to_thread(care.set_period, user_id, a, b)
        except ValueError as e:
            await msg.answer("⚠️ Формат: /care_period ГГГГ-ММ-ДД ГГГГ-ММ-ДД (конец не раньше начала, не больше года). %s" % e)
            return
        await msg.answer("✅ Период ухода: %s — %s (ручной: даты доступа ситтеров его не меняют, пока не сделаешь /care_period off). "
                         "В это время напоминания задач ситтера тебе молчат." % (a, b))
        return
    p = await _aio.to_thread(care.get_period, user_id)
    tz = await get_user_tz(msg.from_user.id)
    active = await _aio.to_thread(care.is_active, user_id, tz)
    await msg.answer(("Период ухода: %s — %s (%s; %s)." % (p["starts_on"], p["ends_on"], "идёт сейчас" if active else "не идёт",
                                                           "ручной" if p.get("source", "manual") == "manual" else "из дат доступа ситтеров")) if p
                     else "Период ухода не задан. /care_period 2026-12-01 2027-01-31")


@dp.message(Command("setmenu"))
async def cmd_setmenu(msg: Message) -> None:
    """Принудительно обновить кнопку миниаппа (восстановить иконку ☀️ Nexus)."""
    from aiogram.types import MenuButtonWebApp, WebAppInfo
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="☀️ Nexus",
                web_app=WebAppInfo(url=f"{config.miniapp_base_url}/nexus"),
            )
        )
        await msg.answer(f"✅ Кнопка обновлена → {config.miniapp_base_url}/nexus")
    except Exception as e:
        logger.error("setmenu command failed: %s", e)
        await msg.answer(f"❌ Ошибка: {e}")


@dp.message(Command("list"))
async def cmd_list(msg: Message, user_id: str = "") -> None:
    from nexus.handlers.lists import handle_list_command
    await handle_list_command(msg, user_id=user_id)


@dp.message(Command("rules"))
async def cmd_rules(msg: Message, user_id: str = "") -> None:
    from nexus.handlers.agent_ui import show_rules
    await show_rules(msg, user_id)


@dp.message(Command("unsorted"))
async def cmd_unsorted(msg: Message, user_id: str = "") -> None:
    from nexus.handlers.agent_ui import show_unsorted
    await show_unsorted(msg, user_id)


@dp.message(Command("grant"))
async def cmd_grant(msg: Message) -> None:
    """Owner-only. /grant <tg_id> friend booking — выдать доступ к календарю.

    Пишет в общую heylark `grants`-базу (#23 / ADR-0026). Только owner доходит
    сюда — WhitelistMiddleware отсекает всех остальных.
    """
    parts = (msg.text or "").split()
    if len(parts) < 2:
        await msg.answer("Формат: /grant <tg_id> [friend] [booking]\nПример: /grant 12345678 friend booking")
        return
    try:
        tg_id = int(parts[1])
    except ValueError:
        await msg.answer("tg_id должен быть числом.")
        return
    role = parts[2] if len(parts) > 2 else "friend"
    app = parts[3] if len(parts) > 3 else "booking"
    if app != "booking":
        await msg.answer("Через бота выдаётся только `app=booking`. Другие — вручную в БД.")
        return
    from core.auth_grants import upsert_booking_grant
    ok = await upsert_booking_grant(tg_id, role=role)
    if ok:
        await msg.answer(f"✅ grant: tg_id={tg_id} · booking · {role} · approved")
    else:
        await msg.answer("⚠️ AUTH_DATABASE_URL не настроен — грант не записан.")


@dp.message(F.text)
async def handle_text(msg: Message, user_id: str = "") -> None:
    if not (msg.reply_to_message and await _is_reply_to_task_card(msg)):      # an edit of a task is not a new thought
        inbox.take(msg, user_id, "text", msg.text or "")   # beside the old path, off by default (#552)

    from core.layout import maybe_convert
    from nexus.handlers.tasks import _pending_has, _pending_get, handle_task_clarification

    from nexus.handlers.utils import react

    # Budget setup — перехватывает текст пока идёт настройка
    from nexus.handlers.finance import handle_budget_setup_text
    if await handle_budget_setup_text(msg, user_id):
        await react(msg, "⚡")
        return

    # Finance pending — сумма кастомного лимита после кнопки «Другая сумма» (#208)
    from nexus.handlers.finance import handle_finance_pending
    if await handle_finance_pending(msg, user_id):
        await react(msg, "👌")
        return

    # Lists pending — чеклист пункты, срок годности
    from nexus.handlers.lists import handle_list_pending
    if await handle_list_pending(msg, user_id):
        await react(msg, "🫡")
        return

    # Receipt clarify pending — уточнение категорий фото-чека текстом
    if await _handle_receipt_clarify(msg, user_id):
        await react(msg, "👌")
        return

    # Quick triggers (до классификатора)
    _tl = (msg.text or "").strip().lower()

    # Бюджет — v2: всегда Sonnet
    import re as _quick_re
    if _quick_re.search(r"покажи бюджет|сколько (могу тратить|свободных)|бюджет на месяц", _tl):
        from nexus.handlers.finance import start_budget_analysis
        await start_budget_analysis(msg, user_id)
        await react(msg, "🏆")
        return

    # День отдыха (стрик)
    if _quick_re.search(r"день\s+отдыха|передышка|отдыхаю\s+сегодня", _tl):
        try:
            from core.day_streak import request_rest_day
            from nexus.handlers.tasks import _get_user_tz
            tz = await _get_user_tz(msg.from_user.id)
            result = await request_rest_day(msg.from_user.id, tz)
            await msg.answer(result)
        except Exception as e:
            await msg.answer("⚠️ Ошибка: {}".format(e))
        await react(msg, "⚡")
        return

    from nexus.handlers.tasks import maybe_handle_reschedule_pending
    if await maybe_handle_reschedule_pending(msg):
        return

    if _pending_has(msg.from_user.id):
        pending = _pending_get(msg.from_user.id)
        # Если это edit-команда — обновляем pending задачу напрямую
        import re as _re
        _text_low = (msg.text or "").strip()
        _edit_match = _re.search(
            r"\b(?:поменяй|измени|обнови|смени|замени|исправь)\s+(?:категорию|категория)\s+(?:на\s+)?(.+)",
            _text_low, _re.IGNORECASE,
        )
        if _edit_match:
            from nexus.handlers.tasks import _pending_set, _show_task_confirm, resolve_task_category
            new_cat = _edit_match.group(1).strip()
            real_cat, suggestions = resolve_task_category(new_cat)
            if not real_cat:
                # match_select-правило: без реального совпадения в Notion
                # не пишем — раньше здесь молча принимался сырой текст
                # пользователя (напр. "работа", которой нет в списке
                # категорий), и pending обновлялся невидимым для юзера
                # образом без кнопки «Сохранить».
                hint = f" Похожие: {', '.join(suggestions)}" if suggestions else ""
                await msg.answer(f"❓ Не нашла «{new_cat}».{hint} — уточни?")
                await react(msg, "🤔")
                return
            pending["category"] = real_cat
            _pending_set(msg.from_user.id, pending)
            # Пере-показываем карточку подтверждения с рабочей кнопкой
            # «Сохранить» — раньше этот шорткат просто отвечал текстом без
            # клавиатуры, и пользователь не мог понять, применится ли
            # правка вообще (см. баг: "не уверена, сохранилась ли категория").
            await _show_task_confirm(msg, pending, msg.from_user.id)
            await react(msg, "⚡")
            return
        _edit_pri = _re.search(
            r"\b(?:поменяй|измени|обнови|смени|замени|исправь)\s+(?:приоритет)\s+(?:на\s+)?(.+)",
            _text_low, _re.IGNORECASE,
        )
        if _edit_pri:
            from nexus.handlers.tasks import _pending_set, _show_task_confirm
            new_pri = _edit_pri.group(1).strip()
            _pri_map = {"срочно": "Срочно", "важно": "Важно", "можно потом": "Можно потом", "потом": "Можно потом"}
            real_pri = _pri_map.get(new_pri.lower(), new_pri)
            if real_pri not in ("Срочно", "Важно", "Можно потом"):
                await msg.answer("❓ Не поняла приоритет. Варианты: срочно / важно / можно потом — уточни?")
                await react(msg, "🤔")
                return
            pending["priority"] = real_pri
            _pending_set(msg.from_user.id, pending)
            await _show_task_confirm(msg, pending, msg.from_user.id)
            await react(msg, "⚡")
            return
        await handle_task_clarification(msg)
        await react(msg, "⚡")
        return

    # ── Уточнение после создания задачи (5-мин окно) ─────────────────────────
    _raw_text = (msg.text or "").strip()
    from nexus.handlers.tasks import (
        _last_task_get, _CLARIFY_RE, _is_clarification_not_new_task, handle_last_task_clarify,
    )
    # Reply на карточку задачи/плашку напоминания побеждает last_task: правка
    # идёт в ТУ карточку (process_text → handle_reply_update), а не в
    # «последнюю созданную», которая может быть другой задачей.
    _reply_to_card = await _is_reply_to_task_card(msg)
    if (not _reply_to_card and _last_task_get(msg.from_user.id) and _CLARIFY_RE.search(_raw_text)
            and _is_clarification_not_new_task(_raw_text)):
        _handled = await handle_last_task_clarify(msg, _raw_text, msg.from_user.id, user_id)
        if _handled:
            await react(msg, "⚡")
            return

    # Перехват "это доход" / "это расход" — исправляем тип последней записи в Notion
    _type_m = _TYPE_CORRECTION_RE.match((msg.text or "").strip())
    if _type_m:
        type_word = _type_m.group(4).lower()
        new_type = "💰 Доход" if type_word == "доход" else "💸 Расход"
        # Ищем последнюю запись противоположного типа (чтобы исправить на нужный)
        from core.repos.finance_repo import finance_update
        ok = await finance_update(
            target_type="expense" if type_word == "доход" else "income",
            field="type_",
            new_value=new_type,
            user_id=user_id,
        )
        if not ok:
            # Попробовать и тот же тип (вдруг уже правильный, но нужна другая правка)
            ok = await finance_update(target_type=type_word, field="type_", new_value=new_type, user_id=user_id)
        if ok:
            await msg.answer(f"✏️ Тип исправлен → <b>{new_type}</b>", parse_mode="HTML")
        else:
            await msg.answer("⚠️ Нет записи для обновления.")
        return

    # Если последняя запись была финансовой (< 2 мин) и юзер говорит "измени категорию" —
    # обновить финансовую запись, а не задачу
    import time as _time_now
    _fin_edit_re = _re_nexus.compile(
        r"\b(поменяй|измени|обнови|смени|замени|исправь)\s+(категорию|категория)\s+(?:на\s+)?(.+)",
        _re_nexus.IGNORECASE,
    )
    _fin_edit_m = _fin_edit_re.search((msg.text or "").strip())
    if _fin_edit_m:
        last_fin = _last_finance_ts.get(msg.from_user.id, 0)
        if _time_now.time() - last_fin < 120:  # 2 минуты
            new_cat = _fin_edit_m.group(3).strip()
            from core.repos.finance_repo import finance_update
            ok = await finance_update(target_type="expense", field="category", new_value=new_cat, user_id=user_id)
            if not ok:
                ok = await finance_update(target_type="income", field="category", new_value=new_cat, user_id=user_id)
            if ok:
                await msg.answer(f"✏️ Категория → <b>{new_cat}</b>", parse_mode="HTML")
            else:
                await msg.answer("⚠️ Нет записи для обновления.")
            return

    text = maybe_convert(msg.text.strip())
    await process_text(msg, text, user_id)


async def _is_reply_to_task_card(msg: Message) -> bool:
    """True — reply на сообщение, у которого есть привязка к задаче: карточка «Задача создана», плашка напоминания
    или своё же сообщение, из которого вышла задача."""
    orig = msg.reply_to_message
    if not orig or not orig.from_user:
        return False
    try:
        from core.message_pages import get_message_page
        mapping = await get_message_page(msg.chat.id, orig.message_id)
        if mapping and mapping.get("bot") == "nexus" and mapping.get("page_type") == "task":
            return True
        from core.task_reminder_msg import get_task_reminder_by_message
        return bool(await get_task_reminder_by_message(msg.chat.id, orig.message_id))
    except Exception as e:
        logger.warning("_is_reply_to_task_card failed: %s", e)
        return False


async def process_text(msg: Message, text: str, user_id: str = "", *, agent: bool = True) -> None:
    """Ядро обработки текста: spell correction → classify → process_item → ответ.

    Вызывается из handle_text, handle_voice, handle_photo (caption).
    """
    from core.layout import maybe_convert
    from nexus.handlers.tasks import _get_user_tz
    from nexus.handlers.utils import react

    # Reply на своё сообщение, из которого вышла задача: правка той же задачи, а не новая запись
    orig = msg.reply_to_message
    if orig and orig.from_user and not orig.from_user.is_bot and await _is_reply_to_task_card(msg):
        from nexus.handlers.reply_update import handle_reply_update
        if await handle_reply_update(msg, user_id=user_id):
            return

    # Агент (#552, шаг C2): выключен без AGENT_KINDS. Взял сообщение — старый путь его не трогает;
    # не справился или вид не включён — сам вернёт сюда с agent=False.
    from nexus.agent import live as agent_live
    if agent and await agent_live.take(msg, text, user_id):
        await react(msg, "👀")
        return

    original_text = text  # ВАЖНО: сохранить до spell correction

    # Spell-correction через core/preprocess.py (общий с Аркана). Включает
    # whitelist (имена клиентов из 👥 Клиенты + 78 карт + эзо-термины),
    # anti-conversational + length guard.
    try:
        from core.preprocess import normalize_text
        text = await normalize_text(text, user_id=user_id)
    except Exception as e:
        logger.error("normalize_text failed: %s", e)

    if msg.reply_to_message and msg.reply_to_message.text:
        # Если это reply на сообщение бота — попробуем обновить Notion-запись
        if (
            msg.reply_to_message.from_user
            and msg.reply_to_message.from_user.is_bot
        ):
            # Reply на плашку напоминания/дедлайна = перенос этого напоминания
            # (intuitive UX: Кай отвечает «напомни в 19» прямо на плашку, #170).
            from core.task_reminder_msg import get_task_reminder_by_message
            _rem = await get_task_reminder_by_message(
                msg.chat.id, msg.reply_to_message.message_id
            )
            if _rem:
                # Reply «сделано/готово» на плашку = отметить задачу выполненной
                _done_words = {
                    "сделано", "готово", "выполнено", "done", "да", "ок", "ok",
                    "✅", "сделал", "сделала", "выполнил", "выполнила",
                }
                if text.strip().lower() in _done_words:
                    from nexus.handlers.tasks import handle_reminder_reply_done
                    await handle_reminder_reply_done(msg, _rem["task_id"], _rem.get("title") or "")
                    return
                from nexus.handlers.tasks import handle_reminder_reply_reschedule
                await handle_reminder_reply_reschedule(
                    msg, _rem["task_id"], _rem.get("title") or ""
                )
                return
            from nexus.handlers.reply_update import handle_reply_update
            if await handle_reply_update(msg, user_id=user_id):
                return

        prev = maybe_convert(msg.reply_to_message.text.strip())
        text = f"[контекст: {prev[:100]}]\n{text}"

    from nexus.handlers.utils import react
    await react(msg, "👀")
    await msg.bot.send_chat_action(msg.chat.id, "typing")
    uid = msg.from_user.id

    from nexus.handlers.tasks import _get_effective_tz
    tz_offset, _tz_label = await _get_effective_tz(uid, original_text)

    # ── URL + note keywords → быстрый путь в заметки ─────────────────────
    import re as _re_url
    _URL_PAT = _re_url.compile(r'https?://\S+')
    _NOTE_KW = _re_url.compile(r'\b(в заметк[иу]|запиши|сохрани|заметка)\b', _re_url.IGNORECASE)
    _found_urls = _URL_PAT.findall(original_text)
    _url_shortcut = False
    if _found_urls and _NOTE_KW.search(original_text):
        # Текст содержит URL + явное указание "в заметки" → сразу note
        url_str = " ".join(_found_urls)
        clean = _URL_PAT.sub("", original_text).strip()
        # Убираем ключевое слово
        clean = _re_url.sub(r'\b(в заметк[иу]|запиши|сохрани|заметка)\b', '', clean, flags=_re_url.IGNORECASE).strip()
        note_title = f"{clean} — {url_str}" if clean else url_str
        _url_items = [{"type": "note", "text": note_title, "tags": "", "url": url_str}]
        _url_shortcut = True
        logger.info("handle_text: URL+note shortcut → title=%s url=%s", note_title[:50], url_str[:80])

    try:
        if _url_shortcut:
            items = _url_items
        else:
            items = await classify(original_text, tz_offset=tz_offset, user_id=user_id)
        logger.info("handle_text: classify returned %d items: %s", len(items), [i.get("type") for i in items])

        lines = []
        has_clarify = False
        finance_data = None
        arcana_clarify_text = None
        unknown_clarify_text = None

        for data in items:
            logger.info("handle_text: processing item type=%s", data.get("type"))
            line = await process_item(data, original_text, msg, {}, user_id=user_id)
            logger.info("handle_text: process_item returned: %s", memory_secrets.hide(line)[:50] if line else "None/empty")

            if line and line.startswith("finance_clarify:"):
                # Распарсить: finance_clarify:kind:amount:category:source:title
                parts = line.split(":", 5)
                if len(parts) == 6:
                    _, kind, amount_str, category, source, title = parts
                    finance_data = {
                        "kind": kind,
                        "amount": float(amount_str),
                        "category": category,
                        "source": source,
                        "title": title,
                    }
                    _pkv.save(msg.from_user.id, _PK_FIN_TYPE,
                              {"data": finance_data, "text": text, "user_id": user_id or ""},
                              ttl=600)
                    has_clarify = True
            elif line and line.startswith("arcana_clarify:"):
                parts = line.split(":", 1)
                if len(parts) == 2:
                    arcana_clarify_text = parts[1]
                    _pkv.save(msg.from_user.id, _PK_ARCANA,
                              {"text": arcana_clarify_text}, ttl=600)
            elif line and line.startswith("unknown_clarify:"):
                unknown_clarify_text = line.split(":", 1)[1]
                _pkv.save(msg.from_user.id, _PK_UNKNOWN,
                          {"text": unknown_clarify_text, "user_id": user_id or ""},
                          ttl=_UNKNOWN_TTL)
            elif line:
                lines.append(line)
                # Запомнить время последней финансовой записи для контекста редактирования
                if data.get("type") in ("expense", "income") and "₽" in line:
                    import time as _time2
                    _last_finance_ts[msg.from_user.id] = _time2.time()

        # Show UI if unknown — offer action buttons
        if unknown_clarify_text:
            short = unknown_clarify_text[:60]
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="🛒 В покупки", callback_data=f"unk_buy_{msg.from_user.id}"),
                    InlineKeyboardButton(text="📋 Задача", callback_data=f"unk_task_{msg.from_user.id}"),
                ],
                [
                    InlineKeyboardButton(text="📝 Заметка", callback_data=f"unk_note_{msg.from_user.id}"),
                    InlineKeyboardButton(text="🧠 Запомнить", callback_data=f"unk_mem_{msg.from_user.id}"),
                ]
            ])
            await msg.answer(
                f"🤔 Не понял «<b>{short}</b>»\nЧто сделать?",
                reply_markup=kb,
            )
            await react(msg, "🤔")
        # Show UI if arcana clarify needed
        elif arcana_clarify_text:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="🔮 Это для Арканы", callback_data=f"arcana_choice_yes_{msg.from_user.id}"),
                    InlineKeyboardButton(text="✓ Это обычная задача", callback_data=f"arcana_choice_no_{msg.from_user.id}"),
                ]
            ])
            text_msg = (
                f"❓ <b>{arcana_clarify_text}</b>\n\n"
                f"Это для ритуалов/практики (Аркана) или обычная задача?"
            )
            await msg.answer(text_msg, reply_markup=kb)
            await react(msg, "🤔")
        # Show UI if low confidence finance
        elif has_clarify and finance_data:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="💸 Расход", callback_data=f"fin_type_expense_{msg.from_user.id}"),
                    InlineKeyboardButton(text="💰 Доход", callback_data=f"fin_type_income_{msg.from_user.id}"),
                ],
                [
                    InlineKeyboardButton(text="🔄 Бартер", callback_data=f"fin_type_barter_{msg.from_user.id}"),
                ]
            ])
            text_msg = (
                f"❓ {finance_data['amount']:,.0f}₽ — <b>{finance_data['title']}</b>\n\n"
                f"Это расход, доход или бартер?"
            )
            await msg.answer(text_msg, reply_markup=kb)
            await react(msg, "🤔")
        else:
            if len(lines) == 1:
                await msg.answer(lines[0])
            elif len(lines) > 1:
                body = "\n".join(f"{i+1}. {l}" for i, l in enumerate(lines))
                await msg.answer(f"Записано {len(lines)} операций:\n\n{body}")

        # Финальная реакция по типу из classify (не по результату process_item)
        item_type = items[0].get("type", "unknown") if items else "unknown"
        _final_react = item_type

    except Exception as e:
        _final_react = "error"
        trace = tb.format_exc()
        logger.error("handle_text error: %s", trace)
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
        logged = await log_error(text, "processing_error", "", trace, error_code=code)
        notion_status = "залогировано"
        short_err = err_str[:200] if err_str else "—"
        await msg.answer(
            f"❌ {suffix}\n"
            f"<code>{short_err}</code>\n"
            f"{notion_status}"
        )
        await react(msg, "🤡")
        return

    # Безусловная финальная реакция по типу classify
    # Только валидные Telegram реакции!
    _REACTION_MAP = {
        "task": "⚡", "expense": "👌", "income": "🏆",
        "note": "✍️", "memory_save": "💅", "memory_search": "👀", "obraz_question": "👀",
        "memory_delete": "💅", "memory_deactivate": "💅",
        "edit_note": "✍️", "note_search": "👀", "note_delete": "✍️",
        "task_done": "🔥", "task_cancel": "😈",
        "list_buy": "🫡", "list_done": "🏆", "list_done_bulk": "🏆",
        "list_check": "🫡", "list_subtask": "🫡",
        "list_inventory_add": "🌚", "list_inventory_search": "👀",
        "list_inventory_update": "🌚", "list_sum": "🤓",
        "edit_record": "⚡", "stats": "🤓", "question": "👀",
        "budget": "🏆", "debt_command": "🏆",
        "goal_command": "🏆", "limit_override": "🏆",
        "timezone_update": "⚡",
        "unknown": "🤔", "parse_error": "🤡",
        "arcana_redirect": "🌚",
        "adhd": "❤️‍🔥",
    }
    await react(msg, _REACTION_MAP.get(_final_react, "⚡"))


# ── Voice messages ──────────────────────────────────────────────────────────

@dp.message(F.voice | F.audio)
async def handle_voice(msg: Message, user_id: str = "") -> None:
    """Голосовое → Whisper → текст → pipeline."""
    from nexus.handlers.utils import react
    from core import voice, voice_kept
    from core.voice import transcribe

    if msg.voice:
        file = await msg.bot.get_file(msg.voice.file_id)
    else:
        file = await msg.bot.get_file(msg.audio.file_id)

    held = inbox.take(msg, user_id, "voice")
    text, failed, seconds = None, False, 0
    try:
        file_io = await msg.bot.download_file(file.file_path)
        content = file_io.read()

        await react(msg, "👀")

        seconds = (msg.voice or msg.audio).duration or 0
        try:
            text = await transcribe(content, seconds=seconds)
        except voice.Failed:
            failed = True
    finally:
        if held:                      # no words, whatever the reason: the place in the inbox is given back
            held.fill(text)
    if failed:
        kept = voice_kept.keep(msg, content, user_id=user_id, seconds=seconds)
        await msg.answer("🎤 Не распознал, голосовое сохранил. Разберу сам, повторять не нужно." if kept
                         else "🎤 Не распознал и сохранить не смог. Пришли ещё раз позже.")
        return
    if text is None:
        await msg.answer("🎤 Голосовые не настроены (OPENAI_API_KEY).")
        return
    if not text:
        await msg.answer("🎤 Не удалось распознать голосовое.")
        return

    # Длинное голосовое → длинная расшифровка: режем на чанки <4096,
    # иначе TelegramBadRequest «message is too long» (uncaught). Эхо —
    # plain text: единый <i>…</i> не пережил бы разбиение (битый тег в
    # чанке), а расшифровка Whisper не экранирована под HTML.
    from core.tg_send import send_long
    await send_long(msg, f"🎤 «{text}»")

    # Reschedule pending — «когда напомнить снова?» тоже можно ответить голосом
    from nexus.handlers.tasks import maybe_handle_reschedule_pending
    if await maybe_handle_reschedule_pending(msg, text=text):
        return

    # Lists pending — могут ждать ответ на чек/чеклист
    from nexus.handlers.lists import handle_list_pending
    if await handle_list_pending(msg, user_id):
        return

    await process_text(msg, text, user_id)


# ── Photo messages (receipts) ──────────────────────────────────────────────

_RECEIPT_CATS_MAP = {
    "коты": "🐾 Коты", "кот": "🐾 Коты", "корм": "🐾 Коты",
    "продукты": "🍜 Продукты", "еда": "🍜 Продукты",
    "кафе": "🍱 Кафе/Доставка", "доставка": "🍱 Кафе/Доставка",
    "транспорт": "🚕 Транспорт", "такси": "🚕 Транспорт",
    "сигареты": "🚬 Привычки", "привычки": "🚬 Привычки", "табак": "🚬 Привычки",
    "бьюти": "💅 Бьюти", "салон": "💅 Бьюти", "ногти": "💅 Бьюти",
    "здоровье": "🏥 Здоровье", "аптека": "🏥 Здоровье", "лекарства": "🏥 Здоровье",
    "подписки": "💻 Подписки", "подписка": "💻 Подписки",
    "ж***": "🏠 Жильё", "быт": "🏠 Жильё", "жкх": "🏠 Жильё",
    "одежда": "👗 Гардероб", "гардероб": "👗 Гардероб", "обувь": "👗 Гардероб",
    "прочее": "💳 Прочее",
}

_RECEIPT_CLARIFY_SYSTEM = """Пользователь уточняет категории для позиций из чека.

Позиции в чеке (id → название → сумма):
{all_items}

Пользователь написал: "{user_text}"

Допустимые категории:
🐾 Коты, 🍜 Продукты, 🍱 Кафе/Доставка, 🚕 Транспорт, 🚬 Привычки,
💅 Бьюти, 🏥 Здоровье, 💻 Подписки, 🏠 Жильё, 👗 Гардероб, 💳 Прочее

Задача: определи какие позиции пользователь уточняет и какую категорию назначает.
Пользователь пишет сокращённо: "кб" = Красное&Белое, "озон" = OZON, "пиплбот" = ПиплБот.
Сопоставь по смыслу/сокращению. Пользователь может переопределить ЛЮБУЮ позицию.

ВАЖНО: в поле "id" верни ТОЧНЫЙ id из списка выше (число).

Верни JSON: {{"overrides": [{{"id": 0, "category": "🚬 Привычки"}}]}}
Только JSON, без пояснений. Если "нет"/"пропустить" → {{"overrides": []}}
"""


def _receipt_summary_lines(items: list[dict]) -> list[str]:
    """Сформировать текст распознанного чека с разделением доход/расход."""
    lines = ["📸 <b>Чек распознан:</b>"]
    for item in items:
        typ = item.get("type", "expense")
        sign = "+" if typ == "income" else ""
        marker = "❓" if item.get("need_clarify") else item.get("category", "💳")
        lines.append(f"  {marker} {item['name']} — {sign}{item['amount']}₽")
    expenses = sum(it["amount"] for it in items if it.get("type") != "income")
    income = sum(it["amount"] for it in items if it.get("type") == "income")
    totals = []
    if expenses:
        totals.append(f"Расходы: {expenses}₽")
    if income:
        totals.append(f"Доходы: +{income}₽")
    if totals:
        lines.append("\n" + " · ".join(totals))
    return lines


async def _handle_receipt_clarify(msg: Message, user_id: str = "") -> bool:
    """Обработка текстового уточнения категорий фото-чека."""
    from core.list_manager import pending_get, pending_set, pending_del
    from core.vision import _VALID_EXPENSE_CATS

    uid = msg.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") != "receipt_clarify":
        return False

    text = (msg.text or "").strip()
    if not text:
        return False

    items = pending.get("items", [])
    is_bank = pending.get("is_bank", False)
    p_user_id = pending.get("user_id", user_id)

    skip_words = {"нет", "пропустить", "skip", "no", "—", "-"}
    if text.lower() in skip_words:
        for it in items:
            if it.get("need_clarify"):
                it["category"] = "💳 Прочее"
                it["need_clarify"] = False
    else:
        # Haiku парсит уточнение — по индексам позиций
        all_items_list = "\n".join(
            f"id={i} → {it['name']} → {it['amount']}₽ (текущая: {it.get('category', '?')}, need_clarify={it.get('need_clarify', False)})"
            for i, it in enumerate(items)
        )
        system = _RECEIPT_CLARIFY_SYSTEM.format(
            all_items=all_items_list,
            user_text=text,
        )
        applied = False
        try:
            from core.claude_client import ask_claude
            import json as _json
            raw = await ask_claude(
                prompt=f"Уточнение категорий: {text}",
                system=system,
                max_tokens=256,
                role="parse",
                temperature=0,
            )
            raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = _json.loads(raw)
            overrides = parsed.get("overrides", [])

            for ov in overrides:
                idx = ov.get("id")
                ov_cat = ov.get("category", "")
                if idx is None or not isinstance(idx, int) or idx < 0 or idx >= len(items):
                    continue
                if ov_cat not in _VALID_EXPENSE_CATS:
                    continue
                items[idx]["category"] = ov_cat
                items[idx]["need_clarify"] = False
                applied = True
        except Exception as e:
            logger.warning("receipt clarify Haiku error: %s, trying local", e)

        # Local fallback если Haiku не применил ничего
        if not applied:
            text_lower = text.lower()
            # Собрать все слова-категории из текста
            found_cats = []
            for keyword, cat in _RECEIPT_CATS_MAP.items():
                if keyword in text_lower:
                    found_cats.append(cat)

            if found_cats:
                # Если одна категория и один ❓ — применить
                unclear = [i for i, it in enumerate(items) if it.get("need_clarify")]
                if len(unclear) == 1 and len(set(found_cats)) == 1:
                    items[unclear[0]]["category"] = found_cats[0]
                    items[unclear[0]]["need_clarify"] = False

        # Оставшиеся ❓ → Прочее
        for it in items:
            if it.get("need_clarify"):
                it["category"] = "💳 Прочее"
                it["need_clarify"] = False

    # Показать итог и спросить подтверждение
    pending_del(uid)
    pending_set(uid, {
        "action": "photo_receipt",
        "items": items,
        "is_bank": is_bank,
        "user_id": p_user_id,
    })

    lines = _receipt_summary_lines(items)
    lines.append("Записать в финансы?")
    await msg.answer("\n".join(lines), parse_mode="HTML",
                     reply_markup=_receipt_confirm_kb(is_bank))
    return True


def _receipt_confirm_kb(is_bank: bool) -> InlineKeyboardMarkup:
    """Кнопки подтверждения. Банк → сразу Да/Нет, бумажный → Карта/Наличные/Нет."""
    from core.utils import cancel_button
    if is_bank:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Записать", callback_data="receipt_card"),
            cancel_button("Нет", "receipt_cancel"),
        ]])
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💳 Карта", callback_data="receipt_card"),
        InlineKeyboardButton(text="💵 Наличные", callback_data="receipt_cash"),
        cancel_button("Нет", "receipt_cancel"),
    ]])


@dp.message(F.photo)
async def handle_photo(msg: Message, user_id: str = "") -> None:
    """Фото → Vision → парсинг чека ИЛИ caption → текст. Подпись «в ателье» / «в гардероб» → вещь в ателье."""
    from nexus.handlers.utils import react
    from core.vision import parse_receipt
    from core.list_manager import pending_set
    from nexus.handlers import atelier_photo

    inbox.take(msg, user_id, "caption", msg.caption or "")
    photo = msg.photo[-1]
    if atelier_photo.wants_atelier(msg.caption):
        await react(msg, "👀")
        await atelier_photo.start(msg, user_id, photo.file_id, msg.caption or "")
        return
    file = await msg.bot.get_file(photo.file_id)
    file_io = await msg.bot.download_file(file.file_path)
    content = file_io.read()

    await react(msg, "👀")

    result = await parse_receipt(content)

    if result and result.get("items"):
        items = result["items"]
        is_bank = result.get("source") == "bank_app"
        uid = msg.from_user.id

        # Показать чек
        lines = _receipt_summary_lines(items)

        # Есть ли айтемы, требующие уточнения?
        unclear = [it for it in items if it.get("need_clarify")]
        if unclear:
            # Текстовое уточнение
            unclear_desc = ", ".join(f"{it['name']} {it['amount']}₽" for it in unclear)
            lines.append(f"\nУточни непонятные (❓):\n<code>{unclear_desc}</code>")
            lines.append("\nНапиши категории (или «нет» чтобы записать как Прочее)")
            pending_set(uid, {
                "action": "receipt_clarify",
                "items": items,
                "is_bank": is_bank,
                "user_id": user_id,
            })
            await msg.answer("\n".join(lines), parse_mode="HTML")
        else:
            # Всё определено — сразу подтверждение
            lines.append("Записать в финансы?")
            pending_set(uid, {
                "action": "photo_receipt",
                "items": items,
                "is_bank": is_bank,
                "user_id": user_id,
            })
            await msg.answer("\n".join(lines), parse_mode="HTML",
                             reply_markup=_receipt_confirm_kb(is_bank))
    elif msg.caption:
        from core.layout import maybe_convert
        text = maybe_convert(msg.caption.strip())

        # Reschedule pending — «когда напомнить снова?» можно ответить подписью к фото
        from nexus.handlers.tasks import maybe_handle_reschedule_pending
        if await maybe_handle_reschedule_pending(msg, text=text):
            return

        await process_text(msg, text, user_id)
    else:
        atelier_photo.remember_offer(msg.from_user.id, photo.file_id, user_id)
        await msg.answer("📸 Чека тут не вижу. Если это вещь, добавлю её в ателье.",
                         reply_markup=atelier_photo.offer_kb())


@dp.callback_query(lambda c: c.data and c.data.startswith("receipt_"))
async def on_receipt(query: CallbackQuery, user_id: str = "") -> None:
    """Подтверждение записи фото-чека в финансы."""
    from core.list_manager import pending_get, pending_del
    from core.repos.finance_repo import _repo as _fin_repo

    uid = query.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") != "photo_receipt":
        await query.answer("⏰ Сессия истекла.")
        return

    tz_offset = await _get_user_tz(uid)
    today_str = datetime.now(_user_tz(tz_offset)).strftime("%Y-%m-%d")

    action = query.data.replace("receipt_", "")
    if action == "cancel":
        pending_del(uid)
        try:
            await query.message.edit_reply_markup()
        except Exception:
            pass
        await query.answer("Отменено")
        return

    is_bank = pending.get("is_bank", False)
    source = "💳 Карта" if (action == "card" or is_bank) else "💵 Наличные"
    items = pending.get("items", [])
    p_user_id = pending.get("user_id", user_id)
    pending_del(uid)

    # Группировать по типу + категории
    by_cat: dict[str, dict] = {}
    for item in items:
        cat = item.get("category", "💳 Прочее")
        typ = item.get("type", "expense")
        key = f"{typ}:{cat}"
        if key not in by_cat:
            by_cat[key] = {"names": [], "total": 0, "type": typ, "cat": cat}
        by_cat[key]["names"].append(item["name"])
        by_cat[key]["total"] += item.get("amount", 0)

    lines = ["✅ <b>Записано:</b>"]
    for key, data in by_cat.items():
        desc = ", ".join(data["names"])
        fin_type = "💰 Доход" if data["type"] == "income" else "💸 Расход"
        await _fin_repo.add(
            date=today_str,
            amount=float(data["total"]),
            category=data["cat"],
            type_=fin_type,
            source=source,
            description=desc,
            bot_label="☀️ Nexus",
            user_id=p_user_id,
        )
        sign = "+" if data["type"] == "income" else ""
        lines.append(f"  {data['cat']}: {sign}{int(data['total'])}₽ ({desc})")

    # Раздельные итоги
    total_exp = sum(d["total"] for d in by_cat.values() if d["type"] == "expense")
    total_inc = sum(d["total"] for d in by_cat.values() if d["type"] == "income")
    totals = []
    if total_exp:
        totals.append(f"Расходы: {int(total_exp)}₽")
    if total_inc:
        totals.append(f"Доходы: +{int(total_inc)}₽")
    if totals:
        lines.append("\n" + " · ".join(totals) + f" · {source}")

    try:
        await query.message.edit_text("\n".join(lines), parse_mode="HTML")
    except Exception:
        await query.message.answer("\n".join(lines), parse_mode="HTML")

    # Лимиты (только для расходов)
    for key, data in by_cat.items():
        if data["type"] == "expense":
            try:
                from nexus.handlers.finance import _check_budget_limit
                await _check_budget_limit(data["cat"], query.message, p_user_id,
                                          amount=data["total"], tz_offset=tz_offset)
            except Exception:
                pass

    await query.answer("👌 Записано!")


@dp.callback_query(lambda c: c.data and (c.data.startswith("opt_") or c.data.startswith("note_replace:")))
async def on_note_opt_callback(query: CallbackQuery, user_id: str = "") -> None:
    from nexus.handlers.notes import handle_note_callback
    await handle_note_callback(query)


@dp.callback_query(lambda c: c.data and c.data.startswith("page:"))
async def on_page_callback(query: CallbackQuery, user_id: str = "") -> None:
    from core.pagination import handle_page_callback
    await handle_page_callback(query)


@dp.callback_query(lambda c: c.data and c.data.startswith("arcana_choice_"))
async def on_arcana_choice(query: CallbackQuery, user_id: str = "") -> None:
    """Handle: выбор между Аркана и Задача."""
    uid = query.from_user.id
    _p = _pkv.pop(uid, _PK_ARCANA, ttl=600)
    if not _p:
        await query.answer("⏱ Время истекло, попробуй снова")
        return

    text = _p["text"]
    parts = query.data.split("_")
    choice = parts[2]  # yes или no

    if choice != "yes":
        # «Задача»: общий путь создания (#373) — дата/время из текста, не сырой текст в title.
        # uid — из query.from_user: у query.message.from_user это бот.
        from nexus.handlers.tasks import create_task_from_text
        await query.answer("📋 Создаю задачу")
        await create_task_from_text(query.message, text, uid=uid, user_id=user_id)
        return

    msg_text = (
        "🔮 <b>Это работа для Арканы!</b>\n\n"
        "Перейди в <a href=\"https://t.me/arcana_kailark_bot\">🌒 Arcana</a> и отправь туда:\n"
        f"<code>{text[:100]}</code>\n\n"
        "Там я помогу с ритуалами, практикой и сеансами."
    )
    await query.message.edit_text(msg_text, parse_mode="HTML")
    await query.answer("✅ Выбор принят")


@dp.callback_query(lambda c: c.data and c.data.startswith("fin_type_"))
async def on_finance_clarify(query: CallbackQuery, user_id: str = "") -> None:
    """Handle finance type clarification (expense/income/barter)."""
    from core.repos.finance_repo import _repo as _fin_repo

    uid = query.from_user.id
    _p = _pkv.pop(uid, _PK_FIN_TYPE, ttl=600)
    if not _p:
        await query.answer("⏱ Время истекло, попробуй снова")
        return

    _tz = await _get_user_tz(uid)

    parts = query.data.split("_")
    if len(parts) < 3:
        return

    fin_type = parts[2]  # expense, income, barter
    finance_data = _p["data"]
    original_text = _p.get("text", "")
    stored_uid = _p.get("user_id") or user_id

    if fin_type == "expense":
        type_label = "💸 Расход"
        icon, sign = "💸", "−"
        source = finance_data["source"]
    elif fin_type == "income":
        type_label = "💰 Доход"
        icon, sign = "💰", "+"
        source = finance_data["source"]
    elif fin_type == "barter":
        type_label = "💸 Расход"
        icon, sign = "💸", "−"
        source = "🔄 Бартер"
    else:
        return

    result = await _fin_repo.add(
        date=datetime.now(_user_tz(_tz)).strftime("%Y-%m-%d"),
        amount=finance_data["amount"],
        category=finance_data["category"],
        type_=type_label,
        source=source,
        description=finance_data["title"],
        bot_label="☀️ Nexus",
        user_id=stored_uid or user_id,
    )

    if result:
        text_msg = (
            f"{icon} <b>{sign}{finance_data['amount']:,.0f}₽</b> · "
            f"<b>{finance_data['title']}</b>\n"
            f"🏷 {finance_data['category']} <i>{source}</i>"
        )
    else:
        text_msg = "❌ Ошибка записи в Notion"

    await query.message.edit_text(text_msg)
    await query.answer("✅ Сохранено")

    if result:
        # Раньше кнопочный выбор типа не запускал ни бюджет-чек/список покупок
        # (expense), ни подушку/предложение закрыть задачу (income) — общая
        # логика с прямым classify()-путём вынесена в core.classifier.finance_post_save.
        from core.classifier import finance_post_save
        await finance_post_save(
            fin_type, finance_data["category"], finance_data["title"],
            finance_data["amount"], query.message, stored_uid or user_id, _tz,
        )


_UNKNOWN_TTL = 300  # 5 min


@dp.callback_query(lambda c: c.data and c.data.startswith("unk_"))
async def on_unknown_clarify(query: CallbackQuery, user_id: str = "") -> None:
    """Handle unknown text → user chose action type."""
    uid = query.from_user.id
    pending = _pkv.pop(uid, _PK_UNKNOWN, ttl=_UNKNOWN_TTL)
    if not pending:
        await query.answer("⏰ Время истекло, отправь текст ещё раз")
        return

    original_text = pending["text"]
    notion_id = pending.get("user_id") or user_id

    from core.utils import message_as_actor

    # Parse action: unk_buy_123, unk_task_123, unk_note_123, unk_mem_123
    action = query.data.split("_")[1]  # buy, task, note, mem

    if action == "buy":
        from nexus.handlers.lists import handle_list_buy
        fake_data = {"text": original_text}
        await handle_list_buy(query.message, fake_data, user_id=notion_id)
        await query.answer("🛒 Добавляю в покупки")

    elif action == "task":
        # Общий путь создания задачи (#373): дата/время из текста, напоминание — по «напомни».
        from nexus.handlers.tasks import create_task_from_text
        await query.answer("📋 Создаю задачу")
        await create_task_from_text(query.message, original_text, uid=uid, user_id=notion_id)

    elif action == "note":
        from nexus.handlers.notes import handle_note
        await handle_note(message_as_actor(query), original_text, config.nexus.db_notes,
                          user_id=notion_id)
        await query.answer("📝 Создаю заметку")

    elif action == "mem":
        from nexus.handlers.memory import handle_memory_save
        fake_data = {"text": original_text}
        await handle_memory_save(message_as_actor(query), fake_data, user_id=notion_id)
        await query.answer("🧠 Сохраняю в память")


@dp.message()
async def handle_unauthorized(msg: Message) -> None:
    logger.warning(
        "Unauthorized: user_id=%s",
        msg.from_user.id if msg.from_user else "unknown",
    )


async def _kept_voice(msg: Message, words: str, user_id: str) -> None:
    """A recording read later (core/voice_kept). The questions that were waiting then are not answered with it now."""
    from core.tg_send import send_long
    held = inbox.take(msg, user_id, "voice")
    if held:
        held.fill(words)
    await msg.reply("🎤 Распознал это голосовое:")
    await send_long(msg, f"«{words}»")
    await process_text(msg, words, user_id)


async def retry_kept_voice(bot_: Bot) -> None:
    from core import voice_kept
    await voice_kept.retry(bot_, _kept_voice,
                           expired="🎤 Это голосовое так и не распознал за двое суток, запись удалил.",
                           unheard="🎤 В этом голосовом ничего не расслышал.")


async def _agent_old_path(msg: Message, text: str, user_id: str) -> None:
    await process_text(msg, text, user_id, agent=False)


from nexus.agent import live as _agent_live  # noqa: E402
_agent_live.setup(_agent_old_path)


async def main() -> None:
    logger.info("Nexus bot starting...")
    # message_pages.db и pending_tasks.db раньше лежали в корне (вне volume) и
    # стирались деплоем. Переносим из корня, если там остались; существующие
    # файлы в data/ не затираем.
    from core.data_paths import migrate_legacy_dbs, log_persistent_dbs
    migrate_legacy_dbs(("shared", "nexus"))
    log_persistent_dbs(("shared", "nexus"))
    from nexus.handlers.tasks import init_scheduler
    from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

    await bot.set_my_commands([
        BotCommand(command="start",   description="☀️ Начало работы"),
        BotCommand(command="help",    description="📖 Справка"),
        BotCommand(command="today",   description="🌅 Мой день"),
        BotCommand(command="tasks",   description="✅ Задачи"),
        BotCommand(command="finance", description="💰 Финансы"),
        BotCommand(command="budget",  description="📊 Бюджет"),
        BotCommand(command="list",    description="🗒️ Списки"),
        BotCommand(command="stats",   description="🏆 Статистика"),
        BotCommand(command="memory",  description="🧠 Память"),
        BotCommand(command="notes",   description="💡 Заметки"),
        BotCommand(command="adhd",    description="🦋 СДВГ-профиль"),
        BotCommand(command="tz",      description="🕐 Часовой пояс"),
    ])
    _base = config.miniapp_base_url
    for _attempt in range(3):
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                text="☀️ Nexus", web_app=WebAppInfo(url=f"{_base}/nexus")
            ))
            logger.info("set_chat_menu_button OK → %s/nexus", _base)
            break
        except Exception as e:
            logger.warning("set_chat_menu_button attempt %d failed: %s", _attempt + 1, e)
            if _attempt < 2:
                import asyncio as _aio
                await _aio.sleep(5)

    init_scheduler(bot)

    # FastAPI для Mini App — живёт в том же процессе, порт 8000
    try:
        from miniapp.backend.server import run_api_in_background
        import asyncio as _asyncio_api
        _asyncio_api.create_task(run_api_in_background())
        logger.info("FastAPI (miniapp) scheduled for startup on :8000")
    except Exception as e:
        logger.error("Failed to start miniapp FastAPI: %s", e)

    from nexus.handlers.tasks import restore_reminders_on_startup
    from apscheduler.triggers.cron import CronTrigger
    from nexus.handlers.tasks import _scheduler as nexus_scheduler
    if nexus_scheduler:
        # Расход на модели за месяц: одно предупреждение, когда дошёл до порога (#552)
        from core.llm_budget import check_and_warn
        # Голосовые, что не распознались сразу (#644)
        from apscheduler.triggers.interval import IntervalTrigger
        from core import voice_kept
        nexus_scheduler.add_job(
            retry_kept_voice,
            args=[bot],
            trigger=IntervalTrigger(seconds=voice_kept.EVERY_SEC),
            id="voice_retry",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        nexus_scheduler.add_job(
            check_and_warn,
            trigger=CronTrigger(minute=20),
            id="llm_budget_warning",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # Агент «только план» (#552): выключен без AGENT_PLAN, ничего не создаёт
        from apscheduler.triggers.interval import IntervalTrigger

        from nexus.agent import job as agent_job
        nexus_scheduler.add_job(
            agent_job.run_once,
            trigger=IntervalTrigger(seconds=agent_job.EVERY_SECONDS),
            id="agent_plan",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # Живой агент (#552): сказать о мыслях, ответ по которым потерялся при перезапуске
        from nexus.agent import live as agent_live
        nexus_scheduler.add_job(
            agent_live.sweep,
            args=[bot],
            trigger=IntervalTrigger(seconds=90),
            id="agent_sweep",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # 🗒️ Списки: клон повторяющихся покупок — ежедневно 00:00 UTC (03:00 МСК)
        from core.list_manager import clone_recurring
        nexus_scheduler.add_job(
            clone_recurring,
            trigger=CronTrigger(hour=0, minute=0),
            id="list_recurring",
            replace_existing=True,
        )
        # Cats: courses of medicine that are over stop reminding (#674). Hourly: the day ends at the owner's midnight
        from core.cat_reminders import close_finished_courses
        nexus_scheduler.add_job(
            close_finished_courses,
            trigger=CronTrigger(minute=5),
            id="cat_courses_finish",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # 🎂 Дни рождения: задача «Поздравить» + пуш день в день — 07:00 UTC (10:00 МСК), только на BIRTHDAY_PUSH_TG_ID
        from core.birthdays import send_birthday_pushes
        nexus_scheduler.add_job(
            send_birthday_pushes,
            args=[bot],
            trigger=CronTrigger(hour=7, minute=0),
            id="birthday_pushes",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=6 * 3600,
        )
        # 🔎 Трассы поиска по памяти: удалить старше 30 дней — ежедневно 03:30 UTC
        from core.memory_trace import purge_old_traces
        nexus_scheduler.add_job(
            purge_old_traces,
            trigger=CronTrigger(hour=3, minute=30),
            id="memory_trace_purge",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        # Напоминания: периодический re-arm из PG каждые 90 секунд (#210).
        # APScheduler теряет in-memory job'ы при рестарте (частый auto-pull +
        # watchfiles на nexus/core/miniapp), а restore со старта ловит только
        # момент рестарта. Короткий интервал + 120с grace в _schedule_reminder
        # → пропущенное напоминание доезжает максимум через ~90с, а не «на
        # следующем деплое».
        from apscheduler.triggers.interval import IntervalTrigger
        from core.care import send_overdue_alerts
        # Уход за котами: одно предупреждение владельцу, если цикл расписания ситтера просрочен больше 3 часов.
        nexus_scheduler.add_job(
            send_overdue_alerts,
            trigger=IntervalTrigger(minutes=15),
            id="care_overdue",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        nexus_scheduler.add_job(
            restore_reminders_on_startup,
            kwargs={"periodic": True},
            trigger=IntervalTrigger(seconds=90),
            id="reminder_resync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    # Логируем все запланированные cron jobs
    if nexus_scheduler:
        cron_jobs = [(j.id, str(j.trigger), str(j.next_run_time)) for j in nexus_scheduler.get_jobs()]
        logger.info("Scheduled cron jobs (%d): %s", len(cron_jobs), cron_jobs)

    # restore_reminders планируем ПОСЛЕ старта polling,
    # иначе бот не может отправлять сообщения (missed reminders)

    async def _on_startup(**kwargs) -> None:
        await restore_reminders_on_startup()
        # Пинга «поднялся» в лог-группу больше нет: деплой сообщает CI (ops-notify), падение или
        # крэш-цикл контейнера сообщает host-монитор. В лог пишем только версию.
        log_version("nexus")
        # NB: booking API живёт в этом же процессе; топик букинга (1182) остаётся для ошибок Zarya
        # и строк аудита броней.
        start_heartbeat()  # фоновый heartbeat для docker healthcheck

    dp.startup.register(_on_startup)
    await dp.start_polling(bot, allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
