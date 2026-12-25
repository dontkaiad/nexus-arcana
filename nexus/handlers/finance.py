"""nexus/handlers/finance.py"""
from __future__ import annotations

import json
import logging
import random
import re
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Set, Tuple

from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram import Router, F
from core.claude_client import ask_claude
from nexus.handlers.utils import react
from core.tg_send import send_long
from core.props import _title, _number, _select, _text
from core.repos.finance_repo import _repo
from core.config import FINANCE_CATEGORIES as CATEGORIES
from core.location import get_user_tz as _get_user_tz  # личный tz юзера (дефолт 3)
from core import pending_kv as _pkv  # persist-pending поверх SQLite (переживает рестарт, #208)

# Парсинг бюджета вынесен в core.budget — здесь re-export под старыми именами
# для backward compat с существующими call-sites в модуле.
from core.budget import cat_link as _cat_link, display_limit_name as _display_limit_name, get_limits as _get_limits, load_budget_data as _load_budget_data, compute_limits as _compute_limits, pick_debt_payment as _pick_debt_payment, CAT_HABITS as _CAT_HABITS, CAT_LIFE as _CAT_LIFE, LIFE_BUDGET_CATEGORIES as _LIFE_BUDGET_CATEGORIES, split_life_and_habits as _split_life_and_habits, calendar_week_start_iso as _calendar_week_start_iso, CUSHION_COMFORTABLE_RATE as _CUSHION_RATE, BUDGET_TIGHT_THRESHOLD, is_parallel_limit as _is_parallel_limit_name, discretionary_free as _discretionary_free

# #259: 9 отдельных лимитов → 2 (Бюджет на жизнь + Привычки). Привычки —
# единственная категория с реальным enforcement, вдобавок по календарной
# неделе, а не по всему платёжному периоду (Кай хочет видеть перерасход
# быстрее, не ждать конца месяца). HABITS_WEEKLY_DIVISOR — грубое допущение
# "4 недели в месяце" (не точный подсчёт недель периода) — сознательно просто,
# можно уточнить позже, если понадобится.
_HABITS_WEEKLY_DIVISOR = 4

logger = logging.getLogger("nexus.finance")
MOSCOW_TZ = timezone(timedelta(hours=3))

router = Router()

# ── Бюджет: предупреждения по привычкам ──────────────────────────────────────
HABIT_WARNINGS = [
    "💡 5 000₽/мес на привычки = 60 000₽/год. Это новый телефон.",
    "💡 Пачка сигарет в день = 6 000₽/мес. За год — ноутбук.",
    "💡 Энергетик каждый день = 3 000₽/мес = 36 000₽/год.",
    "💡 Кола + энергетик = 5 000₽/мес. Это заметный кусок бюджета.",
    "💡 Если сократить привычки на 30% — через полгода будет подушка.",
    "💡 60к/год на привычки — за 3 года это большое путешествие.",
    "💡 Одна пачка в два дня вместо одной = 3 000₽ экономии/мес.",
]

# Трекинг: не предлагать лимит повторно в одной сессии
_limit_suggested: Set[Tuple[int, str]] = set()

_RU_MONTHS = {
    1: "январь", 2: "февраль", 3: "март", 4: "апрель",
    5: "май", 6: "июнь", 7: "июль", 8: "август",
    9: "сентябрь", 10: "октябрь", 11: "ноябрь", 12: "декабрь",
}


def _parse_user_amount(text: str) -> Optional[int]:
    """Парсит сумму из пользовательского ввода.

    Поддерживает: '20к', '31000', '15 000₽', '20к съем', '15-20к' (среднее), '500р'.
    """
    # Диапазон: "15-20к" → среднее
    m = re.search(r'(\d+)\s*[-–]\s*(\d+)\s*к\b', text, re.IGNORECASE)
    if m:
        try:
            return int((int(m.group(1)) + int(m.group(2))) / 2 * 1000)
        except ValueError:
            pass
    # Число + "к": "20к", "5к"
    m = re.search(r'(\d[\d\s]*(?:[.,]\d+)?)\s*к\b', text, re.IGNORECASE)
    if m:
        raw = m.group(1).replace(" ", "").replace(",", ".")
        try:
            return int(float(raw) * 1000)
        except ValueError:
            return None
    # Обычное число: "31000", "15 000₽", "500р"
    m = re.search(r'(\d[\d\s]*(?:[.,]\d+)?)\s*[₽р]?\b', text)
    if m:
        raw = m.group(1).replace(" ", "").replace(",", ".")
        try:
            return int(float(raw))
        except ValueError:
            return None
    return None


async def _calc_free_remaining(user_id: str = "", tz_offset: int = 3) -> Optional[Tuple[float, int]]:
    """(Свободных, дней до конца платёжного периода) или None.

    #237: раньше бот и Mini App считали ДВЕ РАЗНЫЕ величины под одной
    подписью «Свободных»/«Свободно» — бот (Доход − Фикс − долг − траты) и
    приложение (Σ лимитов − траты по лимит-категориям), оба не вычитали
    реальные 📦 Разовые траты. Теперь оба зовут ОДНУ функцию —
    `core.budget.discretionary_free` — число в боте и в приложении всегда
    совпадает. Сигнатура/возврат этой обёртки не изменились ради 5 вызывающих
    мест (nexus_bot.py, finance.py, tasks.py).
    """
    return await _discretionary_free(user_id, tz_offset)


