"""Saving an accepted budget plan: the memory lines, the checklist tasks, the review of the period.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from core.budget import (
    cat_link as _cat_link,
    get_limits as _get_limits,
    load_budget_data as _load_budget_data,
    pick_debt_payment as _pick_debt_payment,
)
from core.config import FINANCE_CATEGORIES as CATEGORIES
from core.location import get_user_tz as _get_user_tz
from core.props import _select, _title
from core.repos.finance_repo import _repo
from core.tg_send import send_long
from datetime import datetime, timedelta
from nexus.handlers.finance_budget_setup import _budget_del, _budget_get
from nexus.handlers.finance_money import _first_burning_debt_name, _nearest_goal
from typing import Dict, List, Tuple
from nexus.handlers import finance

logger = finance.logger


async def _upsert_budget_checklist(
    title: str,
    item_names: List[str],
    deadline_iso: str,
    user_id: str,
    chat_id: int,
    tz_offset: int = 3,
) -> None:
    """Создать/обновить задачу-чеклист с подзадачами на позиции плана.

    Паттерн — тот же, что у «📋 Подзадачи» (core/subtasks_handler.py,
    handle_list_subtask в lists.py): родительская ✅ Задача + чеклист в
    🗒️ Списки с relation task_rel на неё. НЕ tasks.parent_task_id — эта
    колонка в схеме есть, но нигде в коде не читается/не пишется, реальные
    подзадачи в системе всегда идут через 🗒️ Списки.

    Дедупликация по точному совпадению title (месяц+год внутри title —
    одна и та же задача на весь период): повторное Принятие плана в том же
    периоде находит существующую активную задачу и пересоздаёт её подзадачи
    под новый список вместо создания дубля.

    Дедлайн — конец периода. Напоминание — мягкое, за 3 дня до дедлайна
    (тот же паттерн, что у обычных задач: _do_save_task в tasks.py — при
    заданном напоминании отдельный deadline-job не ставится, только оно).
    """
    if not item_names:
        return

    from core.props import _title, _status, _select, _relation
    from nexus.handlers.tasks import (
        _date_with_tz, _schedule_reminder, _schedule_deadline_check,
    )
    from nexus.repos.pg_tasks_repo import PgTasksRepo as _PgTasksRepo
    from core.repos.lists_repo import _repo as _lists_repo

    deadline_dt = datetime.strptime(deadline_iso, "%Y-%m-%d")
    reminder_dt = deadline_dt - timedelta(days=3)
    today_local = datetime.now(finance._user_tz(tz_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
    reminder_iso = reminder_dt.strftime("%Y-%m-%d") if reminder_dt.date() > today_local.date() else ""

    pg_tasks = _PgTasksRepo()
    existing = await pg_tasks.find_by_title(title, user_id=user_id)
    task_id = next((t.id for t in existing if t.title == title), None)

    if task_id:
        # Пересоздаём подзадачи под новый список — дедлайн/напоминание не
        # трогаем (тот же период, тот же title → они не изменились).
        old_items = await _lists_repo.get("📋 Чеклист", "☀️ Nexus", user_id)
        stale_ids = [it["id"] for it in old_items if it.get("task_rel") == task_id]
        if stale_ids:
            await _lists_repo.archive(stale_ids)
            logger.info("_upsert_budget_checklist: archived %d stale items for %r", len(stale_ids), title)
    else:
        props: dict = {
            "Задача": _title(title),
            "Статус": _status("Not started"),
            "Приоритет": _select("Важно"),
            "Категория": _select("💳 Прочее"),
            "Дедлайн": _date_with_tz(deadline_iso, tz_offset),
        }
        if reminder_iso:
            props["Напоминание"] = _date_with_tz(reminder_iso, tz_offset)
        if user_id:
            props["🪪 Пользователи"] = _relation(user_id)

        from nexus.repos.tasks_repo import _repo as _tasks_repo
        from core.config import config
        task_id = await _tasks_repo.create(config.nexus.db_tasks, props)
        if not task_id:
            logger.error("_upsert_budget_checklist: failed to create parent task %r", title)
            return
        logger.info("_upsert_budget_checklist: created task %s %r", task_id, title)

        if reminder_iso:
            await _schedule_reminder(chat_id, title, reminder_iso, task_id, tz_offset)
        else:
            await _schedule_deadline_check(chat_id, title, deadline_iso, task_id, tz_offset)

    items = [{"name": name, "group": title, "task_rel": task_id} for name in item_names]
    await _lists_repo.add(items, "📋 Чеклист", "☀️ Nexus", user_id)


# ── Save Plan ────────────────────────────────────────────────────────────────

async def _save_budget_plan(message: Message, uid: int) -> None:
    """Сохранить принятый план в Notion Память."""
    tz_offset = await _get_user_tz(uid)
    state = _budget_get(uid) or {}
    plan = state.get("plan", {})
    notion_uid = state.get("notion_uid", "")
    bot_msg_id = state.get("msg_id", 0)

    logger.info("_save_budget_plan: uid=%s notion_uid=%s plan_keys=%s", uid, notion_uid[:8] if notion_uid else "none", list(plan.keys()))

    # Удаляем старое сообщение и шлём статус ниже
    if bot_msg_id:
        try:
            await message.bot.delete_message(message.chat.id, bot_msg_id)
        except Exception:
            pass
    loading = await message.answer("💾 <b>Сохраняю план...</b>", parse_mode="HTML")

    # Доходы — категория 🔒 Постоянные, ключ income_*
    for inc in plan.get("income", []):
        name = inc.get("source", inc.get("name", "?"))
        amt = inc.get("amount", 0)
        key = "income_{}".format(name.lower().replace(" ", "_"))
        text = "доход: {} — {}₽/мес".format(name, amt)
        await _save_memory_entry(key, text, notion_uid)

    # Фиксы — сначала деактивируем удалённые, потом сохраняем актуальные (PG, #145)
    new_fixed_keys = set()
    for f in plan.get("fixed", []):
        cat = f.get("category", "📌 Прочее")
        name = f.get("name", "?")
        new_fixed_keys.add("постоянно_{}".format(_cat_link(cat) + "_" + name.lower().replace(" ", "_")))

    if notion_uid:
        try:
            from core import budget_lines
            stale = await budget_lines.deactivate_missing(
                notion_uid, "fixed", {k[len("постоянно_"):] for k in new_fixed_keys})
            if stale:
                logger.info("_save_budget_plan: deactivated %d removed fixed", stale)
        except Exception as e:
            logger.error("_save_budget_plan: failed to deactivate old fixed: %s", type(e).__name__)

    for f in plan.get("fixed", []):
        cat = f.get("category", "📌 Прочее")
        name = f.get("name", "?")
        amt = f.get("amount", 0)
        if "разов" in name.lower():
            # sanity-check: разовые должны быть в plan["one_time"], не тут.
            # Пишем как постоянно_ всё равно (не роняем критичный путь), но громко логируем.
            logger.warning(
                "_save_budget_plan: fixed item %r выглядит разовым — one_time-разделение "
                "в промпте не сработало; пишу в постоянно_ всё равно", name,
            )
        await _save_memory_entry(
            "постоянно_{}".format(_cat_link(cat) + "_" + name.lower().replace(" ", "_")),
            "постоянно: {} ({}) — {}₽/мес".format(name, cat, amt),
            notion_uid,
        )

    # Разовые из composite-дампа /budget НЕ пишутся в Финансы. Железный принцип
    # проекта: планирование бюджета никогда не создаёт запись в Финансах —
    # только в Память и служебные таблицы (debts, cushion). См. docs/specs/BUDGET.md.
    # НЕ возвращать сюда вызов _write_one_time_expense / _save_finance.
    #
    # Но каждая позиция сохраняется в Память индивидуально (ключ разовый_*) —
    # не для диалога, а чтобы было с чем сопоставлять текст будущих транзакций
    # (classify → category="📦 Разовые"). Старые разовый_* прошлого периода,
    # которых нет в новом списке, — деактивируем (как постоянно_* выше).
    one_time_items = plan.get("one_time", []) or []
    new_one_time_keys = set()
    for ot in one_time_items:
        ot_name = ot.get("name") or ot.get("description") or "разовый расход"
        new_one_time_keys.add("разовый_{}".format(ot_name.lower().replace(" ", "_")))

    if notion_uid:
        try:
            from core import budget_lines
            stale_ot = await budget_lines.deactivate_missing(
                notion_uid, "one_time", {k[len("разовый_"):] for k in new_one_time_keys})
            if stale_ot:
                logger.info("_save_budget_plan: deactivated %d stale one-time", stale_ot)
        except Exception as e:
            logger.error("_save_budget_plan: failed to deactivate old one-time: %s", type(e).__name__)

    for ot in one_time_items:
        ot_name = ot.get("name") or ot.get("description") or "разовый расход"
        ot_amt = ot.get("amount", 0)
        await _save_memory_entry(
            "разовый_{}".format(ot_name.lower().replace(" ", "_")),
            "разовое: {} — {}₽".format(ot_name, ot_amt),
            notion_uid,
        )

    # 🔒 Фикс и 📦 Разовые — обычные категории лимита. Размер = прямая сумма
    # позиций (НЕ compute_limits, НЕ приоритетный делёж). Апсерт по ключу —
    # каждый период разовые свои, перезаписываются при новом Принятии.
    fixed_total = int(plan.get("fixed_total")
                      or sum(float(f.get("amount", 0) or 0) for f in plan.get("fixed", [])))
    one_time_total = int(plan.get("one_time_total")
                         or sum(float(o.get("amount", 0) or 0) for o in one_time_items))
    await _save_memory_entry("лимит_фикс", "лимит: 🔒 Фикс — {}₽/мес".format(fixed_total), notion_uid)
    await _save_memory_entry("лимит_разовые", "лимит: 📦 Разовые — {}₽/мес".format(one_time_total), notion_uid)

    # Лимиты — НЕ перезаписывать [ручной]
    existing_limits = await _get_limits(notion_uid)
    for l in plan.get("limits", []):
        cat = l.get("category", "📌 Прочее")
        amt = l.get("amount", 0)
        cat_key = _cat_link(cat)
        # Check if existing limit is manual — don't overwrite
        if l.get("manual"):
            manual_tag = " [ручной]"
        else:
            # Не перезаписывать ручной лимит — читаем существующий из PG (#145)
            _skip = False
            if notion_uid:
                try:
                    from core import budget_lines
                    _skip = await budget_lines.is_manual_limit(notion_uid, cat_key)
                except Exception:
                    pass
            if _skip:
                continue
            manual_tag = ""
        await _save_memory_entry(
            "лимит_{}".format(cat_key),
            "лимит: {} — {}₽/мес{}".format(cat, amt, manual_tag),
            notion_uid,
        )

    # Импульсивный
    impulse = plan.get("impulse_budget", 0)
    if impulse:
        await _save_memory_entry(
            "лимит_импульсивный",
            "лимит: 🎲 Импульсивный — {}₽/мес".format(impulse),
            notion_uid,
        )

    # Подушка — отдельный трекер (не цель_-факт). Здесь только запоминаем взнос
    # этого плана (20% дохода в комфортный месяц / 0 в тяжёлый): он показывается
    # в плане, но в баланс сам не начисляется (#493).
    try:
        from core.repos.pg_cushion_repo import _repo as _cushion_repo
        await _cushion_repo.set_planned_contribution(
            notion_uid, float(plan.get("cushion_contribution", 0) or 0),
        )
    except Exception as e:
        logger.error("_save_budget_plan cushion planned: %s", e)

    # Долги (поддержка и debts_monthly и queued_debts)
    from core.repos.pg_debts_repo import _repo as _debt_repo
    all_plan_debts = plan.get("debts_monthly", plan.get("debts", []))
    all_plan_debts += plan.get("queued_debts", [])
    # Also merge strategies from state
    debt_strategies = state.get("debt_strategies", [])
    strategy_map = {s["name"].lower(): s for s in debt_strategies} if debt_strategies else {}
    for d in all_plan_debts:
        name = d.get("name", "?")
        amt = d.get("total", d.get("amount", 0))
        dl = d.get("deadline", "")
        strategy = d.get("strategy", "")
        monthly = d.get("monthly", d.get("monthly_payment", 0))
        # Merge from strategy dialog if not in plan
        name_lower = name.lower()
        if not strategy and name_lower in strategy_map:
            strategy = strategy_map[name_lower].get("strategy", "")
            monthly = strategy_map[name_lower].get("monthly_payment", monthly)
        await _debt_repo.upsert(
            notion_uid, name, "i_owe",
            amount=float(int(amt)),
            deadline=dl or None,
            strategy=strategy or None,
            monthly_payment=float(monthly),
        )

    # Цели → таблица goals (#205)
    from core.repos.pg_goals_repo import _repo as _goals_repo
    for g in plan.get("goals", []):
        await _goals_repo.upsert(
            notion_uid, g.get("name", "?"),
            target=float(g.get("total", 0) or 0),
            monthly=float(g.get("monthly", 0) or 0),
        )

    # Чеклист-задачи «Оплатить Фикс / Разовые» — дедлайн = конец периода
    # (день перед следующим payday).
    try:
        payday = await finance._get_payday(notion_uid)
        period_start, period_end = finance._period_bounds(payday, tz_offset=tz_offset)
        period_start_dt = datetime.strptime(period_start, "%Y-%m-%d")
        month_label = "{} {}".format(
            finance._RU_MONTHS.get(period_start_dt.month, str(period_start_dt.month)),
            period_start_dt.year,
        )
        chat_id = message.chat.id

        fixed_names = [
            "{} — {}₽".format(f.get("name", "?"), int(f.get("amount", 0) or 0))
            for f in plan.get("fixed", [])
        ]
        await _upsert_budget_checklist(
            "Оплатить Фикс — {}".format(month_label), fixed_names,
            period_end, notion_uid, chat_id, tz_offset,
        )

        one_time_names = [
            "{} — {}₽".format(
                ot.get("name") or ot.get("description") or "разовый расход",
                int(ot.get("amount", 0) or 0),
            )
            for ot in one_time_items
        ]
        await _upsert_budget_checklist(
            "Оплатить Разовые — {}".format(month_label), one_time_names,
            period_end, notion_uid, chat_id, tz_offset,
        )
    except Exception as e:
        logger.error("_save_budget_plan: checklist tasks failed: %s", e, exc_info=True)

    logger.info("_save_budget_plan: all entries saved, building budget message")

    # Build goal priority buttons — only for goals with monthly > 0 (not "после долгов")
    goals = plan.get("goals", [])
    active_goals = [g for g in goals if g.get("monthly", 0) > 0]
    goal_buttons_rows = []
    if len(active_goals) > 1:
        goal_btns = []
        for g in goals[:6]:
            if g.get("monthly", 0) > 0:
                name = str(g.get("name", "?"))
                goal_btns.append(InlineKeyboardButton(
                    text="🎯 {}".format(name),
                    # Имя цели прямо в callback_data — сессия к моменту нажатия
                    # уже закрыта (on_budget_accept), из state его не достать.
                    callback_data="bsetup_priog_{}".format(name[:40]),
                ))
        for j in range(0, len(goal_btns), 2):
            goal_buttons_rows.append(goal_btns[j:j+2])

    # Показать итоговый бюджет
    budget_msg = await finance.build_budget_message(notion_uid, tz_offset)
    result_text = "✅ <b>План на {} принят и сохранён!</b>\n\n{}".format(
        finance._RU_MONTHS.get(datetime.now(finance._user_tz(tz_offset)).month, "месяц"),
        budget_msg or "Вызови /budget для просмотра.",
    )

    if active_goals and len(active_goals) > 1:
        result_text += "\n\n🎯 <b>Какая цель важнее?</b>"
    elif goals and not active_goals:
        # All goals are deferred
        result_text += "\n\n🎯 Цели стартуют после закрытия долгов"

    markup = InlineKeyboardMarkup(inline_keyboard=goal_buttons_rows) if goal_buttons_rows else None

    # Сессия закрывается здесь ВСЕГДА (и дублируется в on_budget_accept). Кнопки
    # «🎯 приоритет» больше не зависят от state — имя цели в их callback_data.
    _budget_del(uid)

    try:
        await loading.edit_text(result_text, parse_mode="HTML", reply_markup=markup)
    except Exception:
        try:
            # Длинный план → чанки <4096 (edit_text не режется); короткий
            # «✅ План сохранён» остаётся крайней страховкой на любой иной сбой.
            await send_long(message, result_text, parse_mode="HTML", reply_markup=markup)
        except Exception:
            await message.answer("✅ План сохранён! Вызови /budget для просмотра.")


# ── Save to Memory ───────────────────────────────────────────────────────────


async def _save_memory_entry(key: str, fact: str, user_id: str = "") -> None:
    """Upsert строки плана бюджета (#421): доход, постоянный расход, разовая позиция или лимит.

    Ключ (`income_` / `постоянно_` / `разовый_` / `лимит_`) называет вид строки, факт несёт имя и сумму — в таком виде пишут все
    писатели плана. Строка идёт в таблицу budget_lines, а не в Память.
    """
    if not user_id:
        logger.warning("_save_memory_entry: no user_id, skip key=%s", key)
        return
    from core import budget_lines
    logger.info("_save_memory_entry: key=%s user=%s", key, user_id[:8])
    try:
        if await budget_lines.save_from_fact(user_id, key, fact) is None:
            logger.error("_save_memory_entry: not a plan line, key=%s", key)
    except Exception as e:
        logger.error("_save_memory_entry FAILED: %s for key=%s", type(e).__name__, key)


# ── Period review (calculation) ─────────────────────────────────────────────────


async def _budget_period_review(user_id: str = "", tz_offset: int = 3) -> Tuple[str, float]:
    """Review spending vs limits for the PREVIOUS period. Returns (formatted_text, savings_total).

    tz_offset — личный tz пользователя (границы прошлого периода по его дню)."""
    payday = await finance._get_payday(user_id)
    period_start_str, period_end_str = finance._period_bounds(payday, previous=True, tz_offset=tz_offset)

    # Get spending for that period
    records = await _repo.query_records(
        type_="💸 Расход", date_from=period_start_str, date_to=period_end_str, page_size=500,
        user_id=user_id,
    )

    # Format review
    start_date = datetime.strptime(period_start_str, "%Y-%m-%d")
    month_name = finance._RU_MONTHS.get(start_date.month, str(start_date.month))
    title = "📊 <b>Ревью за {} ({} → {})</b>".format(
        month_name,
        start_date.strftime("%d.%m"),
        datetime.strptime(period_end_str, "%Y-%m-%d").strftime("%d.%m"),
    )
    if not records:
        # нет записей это «неизвестно», а не «сэкономила весь план» (#493)
        return title + "\n\nДанных нет: за этот период не записано ни одной траты.", 0.0

    spending_by_cat: Dict[str, float] = {}
    for r in records:
        amt = float(r.amount or 0)
        cat = r.category or "Прочее"
        spending_by_cat[cat] = spending_by_cat.get(cat, 0) + amt

    # Get limits from Memory (PG)
    limits = await _get_limits(user_id)

    # Get debt payments
    budget_data = await _load_budget_data(user_id)
    debts = budget_data.get("долги", [])

    lines = [title]

    total_saved = 0.0
    cat_lines = []
    for cat_link, limit_amount in sorted(limits.items(), key=lambda x: -x[1]):
        # Find matching full category name
        full_cat = None
        for c in CATEGORIES:
            if _cat_link(c) == cat_link or cat_link in _cat_link(c):
                full_cat = c
                break
        if not full_cat:
            full_cat = cat_link

        spent = spending_by_cat.get(full_cat, 0)
        diff = limit_amount - spent
        if diff >= 0:
            cat_lines.append("  {} {:,.0f} / {:,.0f}₽ — сэкономила {:,.0f}₽ 🟢".format(
                full_cat, spent, limit_amount, diff))
            total_saved += diff
        else:
            cat_lines.append("  {} {:,.0f} / {:,.0f}₽ — перерасход {:,.0f}₽ 🔴".format(
                full_cat, spent, limit_amount, abs(diff)))
            total_saved += diff  # negative

    if cat_lines:
        lines.append("\n📊 По категориям:")
        lines.extend(cat_lines)

    if total_saved >= 0:
        lines.append("\n💰 Итого: сэкономила <b>{:,.0f}₽</b>".format(total_saved))
    else:
        lines.append("\n💸 Итого: перерасход <b>{:,.0f}₽</b>".format(abs(total_saved)))

    # Debt info
    for d in debts:
        name = d.get("name", "")
        amt = d.get("amount", 0)
        if name and amt:
            lines.append("\n📋 Долг {}: осталось {:,.0f}₽".format(name, amt))

    # ── Совет куда направить экономию периода (детерминированно, без LLM) ──
    # При перерасходе (total_saved <= 0) совета нет.
    if total_saved > 0:
        saved_int = int(round(total_saved))
        cushion = budget_data.get("подушка") or {}
        c_balance = float(cushion.get("balance", 0) or 0)
        c_target = float(cushion.get("target") or 0)
        goals = budget_data.get("цели", [])
        debt_name = _first_burning_debt_name(debts)
        debt_payment = _pick_debt_payment(debts)

        if debt_payment > 0 and debt_name:
            lines.append(
                "\n💡 Сэкономленные {:,}₽ уйдут в общий пул следующего периода — "
                "можно направить их на ускорение выплаты {}.".format(saved_int, debt_name))
        elif c_target > 0 and c_balance < c_target:
            lines.append(
                "\n💡 Есть смысл отправить эти {:,}₽ в подушку — сейчас в ней "
                "{:,.0f}₽ из {:,.0f}₽.".format(saved_int, c_balance, c_target))
        elif goals:
            g = _nearest_goal(goals)
            lines.append(
                "\n💡 Можно приблизить «{}» ({:,.0f}₽) — сейчас у тебя {:,}₽ сверху плана.".format(
                    g.get("name", "цель"), float(g.get("target", 0) or 0), saved_int))

    return "\n".join(lines), total_saved


# Автоматическое ревью периода, начисление в подушку и «пора обновить бюджет» убраны (#493): баланс подушки
# меняется только явным действием. _budget_period_review остаётся расчётом до нового модуля денег (#303).