async def build_budget_message(user_id: str = "", tz_offset: int = 3) -> Optional[str]:
    """Формирует полное сообщение /budget из сохранённых данных. НЕ вызывает Sonnet.

    tz_offset — личный tz пользователя (день периода / остаток / «сегодня» его).
    """
    budget = await _load_budget_data(user_id)
    has_data = budget.get("постоянные") or budget.get("лимиты")
    if not has_data:
        return None

    now = datetime.now(_user_tz(tz_offset))
    payday = await _get_payday(user_id)
    period_start, period_end = _period_bounds(payday, tz_offset=tz_offset)
    today_str = now.strftime("%Y-%m-%d")
    try:
        start_dt = datetime.strptime(period_start, "%Y-%m-%d")
        end_dt = datetime.strptime(period_end, "%Y-%m-%d")
        days_in_period = max(1, (end_dt - start_dt).days)
        day_of_period = max(1, (now.replace(hour=0, minute=0, second=0, microsecond=0) - start_dt).days + 1)
        days_remaining = max(0, (end_dt - now.replace(hour=0, minute=0, second=0, microsecond=0)).days)
    except Exception:
        days_in_period = 30
        day_of_period = now.day
        days_remaining = 30 - now.day
    ru_month = _RU_MONTHS.get(now.month, "")

    # Расходы за период по категориям
    by_expense_cat: Dict[str, float] = {}
    total_expenses = 0
    try:
        expense_records = await _repo.query_records(
            type_="💸 Расход", date_from=period_start, date_to=today_str, page_size=500,
            user_id=user_id,
        )
        for r in expense_records:
            cat = r.category or "💳 Прочее"
            amt = float(r.amount or 0)
            by_expense_cat[cat] = by_expense_cat.get(cat, 0) + amt
            total_expenses += amt
    except Exception:
        pass

    # ── Хелпер: убрать "(🏠 Жильё)" из названия постоянного ──
    _CAT_IN_PARENS = re.compile(r'\s*\([^)]*[🐾🍜🚕🚬💅🏥💻🏠👗💳📚🎲][^)]*\)\s*')

    def _clean_name(name: str) -> str:
        return _CAT_IN_PARENS.sub("", name).strip()

    # ── 🔒 Фикс / 📦 Разовые — параллельные категории лимита (коммит 949fb10) ──
    # Их суммы персистятся как обычные лимит-факты (лимит_фикс / лимит_разовые).
    # НЕ часть дискреционного пула: фикс уже учтён через obligatory_total,
    # разовые — отдельный бакет. Читаем напрямую, already_spent не пересчитываем.
    _all_limits = budget.get("лимиты", [])

    def _limit_tag(l: dict) -> str:
        return ((l.get("name") or "").lower().replace("лимит_", "") + " "
                + _display_limit_name(l.get("name") or "").lower())

    def _is_parallel_limit(l: dict) -> bool:
        # Единый предикат из core.budget (тот же, что budget_day_limit_from_plan).
        return _is_parallel_limit_name(l.get("name") or "")

    one_time_limit = next(
        (float(l.get("amount") or 0) for l in _all_limits if "разов" in _limit_tag(l)), 0.0,
    )

    # ── Формируем сообщение ──
    lines = ["<b>💰 Бюджет на {} (день {}/{})</b>".format(ru_month, day_of_period, days_in_period)]

    # Доходы
    income_items = budget.get("доходы", [])
    income_total = sum(d.get("amount", 0) for d in income_items)
    if income_items:
        lines.append("\n<b>📥 Доход ({:,}₽):</b>".format(int(income_total)))
        for d in income_items:
            lines.append("  <i>{} — {:,}₽</i>".format(d["name"], int(d["amount"])))

    # Постоянные — группируем по категории, чистые имена
    obligatory_items = budget.get("постоянные", [])
    obligatory_total = sum(o["amount"] for o in obligatory_items)
    if obligatory_items:
        lines.append("\n<b>🔒 Постоянные ({:,}₽):</b>".format(int(obligatory_total)))
        # Группировка по категории из скобок
        by_ob_cat: dict[str, list] = {}
        for ob in obligatory_items:
            raw = ob["name"]
            cat_match = _CAT_IN_PARENS.search(raw)
            cat = cat_match.group(0).strip().strip("()").strip() if cat_match else ""
            clean = _clean_name(raw)
            if cat not in by_ob_cat:
                by_ob_cat[cat] = []
            by_ob_cat[cat].append((clean, ob["amount"]))
        for cat, items_list in by_ob_cat.items():
            if cat:
                lines.append("  <b>{}</b>".format(cat))
                for name, amt in items_list:
                    lines.append("    <i>{} — {:,}₽</i>".format(name, int(amt)))
            else:
                for name, amt in items_list:
                    lines.append("  <i>{} — {:,}₽</i>".format(name, int(amt)))
    # Распределяемые = доход − постоянные − разовые (дискреционный пул, от
    # которого compute_limits раздал Продукты/Привычки/… — совпадает с суммой
    # лимитов ниже). Долговые платежи показаны отдельной строкой.
    distributable_shown = int(max(0, income_total - obligatory_total - one_time_limit))
    lines.append("<b>💳 Распределяемые: {:,}₽</b>".format(distributable_shown))

    # Долги — сортировка: сначала с платежами (по убыванию платежа), потом отложенные
    debts = budget.get("долги", [])
    total_debt_payments = 0
    total_debt_amount = sum(d.get("amount", 0) for d in debts)
    if debts:
        debts_sorted = sorted(debts, key=lambda d: (0 if d.get("monthly_payment", 0) > 0 else 1, -d.get("monthly_payment", 0)))
        lines.append("\n<b>📋 Долги ({:,}₽):</b>".format(int(total_debt_amount)))
        for d in debts_sorted:
            mp = d.get("monthly_payment", 0)
            total_debt_payments += mp
            strategy = d.get("strategy", "").strip()
            if mp > 0:
                debt_line = "  <i>{} — {:,}₽ · {:,}₽/мес".format(
                    d["name"], int(d["amount"]), int(mp))
                if strategy:
                    debt_line += " · {}".format(strategy)
                debt_line += "</i>"
                lines.append(debt_line)
            else:
                strat_display = strategy if strategy else "отложен"
                lines.append("  <i>{} — {:,}₽ · {}</i>".format(
                    d["name"], int(d["amount"]), strat_display))
        lines.append("<b>💳 Платежей: {:,}₽/мес</b>".format(int(total_debt_payments)))

    # Лимиты с прогрессом. Дискреционные (Продукты/Привычки/…) — их сумма и есть
    # база для «Потрачено» / «Свободных на день». 🔒 Фикс дублирует секцию
    # Постоянные — в списке не показываем; 📦 Разовые показываем отдельной
    # строкой (уникальная инфа), но в дневной остаток НЕ включаем — это не
    # ежедневные траты.
    limits = budget.get("лимиты", [])

    def _spent_for_limit(l: dict) -> float:
        name_key = l["name"].lower().replace("лимит_", "")
        s = 0.0
        for cat_key, cat_spent in by_expense_cat.items():
            cat_link_key = _cat_link(cat_key)
            if name_key in cat_link_key or cat_link_key in name_key or name_key in cat_key.lower():
                s += cat_spent
        return s

    disc_limits = [l for l in limits if not _is_parallel_limit(l)]
    one_time_rows = [l for l in limits if "разов" in _limit_tag(l)]

    if disc_limits or one_time_rows:
        limits_total = sum(l["amount"] for l in disc_limits)
        lines.append("\n<b>📊 Лимиты · {}:</b>".format(ru_month))
        spent_in_limits = 0.0
        for l in disc_limits + one_time_rows:
            display_name = _display_limit_name(l["name"])
            limit_amt = l["amount"]
            spent = _spent_for_limit(l)
            if l in disc_limits:
                spent_in_limits += spent
            pct = int(spent / limit_amt * 100) if limit_amt else 0
            indicator = "🟢" if pct < 70 else ("🟡" if pct < 90 else "🔴")
            if day_of_period > 1:
                lines.append("  <i>{} — {:,} / {:,}₽ ({}%) {}</i>".format(
                    display_name, int(spent), int(limit_amt), pct, indicator))
            else:
                lines.append("  <i>{} — {:,}₽</i>".format(display_name, int(limit_amt)))

        if day_of_period > 1:
            lines.append("<b>📉 Потрачено: {:,} / {:,}₽</b>".format(int(spent_in_limits), int(limits_total)))
            free_in_limits = limits_total - spent_in_limits
            daily_left = free_in_limits / max(days_remaining, 1)
            lines.append("<b>💳 Свободных: {:,}₽ · {:,}₽/день</b>".format(
                int(max(0, free_in_limits)), int(max(0, daily_left))))
        else:
            lines.append("<b>💳 Итого: {:,}₽</b>".format(int(limits_total)))

    # Цели
    goals = budget.get("цели", [])
    if goals:
        has_active_goals = any(g.get("saving", 0) > 0 for g in goals)
        if has_active_goals:
            lines.append("\n<b>🎯 Цели:</b>")
            for g in goals:
                saving = g.get("saving", 0)
                target = g.get("target", 0)
                if saving > 0:
                    months_to = int(target / saving) if saving else 0
                    lines.append("  <i>{} — {:,}₽ · {:,}₽/мес → ~{} мес</i>".format(
                        g["name"], int(target), int(saving), months_to))
                else:
                    lines.append("  <i>{} — {:,}₽ · после долгов</i>".format(
                        g["name"], int(target)))
        else:
            lines.append("\n<b>🎯 Цели (после закрытия долгов):</b>")
            for g in goals:
                lines.append("  <i>{} — {:,}₽</i>".format(g["name"], int(g.get("target", 0))))

    return "\n".join(lines)


async def _check_budget_limit(category: str, message: Message, user_id: str = "",
                              amount: float = 0, tz_offset: int = 3) -> None:
    """После записи расхода — проверить бюджетный лимит по категории (period-aware).

    tz_offset — личный tz пользователя: границы периода/«сегодня» считаются по
    его дню, не серверному. Дефолт 3 = поведение до фикса.
    """
    logger.info("_check_budget_limit called: category=%s amount=%.0f", category, amount)
    link = _cat_link(category)
    limits = await _get_limits("")
    logger.info("_check_budget_limit: limits=%s link=%r", limits, link)
    # #259: Привычки — свой факт (недельный, см. ниже). «Жизнь»-категории по
    # умолчанию идут на общий агрегат — НО если Кай позже вручную поставит
    # лимит на конкретную (лимит кафе 5000 → своя лимит_кафе), specific_key
    # находит его substring-матчем и он побеждает агрегат: ручной лимит на
    # категорию всегда приоритетнее общего. Фикс/Разовые — та же логика,
    # у них всегда есть свой факт, агрегата не касаются вообще.
    is_habits = category == _CAT_HABITS
    specific_key: Optional[str] = None
    if not is_habits:
        life_agg_key = _cat_link(_CAT_LIFE)
        for key, val in limits.items():
            if key == life_agg_key:
                continue
            if key in link or link in key:
                specific_key = key
                break
    is_life_aggregate = (not is_habits) and (specific_key is None) and (category in _LIFE_BUDGET_CATEGORIES)
    limit_amount: Optional[float] = None
    if is_habits:
        limit_amount = limits.get(_cat_link(_CAT_HABITS))
    elif specific_key:
        limit_amount = limits[specific_key]
    elif is_life_aggregate:
        limit_amount = limits.get(_cat_link(_CAT_LIFE))
    if not limit_amount:
        logger.info("_check_budget_limit: no limit for category=%r, skip", category)
        # Показать остаток свободных даже без лимита
        try:
            result = await _calc_free_remaining(user_id, tz_offset)
            if result:
                free_left, days_rem = result
                daily = free_left / max(days_rem, 1)
                await message.answer(
                    f"💳 Свободных: {free_left:,.0f}₽ · {daily:,.0f}₽/день",
                    parse_mode="HTML",
                )
        except Exception:
            pass
        # Проверить: если категория — постоянный расход, НЕ предлагать лимит
        is_obligatory = False
        try:
            budget = await _load_budget_data(user_id)
            for ob in budget.get("постоянные", []):
                ob_link = _cat_link(ob.get("name", ""))
                if ob_link in link or link in ob_link:
                    is_obligatory = True
                    break
        except Exception:
            pass

        if is_obligatory:
            logger.info("_check_budget_limit: %r is obligatory, skip limit suggestion", category)
            return

        # Предложить установить лимит (1 раз за сессию)
        uid = getattr(message, "from_user", None)
        uid_id = uid.id if uid else 0
        if uid_id and (uid_id, link) not in _limit_suggested:
            _limit_suggested.add((uid_id, link))
            try:
                await message.answer(
                    f"💡 Хочешь поставить лимит на <b>{category}</b>?",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="5 000₽", callback_data=f"setlim_{link}_5000"),
                        InlineKeyboardButton(text="10 000₽", callback_data=f"setlim_{link}_10000"),
                        InlineKeyboardButton(text="15 000₽", callback_data=f"setlim_{link}_15000"),
                    ], [
                        InlineKeyboardButton(text="Другая сумма", callback_data=f"setlim_{link}_custom"),
                        InlineKeyboardButton(text="Не надо", callback_data="setlim_skip"),
                    ]]),
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.debug("limit suggest error: %s", e)
        return

    # #259: Привычки — окно календарная неделя (перерасход виден быстрее, не
    # только под конец месяца). Агрегат «жизнь» считается на СУММУ трат по
    # всем LIFE_BUDGET_CATEGORIES сразу, не по одной только что залогированной.
    # specific_key (Фикс/Разовые/ручной лимит на одну категорию) — как раньше,
    # весь платёжный период, только эта одна категория.
    now = datetime.now(_user_tz(tz_offset))
    today_str = now.strftime("%Y-%m-%d")
    if is_habits:
        window_start = _calendar_week_start_iso(tz_offset)
        bucket_label = "🚬 Привычки (неделя)"
        sum_categories = {_CAT_HABITS}
    elif is_life_aggregate:
        payday = await _get_payday(user_id)
        window_start, _period_end = _period_bounds(payday, tz_offset=tz_offset)
        bucket_label = _CAT_LIFE
        sum_categories = set(_LIFE_BUDGET_CATEGORIES)
    else:
        payday = await _get_payday(user_id)
        window_start, _period_end = _period_bounds(payday, tz_offset=tz_offset)
        bucket_label = category
        sum_categories = {category}
    try:
        records = await _repo.query_records(
            type_="💸 Расход",
            date_from=window_start, date_to=today_str, page_size=500,
            user_id=user_id,
        )
        period_total = sum(float(p.amount or 0) for p in records if p.category in sum_categories)
        logger.info("_check_budget_limit: bucket=%s period_total=%.0f limit=%.0f",
                    bucket_label, period_total, limit_amount)
    except Exception as e:
        logger.error("_check_budget_limit db_query: %s", e, exc_info=True)
        return

    pct = period_total / limit_amount * 100 if limit_amount else 0

    # Indicator by percentage
    if pct < 60:
        indicator = "🟢"
    elif pct < 85:
        indicator = "🟡"
    else:
        indicator = "🔴"

    # Собираем всё в ОДНО сообщение
    parts = []

    if pct >= 100:
        over = period_total - limit_amount
        parts.append(f"🚨 {bucket_label}: <b>{period_total:,.0f} / {limit_amount:,.0f}₽</b> ({pct:.0f}%!) +{over:,.0f}₽ сверх лимита")
        # об этом только сообщаем: подушка меняется лишь явным действием (#510)
    elif pct >= 85:
        parts.append(f"⚠️ {bucket_label}: {period_total:,.0f} / {limit_amount:,.0f}₽ ({pct:.0f}%) {indicator}")
    else:
        parts.append(f"📊 {bucket_label}: {period_total:,.0f} / {limit_amount:,.0f}₽ ({pct:.0f}%) {indicator}")

    # Debt remaining — только если в этом периоде есть хоть один долг с активным
    # платежом. Все долги отложены (monthly_payment=0) → строку не показываем:
    # это чек после траты, а не полный отчёт.
    try:
        budget_data = await _load_budget_data(user_id)
        active_debts = [d for d in budget_data.get("долги", [])
                        if (d.get("monthly_payment") or 0) > 0]
        if active_debts:
            debt_total = sum(d.get("amount", 0) for d in active_debts)
            parts.append(f"📋 Долги: {debt_total:,.0f}₽")
    except Exception:
        pass

    # Free/day
    try:
        result = await _calc_free_remaining(user_id, tz_offset)
        if result:
            free_left, days_rem = result
            daily = free_left / max(days_rem, 1)
            parts.append(f"💳 Свободных: {free_left:,.0f}₽ · {daily:,.0f}₽/день")
    except Exception:
        pass

    # Предупреждения по привычкам
    if "Привычки" in category or "привычки" in category.lower():
        show_warning = random.random() < 0.2
        if pct >= 80:
            show_warning = True
        if show_warning:
            parts.append(random.choice(HABIT_WARNINGS))

    await message.answer("\n".join(parts), parse_mode="HTML")


from nexus.handlers.finance_reports import handle_finance_summary  # noqa: E402,F401


# Pending-записи до уточнения: {{user_id: data}}
# Последняя записанная страница: {{user_id: page_id}}
_last_page_id: dict = {}


def _user_tz(tz_offset: int = 3) -> timezone:
    """timezone для личного часового пояса пользователя. Дефолт 3 = как было."""
    return timezone(timedelta(hours=tz_offset))


def _today(tz_offset: int = 3) -> str:
    return datetime.now(_user_tz(tz_offset)).strftime("%Y-%m-%d")


def _month(tz_offset: int = 3) -> str:
    return datetime.now(_user_tz(tz_offset)).strftime("%Y-%m")


async def _save_finance(data: dict, db_id: str, bot_label: str = "☀️ Nexus",
                        user_id: str = "", uid: int = 0) -> str:
    """Создаёт запись в Notion. Возвращает page_id или None.

    Дата транзакции — по личному tz пользователя (uid); uid=0 → дефолт 3.
    """
    tz_offset = await _get_user_tz(uid) if uid else 3
    page_id = await _repo.create_entry(
        db_id,
        description=data.get("description") or "",
        date=_today(tz_offset),
        amount=float(data["amount"]),
        category=data.get("category", "💳 Прочее"),
        type_=data.get("type_", "💸 Расход"),
        source=data.get("source", "💳 Карта"),
        bot_label=bot_label,
        user_id=user_id,
    )
    if page_id and uid:
        from nexus.handlers.tasks import last_record_set
        last_record_set(uid, "finance", page_id)
    return page_id


# ── Непредвиденный доход: авто-распределение ─────────────────────────────────

from nexus.handlers.finance_windfall import (  # noqa: E402,F401
    _PK_WINDFALL,
    _STALE_BUTTON,
    _asker,
    _offer_to_cushion,
    handle_windfall_income,
    handle_windfall_split_text,
)


# ── Pending «Другая сумма» для лимита: {"cat_link": str} на SQLite ────────────
# #208: раньше жило в памяти + единственный потребитель (handle_finance_
# clarification, @router.message(F.text)) был мёртв из-за порядка роутеров —
# ввод суммы после кнопки «Другая сумма» никуда не шёл. Теперь kv-стор +
# явный gate `handle_finance_pending` в nexus_bot.handle_text.
_PK_LIMIT = "nexus_fin_limit_custom"


async def handle_finance_pending(message: Message, user_id: str = "") -> bool:
    """Gate для nexus_bot.handle_text: ждём ли мы ввод, привязанный к
    финансовому диалогу (сумма кастомного лимита / разбивка крупного дохода)?
    True — сообщение обработано, дальше не роутить."""
    # #208: разбивка крупного дохода после кнопки «⚖️ Разделить»
    if await handle_windfall_split_text(message, user_id):
        return True

    uid = message.from_user.id
    _p = _pkv.get(uid, _PK_LIMIT, ttl=600)
    if not _p:
        return False
    cat_link = _p.get("cat_link", "")
    raw = (message.text or "").strip().replace(" ", "").replace("₽", "")
    low = raw.lower()
    if low in ("отмена", "нет", "cancel", "стоп"):
        _pkv.delete(uid, _PK_LIMIT)
        await message.answer("❌ Отмена.")
        return True
    digits = raw.rstrip("кk")
    if digits.isdigit():
        amount = int(digits) * (1000 if raw[-1:].lower() in ("к", "k") else 1)
        _pkv.delete(uid, _PK_LIMIT)
        await _save_limit_to_memory(cat_link, amount, user_id)
        await message.answer(f"✅ Лимит на {cat_link}: <b>{amount:,}₽/мес</b>", parse_mode="HTML")
        return True
    await message.answer("🤔 Нужно число (в рублях). Или «отмена».")
    return True


@router.callback_query(F.data == "msg_hide")
async def on_msg_hide(call: CallbackQuery) -> None:
    """Кнопка 🙈 Скрыть — удалить сообщение."""
    try:
        await call.message.delete()
    except Exception:
        await call.message.edit_text("🙈")
    await call.answer()


@router.callback_query(F.data.startswith("setlim_"))
async def on_set_limit(call: CallbackQuery, user_id: str = "") -> None:
    """Обработчик кнопок установки лимита."""
    data = call.data  # setlim_{link}_{amount} or setlim_skip or setlim_{link}_custom
    if data == "setlim_skip":
        await call.message.edit_text("👌 Ок, без лимита.")
        await call.answer()
        return

    parts = data.split("_", 2)  # ['setlim', link, amount/custom]
    if len(parts) < 3:
        await call.answer()
        return
    cat_link = parts[1]
    value = parts[2]

    if value == "custom":
        _pkv.save(call.from_user.id, _PK_LIMIT, {"cat_link": cat_link}, ttl=600)
        await call.message.edit_text(
            f"💬 Напиши сумму лимита на <b>{cat_link}</b> (число в рублях):",
            parse_mode="HTML",
        )
        await call.answer()
        return

    # Сохранить лимит
    amount = int(value)
    await _save_limit_to_memory(cat_link, amount, user_id)
    await call.message.edit_text(f"✅ Лимит на {cat_link}: <b>{amount:,}₽/мес</b>")
    await call.answer()


async def _save_limit_to_memory(cat_link: str, amount: int, user_id: str = "") -> None:
    """Сохранить лимит категории в план бюджета (budget_lines, #421)."""
    try:
        await _save_memory_entry(f"лимит_{cat_link}", f"лимит: {cat_link} — {amount}₽/мес", user_id)
    except Exception as e:
        logger.error("_save_limit_to_memory: %s", type(e).__name__)


# ── Budget: Period Helpers ────────────────────────────────────────────────────


async def _get_payday(user_id: str) -> int:
    """Get payday day from Memory (PG). Default 1."""
    try:
        from core.repos.pg_memory_repo import PgMemoryRepo
        mems = await PgMemoryRepo().find_by_exact_key("budget_payday", user_id=user_id)
        stored = mems[0].fact if mems else None
        if stored:
            m = re.search(r"(\d+)", stored)
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return 1


def _period_bounds(payday: int, previous: bool = False, tz_offset: int = 3) -> Tuple[str, str]:
    """Calculate start/end of budget period. If previous=True, return the PREVIOUS period.

    tz_offset — личный часовой пояс пользователя: граница периода (1→1) считается
    по его дню, не серверному. Дефолт 3 = поведение до фикса.
    """
    tz = _user_tz(tz_offset)
    now = datetime.now(tz)
    if now.day >= payday:
        start = now.replace(day=payday, hour=0, minute=0, second=0, microsecond=0)
        if now.month == 12:
            end = datetime(now.year + 1, 1, payday, tzinfo=tz) - timedelta(days=1)
        else:
            end = datetime(now.year, now.month + 1, payday, tzinfo=tz) - timedelta(days=1)
    else:
        if now.month == 1:
            start = datetime(now.year - 1, 12, payday, tzinfo=tz)
        else:
            start = datetime(now.year, now.month - 1, payday, tzinfo=tz)
        end = now.replace(day=payday, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)

    if previous:
        # Shift back one period: end = start - 1 day, start = one month before start
        prev_end = start - timedelta(days=1)
        prev_start_month = start.month - 1 if start.month > 1 else 12
        prev_start_year = start.year if start.month > 1 else start.year - 1
        prev_start = datetime(prev_start_year, prev_start_month, payday, tzinfo=tz)
        return prev_start.strftime("%Y-%m-%d"), prev_end.strftime("%Y-%m-%d")

    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


# ── Budget: Debt/Goal/Limit Helpers ──────────────────────────────────────────


from nexus.handlers.finance_money import (  # noqa: E402,F401
    _first_burning_debt_name,
    _nearest_goal,
    _partial_debt_payment,
    expense_from_task_note,
    handle_cushion_command,
    handle_debt_command,
    handle_goal_command,
    handle_limit_override,
    handle_one_time_expense,
    handle_they_owe_command,
)


# ── Budget Setup: One-Shot Free-Form ─────────────────────────────────────────

# ── Budget Setup State ───────────────────────────────────────────────────────

from nexus.handlers.finance_budget_setup import (  # noqa: E402,F401
    BUDGET_SONNET_SYSTEM,
    _BUDGET_PARSE_PROMPT_LEGACY,
    _BUDGET_VARIABLE_CATS,
    _budget_del,
    _budget_get,
    _budget_set,
    _build_sonnet_input,
    _is_other_domain_command,
    _period_spending,
    handle_budget_setup_text,
    start_budget_analysis,
)


# ── Sonnet Analysis ──────────────────────────────────────────────────────────

# ── Детерминированное распределение лимитов поверх разбора Sonnet ────────────
#
# Sonnet (Фаза 1) отдаёт только разбор: доходы, фикс, разовые, долги, цели.
# Все цифры лимитов считает compute_limits() здесь. Тяжёлый месяц → два вызова
# с разным total_debt_payment (вариант А — полный платёж, вариант Б —
# уменьшенный). Фаза 2 (Sonnet) пишет текст вокруг готовых чисел.

# free_after_debts ниже этого порога — priority-категории (кафе/бьюти/…) уже = 0,
# подушка не резервируется, продукты/привычки делят пополам → показываем плашку
# «жёстко». Порог = единая константа core.budget.BUDGET_TIGHT_THRESHOLD
# (_PRIORITY_FLOOR 23000 + IRON_TOTAL 2500 = 25500). НЕ хардкодить число здесь.
BUDGET_TIGHT_WARN = BUDGET_TIGHT_THRESHOLD

_BUDGET_NARRATION_FIELDS = ("summary", "habit_strategy", "relief_timeline")

BUDGET_PHASE2_SYSTEM = (
    "Ты финансовый аналитик. Пользователь — Кай, женщина с СДВГ. Женский род, "
    "тёплый тон без менторства.\n"
    "Тебе дают ГОТОВЫЙ финансовый план: лимиты по категориям уже посчитаны кодом, "
    "менять их НЕЛЬЗЯ, свои цифры не называть. Задача — короткие текстовые "
    "пояснения ВОКРУГ готовых цифр. Kent = сигареты (не имя).\n\n"
    "Верни ТОЛЬКО JSON:\n"
    '{"summary": "1 фраза ≤15 слов — суть месяца",\n'
    ' "habit_strategy": "≤15 слов — как удержать привычки в лимит (блок сигарет '
    "заранее, кола→вода, 1 энергетик вместо 2), или '' если лимит привычек комфортный\",\n"
    ' "relief_timeline": "когда станет легче / закроются долги, или \'\'",\n'
    ' "variant_a": null or {"adhd_survival_plan": "конкретный план как пережить '
    'месяц", "warning": "СДВГ-риск или null"},\n'
    ' "variant_b": null or {"creditor_script": "1 фраза что сказать кредитору"}}\n'
    "План без вариантов → variant_a/variant_b = null."
)


def _dedup_queued_debts(debts_monthly: list, queued: list) -> list:
    """Убрать из queued_debts долги, которые уже есть в debts_monthly (по имени).

    Защита от Sonnet, который иногда кладёт один долг в оба массива. Раз он попал
    в debts_monthly — там платёж ненулевой, эту версию и оставляем.
    """
    monthly_names = {str(d.get("name", "")).strip().lower()
                     for d in (debts_monthly or []) if d.get("name")}
    return [q for q in (queued or [])
            if str(q.get("name", "")).strip().lower() not in monthly_names]


def _plan_distributable(plan: dict) -> float:
    """Распределяемые = доход − фикс − already_spent + savings_from_last_period.

    Детерминированно из полей разбора; совпадает с числом в _format_plan.
    """
    income_total = float(plan.get("income_total", 0) or 0)
    fixed_total = float(plan.get("fixed_total", 0)
                        or sum(f.get("amount", 0) for f in plan.get("fixed", [])))
    already_spent = float(plan.get("already_spent", 0) or 0)
    last_savings = float(plan.get("savings_from_last_period", 0) or 0)
    base = (income_total - fixed_total) if income_total > 0 else float(plan.get("distributable", 0) or 0)
    return max(0.0, base - already_spent + last_savings)


def _limits_fields(distributable: float, debt_payment: float,
                   income_total: float = 0.0) -> dict:
    """compute_limits → поля плана: limits[], limits_total, impulse_budget,
    cushion_contribution (20% дохода в комфортный месяц, 0 в тяжёлый).

    #259: девять категорий compute_limits() схлопнуты в две — 🏠 Бюджет на
    жизнь (сумма всех дискреционных, включая бывший 🎲 Импульсивный резерв —
    он больше не отдельная строка, impulse_budget теперь всегда 0) и
    🚬 Привычки (единственная с реальным enforcement, в НЕДЕЛЮ, не в месяц —
    _HABITS_WEEKLY_DIVISOR). compute_limits() сама не меняется — агрегация
    поверх её результата, см. core.budget.split_life_and_habits."""
    res = _compute_limits(distributable, debt_payment, income_total)
    split = _split_life_and_habits(res["limits"])
    split[_CAT_HABITS] = int(round(split[_CAT_HABITS] / _HABITS_WEEKLY_DIVISOR))
    items = [{"category": cat, "amount": amt, "change": "new"}
             for cat, amt in split.items()]
    return {
        "limits": items,
        "limits_total": sum(i["amount"] for i in items),
        "impulse_budget": 0,
        "cushion_contribution": int(res["cushion_contribution"]),
    }


def _apply_computed_limits(plan: dict) -> None:
    """Заменить всю арифметику лимитов детерминированным compute_limits().

    Sonnet цифры лимитов НЕ отдаёт — только разбор. Здесь: выбрать первый горящий
    долг (по распарсенному дедлайну), решить тяжёлый ли месяц, посчитать лимиты
    (для тяжёлого — дважды, вариант А/Б).
    """
    distributable = _plan_distributable(plan)
    income_total = float(plan.get("income_total", 0) or 0)

    debts_monthly = list(plan.get("debts_monthly") or [])
    plan["queued_debts"] = _dedup_queued_debts(debts_monthly, plan.get("queued_debts"))
    all_debts = debts_monthly + list(plan["queued_debts"])
    total_debt_payment = _pick_debt_payment(all_debts)
    free_after = distributable - total_debt_payment
    plan["debts_monthly_total"] = int(round(total_debt_payment))
    plan["free_after_debts"] = int(round(free_after))

    # Тяжёлый месяц ⟺ месяц НЕ комфортный по той же границе, что compute_limits()
    # (free_after − IRON_TOTAL < _PRIORITY_FLOOR), И есть реальный платёж по долгу,
    # который варианту Б есть смысл уменьшать. Порог — единая BUDGET_TIGHT_THRESHOLD.
    is_tight = free_after < BUDGET_TIGHT_THRESHOLD and total_debt_payment > 0
    if is_tight:
        pay_b = plan.get("variant_b_debt_payment")
        try:
            pay_b = float(pay_b) if pay_b is not None else total_debt_payment
        except (TypeError, ValueError):
            pay_b = total_debt_payment
        pay_b = max(0.0, min(pay_b, total_debt_payment))

        plan["is_tight_month"] = True
        va = {"label": "Платить по плану",
              "debt_payment": int(round(total_debt_payment)),
              "remaining": int(round(distributable - total_debt_payment)),
              "savings": {"amount": 0, "note": ""}}
        va.update(_limits_fields(distributable, total_debt_payment, income_total))
        vb = {"label": "Пересмотреть стратегию",
              "debt_payment": int(round(pay_b)),
              "remaining": int(round(distributable - pay_b)),
              "savings": {"amount": 0, "note": ""}}
        vb.update(_limits_fields(distributable, pay_b, income_total))
        plan["variant_a"] = va
        plan["variant_b"] = vb
        plan["limits"] = None
        plan["limits_total"] = None
        plan["impulse_budget"] = None
        plan["savings"] = None
        # На верхнем уровне — взнос выбранного «по умолчанию» варианта А
        # (полная выплата долга). _format_plan покажет ветку по is_tight_month.
        plan["cushion_contribution"] = va["cushion_contribution"]
    else:
        plan["is_tight_month"] = False
        plan["variant_a"] = None
        plan["variant_b"] = None
        plan.update(_limits_fields(distributable, total_debt_payment, income_total))
        plan.setdefault("savings", {"amount": 0, "note": ""})


def _merge_budget_narration(plan: dict, narr: dict) -> None:
    """Слить текстовые поля Фазы 2 в план, не трогая цифры."""
    for f in _BUDGET_NARRATION_FIELDS:
        val = narr.get(f)
        if isinstance(val, str) and val.strip():
            plan[f] = val.strip()
    for vk in ("variant_a", "variant_b"):
        src = narr.get(vk)
        tgt = plan.get(vk)
        if isinstance(src, dict) and isinstance(tgt, dict):
            for key in ("adhd_survival_plan", "warning", "creditor_script", "relief"):
                v = src.get(key)
                if isinstance(v, str) and v.strip():
                    tgt[key] = v.strip()


async def _budget_phase2_narration(plan: dict) -> None:
    """Фаза 2: Sonnet пишет текст вокруг уже посчитанных лимитов. Мягкий фейл."""
    from core.config import config as _cfg
    try:
        raw = await ask_claude(
            json.dumps(plan, ensure_ascii=False), system=BUDGET_PHASE2_SYSTEM,
            role="analysis", max_tokens=1500, temperature=0,
        )
        if not raw or not raw.strip():
            return
        m = re.search(r'\{[\s\S]*\}', raw)
        narr = json.loads(m.group(0) if m else raw)
        if isinstance(narr, dict):
            _merge_budget_narration(plan, narr)
    except Exception as e:
        logger.warning("budget phase 2 narration failed: %s", e)


async def _run_budget_analysis(message: Message, uid: int) -> None:
    """Собрать буфер, отправить Sonnet, показать план."""
    state = _budget_get(uid) or {}
    all_text = "\n".join(state.get("buf", []))
    notion_uid = state.get("notion_uid", "")
    tz_offset = await _get_user_tz(uid)

    # Удалить старое сообщение-инструкцию и отправить "считаю" НИЖЕ чата
    old_msg_id = state.get("msg_id", 0)
    if old_msg_id:
        try:
            await message.bot.delete_message(message.chat.id, old_msg_id)
        except Exception:
            pass

    loading = await message.answer(
        "🔍 <b>Анализирую бюджет...</b>\nSonnet считает оптимальный план.",
        parse_mode="HTML",
    )
    state["msg_id"] = loading.message_id
    _budget_set(uid, state)

    # Decide: use new BUDGET_SONNET_SYSTEM with full context, or legacy prompt for setup flow
    budget_data = await _load_budget_data(notion_uid)
    has_existing_data = any(budget_data.get(k) for k in budget_data)

    plan = None
    raw = ""
    try:
        from core.config import config as _cfg
        if has_existing_data:
            # Use new Sonnet system with full context from Memory + finance DB
            sonnet_input = await _build_sonnet_input(uid, notion_uid)
            raw = await ask_claude(sonnet_input, system=BUDGET_SONNET_SYSTEM, role="analysis", max_tokens=4096, temperature=0)
        else:
            # Legacy: setup flow with user messages only.
            # already_spent/savings_from_last_period — тот же класс данных, что и
            # в полном промпте (Шаг 1.5/1.6, BUDGET_SONNET_SYSTEM), через общий
            # _period_spending() — чтобы это не разъехалось между промптами
            # (как разъехался порог 18500/15500, см. #191-класс дрейфа).
            # Лимиты Sonnet выбирает ТОЛЬКО из бюджетных переменных категорий
            # (8 шт.), не из всех 19 общих Финансов — иначе в план утекали
            # 🔮 Практика / 🕯️ Расходники (Аркана) и 💰 Зарплата / 💼 Фриланс.
            budget_cats_str = ", ".join(_BUDGET_VARIABLE_CATS)
            current_date = datetime.now(_user_tz(tz_offset)).strftime("%d.%m.%Y")
            try:
                spending_by_cat_legacy, _ = await _period_spending(tz_offset, notion_uid)
                already_spent_legacy = sum(spending_by_cat_legacy.values())
            except Exception as e:
                logger.warning("legacy budget prompt: already_spent lookup failed: %s", e)
                already_spent_legacy = 0
            savings_legacy = state.get("savings_from_last_period", 0) or 0
            prompt = _BUDGET_PARSE_PROMPT_LEGACY.format(
                all_messages=all_text, budget_limit_categories=budget_cats_str,
                current_date=current_date,
                already_spent=int(already_spent_legacy), savings_from_last_period=int(savings_legacy),
            )
            raw = await ask_claude(prompt, role="analysis", max_tokens=4096, temperature=0)

        if not raw or not raw.strip():
            raise ValueError("Empty response from Sonnet")
        raw = raw.strip()
        logger.info("Sonnet budget raw response length: %d chars", len(raw))
        # Извлечь JSON
        json_match = re.search(r'\{[\s\S]*\}', raw)
        if json_match:
            raw = json_match.group(0)
        plan = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Sonnet budget JSON parse failed: %s\nRaw (first 300): %s", e, raw[:300])
        try:
            fixed = raw.rstrip()
            open_braces = fixed.count("{") - fixed.count("}")
            open_brackets = fixed.count("[") - fixed.count("]")
            if open_braces > 0 or open_brackets > 0:
                fixed = fixed.rstrip(",\n ")
                fixed += "]" * max(0, open_brackets) + "}" * max(0, open_braces)
                plan = json.loads(fixed)
                logger.info("Sonnet budget JSON fixed by closing brackets")
        except Exception:
            pass
    except Exception as e:
        logger.error("Sonnet budget analysis failed: %s", e)

    if plan is None:
        await loading.edit_text(
            "⚠️ Не удалось получить анализ. Попробуй ещё раз.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔄 Попробовать снова", callback_data="bsetup_recalc"),
            ]]),
        )
        return

    # ── Детерминированная арифметика лимитов (Фаза 1 → код) + текст (Фаза 2) ──
    try:
        _apply_computed_limits(plan)
    except Exception:
        logger.error("_apply_computed_limits failed", exc_info=True)
    plan["cushion"] = budget_data.get("подушка")  # отдельный трекер, для _format_plan
    await _budget_phase2_narration(plan)

    state["plan"] = plan
    state["state"] = "has_plan"
    _budget_set(uid, state)

    # Показать план + кнопки выбора приоритетной цели (если есть)
    plan_text = _format_plan(plan)

    is_tight = plan.get("is_tight_month", False) and plan.get("variant_a") and plan.get("variant_b")
    free_after = plan.get("free_after_debts", 0)

    # Дефицит / мало — предупреждение, но ВСЕГДА показываем план + кнопки
    if free_after < 0:
        plan_text += "\n\n⚠️ <b>После платежей дефицит {:,}₽.</b>\n".format(abs(free_after))
        plan_text += "Можно пересмотреть стратегию долгов."
    elif 0 < free_after < BUDGET_TIGHT_WARN and not is_tight:
        plan_text += "\n\n⚠️ <b>После платежей остаётся {:,}₽ — жёстко.</b>".format(free_after)

    if is_tight:
        # Тяжёлый месяц → ВСЕГДА оба варианта, Кай сама решит
        buttons = [[
            InlineKeyboardButton(text="🅰️ Вариант А", callback_data="bsetup_variant_a"),
            InlineKeyboardButton(text="🅱️ Вариант Б", callback_data="bsetup_variant_b"),
        ], [
            InlineKeyboardButton(text="📋 Изменить стратегию", callback_data="bsetup_change_strategy"),
            InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
        ], [
            InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
        ]]
    else:
        # Нормальный месяц → стандартные кнопки
        buttons = [[
            InlineKeyboardButton(text="✅ Принять", callback_data="bsetup_accept"),
            InlineKeyboardButton(text="✏️ Изменить", callback_data="bsetup_adjust"),
            InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
        ], [
            InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
        ]]

    try:
        await loading.edit_text(
            plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except Exception:
        try:
            await message.bot.delete_message(message.chat.id, loading.message_id)
        except Exception:
            pass
        # План Sonnet может превысить 4096 (оба варианта + survival-планы) —
        # edit_text не режется, поэтому в fallback шлём чанками. Кнопки —
        # на последнее сообщение, его id и трекаем для последующих правок.
        sent = await send_long(
            message, plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
        state["msg_id"] = sent.message_id
        _budget_set(uid, state)


def _format_limits_block(limits: list, limits_total: int = 0) -> list:
    """Format limits into lines."""
    lines = []
    if not limits:
        return lines
    total = limits_total or sum(l.get("amount", 0) for l in limits)
    lines.append("<b>📊 Лимиты: {:,}₽</b>".format(total))
    # change="new" (первый расчёт) — это не new information для пользователя,
    # суффикс не пишем. Реальный пересчёт: increased→выросла, decreased→снизилась.
    _change_ru = {"increased": "выросла", "decreased": "снизилась"}
    for l in limits:
        raw_change = str(l.get("change") or "").strip().lower()
        change_ru = _change_ru.get(raw_change, "")
        change = " ({})".format(change_ru) if change_ru else ""
        amt = l.get("amount", 0)
        manual = " 🔒" if l.get("manual") else ""
        lines.append("  {} — {:,}₽{}{}".format(l.get("category", "?"), amt, change, manual))
    return lines


def _format_variant(v: dict, label: str) -> list:
    """Format a single variant (A or B) block."""
    lines = []
    lines.append("\n━━━ {} ━━━".format(label))
    remaining = v.get("remaining", 0)
    debt_pay = v.get("debt_payment", 0)
    if debt_pay:
        lines.append("📋 Платёж: {:,}₽ → остаётся {:,}₽".format(debt_pay, remaining))
    # Limits
    limits = v.get("limits", [])
    if limits:
        lines.append("")
        lines.extend(_format_limits_block(limits, v.get("limits_total", 0)))
    # Impulse
    impulse = v.get("impulse_budget", 0)
    if impulse:
        lines.append("\n🎲 Импульсивный: {:,}₽".format(impulse))
    # Savings
    savings = v.get("savings", {})
    if savings and savings.get("amount", 0) > 0:
        lines.append("💰 Подушка: {:,}₽/мес".format(savings["amount"]))
    # Warning (ADHD risk)
    if v.get("warning"):
        lines.append("\n⚠️ <b>{}</b>".format(v["warning"]))
    # ADHD survival plan
    if v.get("adhd_survival_plan"):
        lines.append("\n📋 <b>План как пережить месяц:</b>")
        lines.append("<i>{}</i>".format(v["adhd_survival_plan"]))
    # Creditor script
    if v.get("creditor_script"):
        lines.append("\n💬 <i>Сказать кредитору: «{}»</i>".format(v["creditor_script"]))
    # Relief
    if v.get("relief"):
        lines.append("\n📅 <i>{}</i>".format(v["relief"]))
    return lines


def _format_plan(plan: dict) -> str:
    """Форматирует Sonnet-план в красивое сообщение."""
    lines = ["<b>💰 Финансовый план</b>"]

    # Порядок блоков = естественный порядок чтения: доход → что уже съедено →
    # фикс → распределяемые → долги → лимиты → цели.

    # Доход
    income_total = plan.get("income_total", 0)
    if income_total:
        lines.append("\n<b>📥 Доход: {:,}₽</b>".format(income_total))
        for i in plan.get("income", []):
            lines.append("  {} — {:,}₽".format(i.get("source", "?"), i.get("amount", 0)))

    # Вычтено из распределяемых: реальные finance-траты периода + разовые
    # обязательства из этого дампа. already_spent, который вернула модель,
    # ВКЛЮЧАЕТ one_time_total (см. Шаг 1.5) — «реальные траты» = остаток.
    already_spent = plan.get("already_spent", 0) or 0
    one_time = plan.get("one_time", []) or []
    ot_total = int(plan.get("one_time_total")
                   or sum(float(o.get("amount", 0) or 0) for o in one_time))
    real_spent = int(max(0, already_spent - ot_total))

    def _one_time_lines() -> None:
        for ot in one_time:
            lines.append("  {} {} — {:,}₽".format(
                ot.get("category", "?"), ot.get("name", "?"), int(ot.get("amount", 0) or 0)))

    if real_spent > 0 and ot_total > 0:
        lines.append("\n📤 Уже потрачено (реальные траты): {:,}₽".format(real_spent))
        lines.append("📤 Разовые из этого плана: {:,}₽".format(ot_total))
        _one_time_lines()
    elif real_spent > 0:
        lines.append("\n📤 Уже потрачено (реальные траты): {:,}₽".format(real_spent))
    elif ot_total > 0:
        lines.append("\n📤 Разовые в этом периоде: {:,}₽".format(ot_total))
        _one_time_lines()

    last_savings = plan.get("savings_from_last_period", 0) or 0
    if last_savings > 0:
        lines.append("\n🛡️ Экономия с прошлого периода: +{:,}₽".format(last_savings))

    # Фикс
    fixed = plan.get("fixed", [])
    if fixed:
        fixed_total = plan.get("fixed_total", sum(f.get("amount", 0) for f in fixed))
        lines.append("\n<b>🔒 Фикс: {:,}₽</b>".format(fixed_total))
        for f in fixed:
            cat_emoji = f.get("category", "").split()[0] if f.get("category") else "📌"
            lines.append("  {} {} — {:,}₽".format(cat_emoji, f.get("name", "?"), f.get("amount", 0)))

    # Распределяемые = Доход - Фикс - already_spent + savings_from_last_period
    # (совпадает с базой лимитов/долгов ниже)
    income_total = plan.get("income_total", 0)
    fixed_total = plan.get("fixed_total", sum(f.get("amount", 0) for f in plan.get("fixed", [])))
    distributable = income_total - fixed_total if income_total > 0 else plan.get("distributable", 0)
    if distributable < 0:
        lines.append("\n⚠️ <b>Постоянные расходы ({:,}₽) превышают доход ({:,}₽). Проверь данные.</b>".format(
            fixed_total, income_total))
        return "\n".join(lines)
    distributable -= already_spent
    distributable += last_savings
    if distributable > 0:
        lines.append("\n💳 Распределяемые: <b>{:,}₽</b>".format(distributable))

    # Долги — все с пометкой стратегии
    debts_monthly = plan.get("debts_monthly", plan.get("debts", []))
    # Защита: Sonnet иногда кладёт долг и в debts_monthly, и в queued — показать один раз
    queued = _dedup_queued_debts(debts_monthly, plan.get("queued_debts", []))
    all_debts = debts_monthly + queued
    total_monthly_payments = 0
    if all_debts:
        lines.append("\n<b>📋 Долги:</b>")
        for d in debts_monthly:
            mon = d.get("monthly", 0)
            total_monthly_payments += mon
            strategy = d.get("strategy", "")
            strat_part = " ({})".format(strategy) if strategy else ""
            lines.append("  {} — {:,}₽ · платёж {:,}₽/мес{}".format(
                d.get("name", "?"), d.get("total", d.get("amount", 0)), mon, strat_part))
        for q in queued:
            strategy = q.get("strategy", "отложен")
            lines.append("  {} — {:,}₽ · {}".format(
                q.get("name", "?"), q.get("total", 0), strategy))
        if total_monthly_payments > 0:
            lines.append("💳 Всего платежей: <b>{:,}₽/мес</b>".format(total_monthly_payments))

    # Подушка — отдельный трекер (не цель). Секция после Долгов, до Целей.
    cushion = plan.get("cushion") or {}
    c_balance = cushion.get("balance", 0) or 0
    c_target = cushion.get("target") or 0
    cushion_contrib = int(plan.get("cushion_contribution", 0) or 0)
    plan_is_tight = plan.get("is_tight_month", False)
    if c_balance > 0 or c_target > 0:
        if c_target > 0:
            pct = int(round(100 * c_balance / c_target)) if c_target else 0
            lines.append("\n<b>🛡️ Подушка: {:,.0f}₽ / {:,.0f}₽ ({}%)</b>".format(
                c_balance, c_target, pct))
        else:
            lines.append("\n<b>🛡️ Подушка: {:,.0f}₽</b>".format(c_balance))
    # Динамический взнос этого периода
    if cushion_contrib > 0:
        lines.append("🛡️ Подушка: +{:,}₽ ({:.0%} дохода, комфортный месяц)".format(
            cushion_contrib, _CUSHION_RATE))
    elif plan_is_tight:
        lines.append("🛡️ Подушка: 0₽ в этом периоде — тяжёлый месяц, остаток пойдёт по факту")

    # ── ТЯЖЁЛЫЙ МЕСЯЦ: два варианта ──
    is_tight = plan.get("is_tight_month", False)
    variant_a = plan.get("variant_a")
    variant_b = plan.get("variant_b")

    if is_tight and variant_a and variant_b:
        free = plan.get("free_after_debts", 0)
        lines.append("\n⚠️ <b>После платежей остаётся {:,}₽ — тяжёлый месяц. Два варианта:</b>".format(
            max(free, 0)))
    else:
        # Свободные после долгов — только для нормального месяца
        free = plan.get("free_after_debts")
        if free is not None and free > 0:
            lines.append("\n💳 Свободных после долгов: <b>{:,}₽</b>".format(free))

    if is_tight and variant_a and variant_b:
        # ВСЕГДА показывать оба варианта — Кай сама решит
        remaining_a = variant_a.get("remaining", 0)
        if remaining_a < BUDGET_TIGHT_WARN:
            lines.extend(_format_variant(variant_a, "Вариант А: {} ⚠️ жёстко".format(
                variant_a.get("label", "Платить по плану"))))
            lines.append("\n⚠️ <i>Остаётся {:,}₽ — жёстко, но реально если готова.</i>".format(
                max(remaining_a, 0)))
        else:
            lines.extend(_format_variant(variant_a, "Вариант А: {}".format(
                variant_a.get("label", "Платить по плану"))))
        lines.extend(_format_variant(variant_b, "Вариант Б: {}".format(
            variant_b.get("label", "Рассрочка"))))
    else:
        # ── НОРМАЛЬНЫЙ МЕСЯЦ: один план ──
        # Подушка
        savings = plan.get("savings") or {}
        if savings and savings.get("amount", 0) > 0:
            lines.append("\n💰 Подушка: <b>{:,}₽/мес</b>".format(savings["amount"]))
            if savings.get("note"):
                lines.append("  <i>{}</i>".format(savings["note"]))

        # Лимиты
        limits = plan.get("limits", [])
        if limits:
            lines.append("")
            lines.extend(_format_limits_block(limits, plan.get("limits_total", 0)))

        # Импульсивный
        impulse = plan.get("impulse_budget", 0)
        if impulse:
            lines.append("\n<b>🎲 Импульсивный: {:,}₽</b>".format(impulse))
            lines.append("  <i>Резерв на превышения лимитов</i>")

    # Цели (всегда)
    goals = plan.get("goals", [])
    if goals:
        lines.append("\n<b>🎯 Цели:</b>")
        for g in goals:
            monthly = g.get("monthly", 0)
            total = g.get("total", 0)
            if monthly and monthly > 0:
                months = g.get("months", 0)
                time_str = " → {} мес".format(months) if months else ""
                lines.append("  {} — {:,}₽/мес{}".format(g.get("name", "?"), monthly, time_str))
            else:
                starts = g.get("starts_after", g.get("note", ""))
                if starts:
                    # Sonnet иногда всё равно пишет "после X" — не дублируем слово.
                    starts_str = str(starts).strip()
                    if starts_str.lower().startswith("после"):
                        lines.append("  {} — {:,}₽ · {}".format(g.get("name", "?"), total, starts_str))
                    else:
                        lines.append("  {} — {:,}₽ · после {}".format(g.get("name", "?"), total, starts_str))
                else:
                    lines.append("  {} — {:,}₽ · после закрытия долгов".format(g.get("name", "?"), total))

    # Timeline
    if plan.get("relief_timeline"):
        lines.append("\n📅 <i>{}</i>".format(plan["relief_timeline"]))

    # Summary + habits
    if plan.get("summary"):
        lines.append("\n💡 <i>{}</i>".format(plan["summary"]))
    if plan.get("habit_strategy"):
        lines.append("🚬 <i>{}</i>".format(plan["habit_strategy"]))

    return "\n".join(lines)


# ── Adjust mode ──────────────────────────────────────────────────────────────

async def _handle_adjust_text(message: Message, uid: int) -> bool:
    """Обработка текста в режиме корректировки. Добавляет в буфер."""
    text = (message.text or "").strip()
    if not text:
        return False

    # Добавить корректировку в буфер
    state = _budget_get(uid) or {}
    buf = state.get("buf", [])
    buf.append("КОРРЕКТИРОВКА: " + text)
    state["buf"] = buf
    _budget_set(uid, state)

    try:
        await message.react([{"type": "emoji", "emoji": "✍️"}])
    except Exception:
        pass

    # Убрать флаг — ждём нажатия "Пересчитать"
    return True


# ── Save Plan: чеклист-задачи «Оплатить Фикс/Разовые» ────────────────────────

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
    today_local = datetime.now(_user_tz(tz_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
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
    existing_limits = await _get_limits("")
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
        payday = await _get_payday(notion_uid)
        period_start, period_end = _period_bounds(payday, tz_offset=tz_offset)
        period_start_dt = datetime.strptime(period_start, "%Y-%m-%d")
        month_label = "{} {}".format(
            _RU_MONTHS.get(period_start_dt.month, str(period_start_dt.month)),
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
    budget_msg = await build_budget_message(notion_uid, tz_offset)
    result_text = "✅ <b>План на {} принят и сохранён!</b>\n\n{}".format(
        _RU_MONTHS.get(datetime.now(_user_tz(tz_offset)).month, "месяц"),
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
    payday = await _get_payday(user_id)
    period_start_str, period_end_str = _period_bounds(payday, previous=True, tz_offset=tz_offset)

    # Get spending for that period
    records = await _repo.query_records(
        type_="💸 Расход", date_from=period_start_str, date_to=period_end_str, page_size=500,
        user_id=user_id,
    )

    # Format review
    start_date = datetime.strptime(period_start_str, "%Y-%m-%d")
    month_name = _RU_MONTHS.get(start_date.month, str(start_date.month))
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
    limits = await _get_limits("")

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
