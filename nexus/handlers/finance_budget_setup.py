"""The budget setup: the free-form questions, the state between them, the buttons.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

import sqlite3 as _sqlite3
import time as _time
import json
import os
import re
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from core.budget import LIMIT_FACT_RE as _LIMIT_FACT_RE, load_budget_data as _load_budget_data
from core.claude_client import ask_claude
from core.location import get_user_tz as _get_user_tz
from core.repos.finance_repo import _repo
from core.utils import message_as_actor
from datetime import datetime
from typing import Dict, Optional, Tuple
from nexus.handlers import finance

router = finance.router
logger = finance.logger
MOSCOW_TZ = finance.MOSCOW_TZ


_BUDGET_VARIABLE_CATS = [
    "🚬 Привычки", "💅 Бьюти", "🚕 Транспорт", "🍜 Продукты",
    "🍱 Кафе/Доставка", "🏥 Здоровье", "👗 Гардероб", "📚 Хобби/Учеба",
]

# #191: SQLite должна жить в /app/data (volume nexus_sqlite_data), иначе файл
# в корне /app теряется при каждом пересоздании контейнера — как стрики/ru_calendar.
_BUDGET_DB = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "pending_budget.db"
)
_BUDGET_TTL = 3600           # 60 min — для setup-стадии (collecting/adjusting)
_BUDGET_HAS_PLAN_TTL = 900   # 15 min — для has_plan (Кай должна явно закрыть кнопкой)


def _bdb() -> _sqlite3.Connection:
    os.makedirs(os.path.dirname(_BUDGET_DB), exist_ok=True)
    con = _sqlite3.connect(_BUDGET_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS budget_pending "
        "(uid INTEGER PRIMARY KEY, data TEXT, ts REAL)"
    )
    con.commit()
    return con


def _budget_set(uid: int, data: dict) -> None:
    with _bdb() as con:
        con.execute(
            "INSERT OR REPLACE INTO budget_pending (uid, data, ts) VALUES (?,?,?)",
            (uid, json.dumps(data, ensure_ascii=False), _time.time()),
        )


def _budget_get(uid: int) -> Optional[dict]:
    with _bdb() as con:
        row = con.execute(
            "SELECT data, ts FROM budget_pending WHERE uid=?", (uid,)
        ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row[0])
    except Exception:
        _budget_del(uid)
        return None
    age = _time.time() - row[1]
    # v1.2.2: has_plan живёт всего 15 мин. Дольше — Кай уже забыла что есть
    # «висящий план», и любое следующее сообщение (купи молоко / задача /
    # заметка) перехватывается как «корректировка». Sticky state ломает UX.
    ttl = _BUDGET_HAS_PLAN_TTL if data.get("plan") else _BUDGET_TTL
    if age > ttl:
        _budget_del(uid)
        return None
    return data


def _budget_del(uid: int) -> None:
    with _bdb() as con:
        con.execute("DELETE FROM budget_pending WHERE uid=?", (uid,))


# ── v1.2.2: bypass guard для перехватчика бюджета ────────────────────────────

def _is_other_domain_command(text: str) -> bool:
    """True если текст — явная команда списков/задач/заметок/памяти.

    Используется в handle_budget_setup_text перед тем как считать сообщение
    «корректировкой плана». Без этого guard любая команда вида «добавь в X:»
    или «купи Y» во время has_plan переписывала Sonnet-план вместо того
    чтобы дойти до classify().
    """
    if not text:
        return False
    # Локальный импорт чтобы избежать циклов с core.classifier.
    from core.list_classifier import _LIST_BUY_RE, _LIST_DONE_RE, _LIST_SUM_RE

    raw = text.strip()
    if not raw:
        return False

    # Списки — pre-filter regex'ы уже учитывают форму «добавь в [группа]:»
    # и «купила X 89р», и «сумма Apple-стек».
    if _LIST_BUY_RE.search(raw):
        return True
    if _LIST_DONE_RE.search(raw):
        return True
    if _LIST_SUM_RE.match(raw):
        return True

    low = raw.lower()
    # Задачи — явные триггеры (классификатор всё равно проверит, нам тут
    # нужно лишь не перехватить). «задач…» покрывает «задача/задачу/задачи»,
    # «напомина…» — «напоминай/напоминалку/напоминание» (issue #90).
    if low.startswith(("добавь задач", "поставь задач", "создай задач", "задач")):
        return True
    if low.startswith(("напомни", "напомина")):
        return True
    # Заметки
    if low.startswith(("заметка", "запиши", "добавь заметк")):
        return True
    # Память
    if low.startswith(("запомни", "помни ", "забудь")):
        return True

    return False

BUDGET_SONNET_SYSTEM = (
    "Ты финансовый аналитик. Пользователь — Кай, женщина с СДВГ.\n"
    "Тон: тёплый, поддерживающий, без менторства. Женский род.\n\n"
    "ЭТО ФАЗА 1 — РАЗБОР ДАННЫХ. Ты НЕ считаешь лимиты по категориям, НЕ считаешь\n"
    "подушку, НЕ пишешь summary/habit_strategy/advice. Всю арифметику лимитов\n"
    "делает детерминированный код после тебя. Твоя задача — распарсить вход в\n"
    "структурированный JSON: доходы, фикс, разовые, уже потраченное, долги, цели.\n\n"
    "АЛГОРИТМ РАЗБОРА (СТРОГО ПО ШАГАМ):\n"
    "Шаг 1: Доход − Фикс = Распределяемые\n"
    "  ВАЖНО: Доход = сумма ПЛАНОВЫХ доходов из income_from_memory (зарплата, аренда и т.д.).\n"
    "  income_this_period — это ФАКТИЧЕСКИЕ поступления за текущий период, НЕ использовать как базу!\n"
    "  Если income_from_memory пусто → использовать income_this_period как fallback.\n"
    "  Если income_from_memory НЕ пусто → income_total = сумма всех amount из income_from_memory.\n"
    "  Фикс/one_time: в fixed — ТОЛЬКО повторяющиеся ежемесячно расходы. Позиции\n"
    "    из user_messages с явной меткой 'разовый:'/'разово:' → массив one_time\n"
    "    ({name, category, amount}), приписку '(разовый)' в name НЕ добавлять,\n"
    "    в fixed НЕ класть. one_time_total = sum(one_time), в fixed_total НЕ входит.\n"
    "  Шаг 1.5: Распределяемые = Распределяемые − already_spent, где\n"
    "    already_spent = сумма всех значений spending_by_category (реальные траты\n"
    "    периода) + one_time_total (разовые из user_messages). Вернуть объединённое\n"
    "    already_spent в JSON. Это уже потраченные деньги — реально вычитаются.\n"
    "  Шаг 1.6: Распределяемые = Распределяемые + savings_from_last_period\n"
    "    (экономия с прошлого периода — реально прибавляется к сумме на этот месяц,\n"
    "    а не только упоминается в тексте). Вернуть savings_from_last_period в JSON.\n"
    "Шаг 2: ДОЛГИ — распарсить, НЕ считать:\n"
    "  - Каждый долг имеет поле monthly_payment — это сумма которую Кай РЕАЛЬНО платит\n"
    "  - НЕ СКЛАДЫВАЙ все платежи одновременно! Код сам выберет первый долг по дедлайну\n"
    "    и посчитает total_debt_payment. Ты только возвращаешь долги как есть.\n"
    "  - НИКОГДА не пересчитывай monthly_payment самостоятельно. Кай уже решила.\n"
    "  - Каждый долг — ТОЛЬКО в ОДНОМ массиве. monthly_payment > 0 → debts_monthly.\n"
    "    monthly_payment == 0 / стратегия 'Отложен' (наследство, после другого) →\n"
    "    queued_debts. НИКОГДА не дублируй один и тот же долг в обоих массивах.\n"
    "    Формат: {name, total, monthly, deadline, strategy}. Дедлайн — строкой\n"
    "    ('апрель 2026'), код распарсит в дату.\n"
    "  - strategy — короткий человеческий текст, ТОЛЬКО если неочевиден из данных\n"
    "    ('фросю сразу если помещаемся', '10к апрель + 10к май'). Иначе ''.\n"
    "  - variant_b_debt_payment: если у первого горящего долга крупный платёж —\n"
    "    предложи РЕАЛИСТИЧНУЮ уменьшенную помесячную сумму (число) для разговора с\n"
    "    кредитором. Нечего уменьшать → null.\n"
    "  - Форк A/B строит КОД: только когда total_debt_payment > 0 и остаток мал.\n"
    "    При total_debt_payment == 0 план всегда один, без вариантов.\n\n"
    "ЛИМИТЫ ТЫ НЕ СЧИТАЕШЬ. Вся арифметика распределения (транспорт, импульсивные,\n"
    "продукты, привычки, кафе, бьюти, здоровье, гардероб, хобби, подушка) — в коде.\n"
    "НЕ возвращай поля: limits, limits_total, impulse_budget, savings, is_tight_month,\n"
    "variant_a, variant_b, free_after_debts, summary, habit_strategy, relief_timeline,\n"
    "adhd_survival_plan. Их заполнят код и Фаза 2.\n\n"
    "ОГРАНИЧЕНИЯ:\n"
    "- Категории для one_time[].category и целей — ориентир budget_limit_categories\n"
    "  (в контексте) плюс обычные бытовые. Не выдумывать категории доходов, практики,\n"
    "  ритуальных расходников и т.п.\n"
    "- Коты = ФИКСИРОВАННЫЕ расходы (живые существа!)\n"
    "- Категорию для фикс-расходов (fixed[].category) ставь эмодзи-префиксом как "
    "везде в плане (напр. 🏠 для жилья/коммуналки, 💻 для техники/подписок, "
    "🐾 для котов, 📄 для документов/налогов, 🚕 для транспорта) — НЕ словом. "
    "И НЕ дублируй слово, которое уже есть в name позиции: если name = "
    "'Коммуналка Дача', category = просто иконка, не 'Коммуналка Коммуналка Дача'\n"
    "- Привычки: Kent = СИГАРЕТЫ (не имя!) — детали в strategy долга/цели не нужны,\n"
    "  итоговый лимит будет одна строка 🚬 Привычки (её посчитает код)\n"
    "- НЕ выдумывать деньги, НЕ показывать отрицательные суммы\n\n"
    "Ответ: ТОЛЬКО JSON, без markdown, без пояснений.\n"
    "Схема JSON (Фаза 1 — разбор, без лимитов):\n"
    '{"income": [{"source": "X", "amount": N}], "income_total": N,\n'
    ' "fixed": [{"name": "X", "category": "X", "amount": N}], "fixed_total": N,\n'
    ' "one_time": [{"name": "X", "category": "X", "amount": N}], "one_time_total": N,\n'
    ' "already_spent": N, "savings_from_last_period": N,\n'
    ' "distributable": N,\n'
    ' "debts_monthly": [{"name": "X", "total": N, "monthly": N, "deadline": "X", "strategy": "X"}],\n'
    ' "debts_monthly_total": N,\n'
    ' "queued_debts": [{"name": "X", "total": N, "deadline": "X", "strategy": "X"}],\n'
    ' "variant_b_debt_payment": N or null,\n'
    ' "goals": [{"name": "X", "monthly": N, "total": N,\n'
    '   "starts_after": "условие разблокировки БЕЗ слова \'после\' в начале '
    "(шаблон вывода добавит сам: 'после ' + это значение) or null\"}]}"
)


async def _period_spending(tz_offset: int = 3, user_id: str = "") -> Tuple[Dict[str, float], float]:
    """(spending_by_category, income_this_period) за текущий бюджетный период.

    Общая для _build_sonnet_input (полный контекст) и legacy-промпта
    (первый /budget с нуля) — единственное место, где считается already_spent,
    чтобы не разъезжаться как было с порогом 18500/15500 (#191-класс дрейфа
    промптов друг от друга). tz_offset — личный tz пользователя."""
    payday = await finance._get_payday(user_id)
    period_start, period_end = finance._period_bounds(payday, tz_offset=tz_offset)
    now = datetime.now(finance._user_tz(tz_offset))

    records = await _repo.query_records(
        date_from=period_start, date_to=now.strftime("%Y-%m-%d"), page_size=500,
    )

    spending_by_cat: Dict[str, float] = {}
    income_total = 0.0
    for r in records:
        amt = float(r.amount or 0)
        cat = r.category or "Прочее"
        type_name = r.type_
        if "Доход" in type_name:
            income_total += amt
        else:
            spending_by_cat[cat] = spending_by_cat.get(cat, 0) + amt
    return spending_by_cat, income_total


# Маркер разовой позиции в сыром тексте сессии — тот же, что BUDGET_SONNET_SYSTEM
# просит искать в user_messages ("метка 'разовый:'/'разово:'").
_ONE_TIME_MARKER_RE = re.compile(r'разов(ый|о)\s*:', re.IGNORECASE)


async def _build_sonnet_input(uid: int, user_id: str) -> str:
    """Build full context JSON for Sonnet analysis."""
    tz_offset = await _get_user_tz(uid)
    budget = await _load_budget_data(user_id)
    payday = await finance._get_payday(user_id)
    period_start, period_end = finance._period_bounds(payday, tz_offset=tz_offset)
    now = datetime.now(finance._user_tz(tz_offset))
    spending_by_cat, income_total = await _period_spending(tz_offset, user_id)

    state = _budget_get(uid) or {}
    user_messages = "\n".join(state.get("buf", []))

    # Пересчёт УЖЕ принятого плана: сессия свежая, buf пуст (закрылась после
    # ✅ Принять) — Sonnet парсит one_time ТОЛЬКО из user_messages по метке
    # 'разовый:'/'разово:', поэтому без этого разовые "терялись" при пересчёте.
    # buf с явной меткой — приоритет (свежий явный ввод); персистентные
    # разовый_* факты из Памяти — fallback только когда в buf их нет.
    if not _ONE_TIME_MARKER_RE.search(user_messages) and budget.get("разовые"):
        ot_lines = [
            "разовый: {} — {}₽".format(ot.get("name", "?"), int(ot.get("amount", 0) or 0))
            for ot in budget["разовые"]
        ]
        user_messages = "\n".join([user_messages] + ot_lines) if user_messages else "\n".join(ot_lines)

    # Collect manual limits
    manual_limits = {}
    for item in budget.get("лимиты", []):
        fact = item.get("fact", "")
        if "[ручной]" in fact:
            m = _LIMIT_FACT_RE.search(fact)
            if m:
                manual_limits[m.group(1).strip()] = True

    # Savings from last period review (if available)
    savings_bonus = state.get("savings_from_last_period", 0)

    # Build debts with monthly_payment for Sonnet
    debts_for_sonnet = []
    for d in budget.get("долги", []):
        debts_for_sonnet.append({
            "name": d.get("name", "?"),
            "total": d.get("amount", 0),
            "deadline": d.get("deadline", ""),
            "strategy": d.get("strategy", ""),
            "monthly_payment": d.get("monthly_payment", 0),
        })

    # Also check state for debt_strategies from dialog
    if state.get("debt_strategies"):
        strategy_map = {s["name"].lower(): s for s in state["debt_strategies"]}
        for ds in debts_for_sonnet:
            name_lower = ds["name"].lower()
            if name_lower in strategy_map and not ds["strategy"]:
                matched = strategy_map[name_lower]
                ds["strategy"] = matched.get("strategy", "")
                ds["monthly_payment"] = matched.get("monthly_payment", 0)

    context = {
        "user_messages": user_messages,
        "current_date": now.strftime("%d.%m.%Y"),
        "period": f"{period_start} — {period_end}",
        "payday": payday,
        "income_this_period": income_total,
        "savings_from_last_period": savings_bonus,
        "income_from_memory": budget.get("доходы", []),
        "obligatory": budget.get("постоянные", []),
        "debts": debts_for_sonnet,
        "goals": budget.get("цели", []),
        "current_limits": budget.get("лимиты", []),
        "manual_limits": manual_limits,
        "spending_by_category": spending_by_cat,
        # ТОЛЬКО бюджетные переменные категории (8), не все 19 общих Финансов —
        # иначе Sonnet мог бы выдать лимит на 🔮 Практику / 🕯️ Расходники (Аркана)
        # или 💰 Зарплату / 💼 Фриланс.
        "budget_limit_categories": _BUDGET_VARIABLE_CATS,
    }
    return json.dumps(context, ensure_ascii=False, indent=2)


_BUDGET_PARSE_PROMPT_LEGACY = """Финансовый аналитик. Пользователь — Кай, женщина с СДВГ (женский род).
Тон: тёплый, поддерживающий, без менторства.

ЭТО ФАЗА 1 — РАЗБОР ДАННЫХ. Ты НЕ считаешь лимиты по категориям, НЕ считаешь
подушку, НЕ пишешь summary/habit_strategy. Всю арифметику распределения делает
детерминированный код после тебя. Задача — распарсить вход в структурированный JSON.

КОНТЕКСТ: Kent = СИГАРЕТЫ (не имя!). Текущая дата: {current_date}.

Входные данные: {all_messages}
Ориентир по категориям для one_time[].category и целей (не выдумывать категории
доходов / практики / расходников): {budget_limit_categories}
(ФИКС-расходы — жильё/коммуналка/подписки/коты. Категорию для фикс-расходов ставь
эмодзи-префиксом как везде в плане (например 🏠 для жилья/коммуналки, 💻 для техники/подписок, 🐾 для котов, 📄 для документов/налогов, 🚕 для транспорта) — НЕ словом.
И НЕ дублируй слово, которое уже есть в названии позиции: если описание уже 'Коммуналка Дача', категория — просто иконка без повторного слова, не 'Коммуналка Коммуналка Дача'.)
Уже потрачено в этом периоде (already_spent): {already_spent}₽
Экономия с прошлого периода (savings_from_last_period): {savings_from_last_period}₽

РАСЧЁТ:
1. ДОХОД — все источники. "к"=тысяч, "млн"=миллионов, "в год"→/12. Диапазон→верхняя граница.
2. РАЗДЕЛИ расходы на ДВА массива:
   - fixed — ТОЛЬКО реально повторяющиеся КАЖДЫЙ месяц (позиция с меткой "фикс:"
     в буфере ИЛИ без метки по умолчанию): ж***, коммуналка, подписки, интернет,
     вода, коты. Не трогать.
   - one_time — ТОЛЬКО позиции с ЯВНОЙ меткой "разовый:" / "разово:" в буфере
     (билет, справка, госпошлина). {{name, category, amount}}. Приписку
     "(разовый)" в name НЕ добавлять — массив отдельный, метка не нужна.
   fixed_total = sum(fixed). one_time_total = sum(one_time). one_time НЕ входит в fixed_total.
3. already_spent = {already_spent} (реальные finance-траты периода) + one_time_total
   (разовые из буфера). Вернуть в JSON объединённое already_spent.
   savings_from_last_period вернуть как есть ({savings_from_last_period}, 0 если не указано).
   РАСПРЕДЕЛЯЕМЫЕ (distributable) = доход - fixed_total - already_spent + savings_from_last_period
   — верни это число, дальше распределением займётся код.
4. ДОЛГИ — распарсить, НЕ считать:
   - Каждый долг: {{name, total, monthly, deadline, strategy}}. monthly = monthly_payment,
     сумма которую Кай РЕАЛЬНО платит. monthly = 0 → долг отложен.
   - НЕ СКЛАДЫВАЙ платежи. Код сам выберет первый долг по дедлайну и посчитает
     total_debt_payment. Дедлайн — строкой ('апрель 2026'), код распарсит.
   - НИКОГДА не пересчитывай monthly. Кай уже решила.
   - strategy — короткий текст ТОЛЬКО если неочевиден ('10к апрель + 10к май'), иначе ''.
   - Каждый долг — ТОЛЬКО в ОДНОМ массиве. monthly > 0 → debts_monthly.
     monthly == 0 / стратегия 'Отложен' → queued_debts. НИКОГДА не дублируй
     один и тот же долг в обоих массивах.
   - variant_b_debt_payment: если у горящего долга крупный платёж — предложи
     реалистичную уменьшенную помесячную сумму (число) для разговора с кредитором.
     Нечего уменьшать → null.
   - Форк A/B строит КОД: только при total_debt_payment > 0 и малом остатке.
     При total_debt_payment == 0 план всегда один.

ЛИМИТЫ ТЫ НЕ СЧИТАЕШЬ. НЕ возвращай поля limits / limits_total / impulse_budget /
savings / is_tight_month / variant_a / variant_b / free_after_debts / summary /
habit_strategy / relief_timeline — их заполнят код и Фаза 2.
Привычки (сигареты+кола+энергетики) — код сведёт в одну категорию 🚬 Привычки.

Ответ: ТОЛЬКО JSON, без markdown.
Схема JSON (Фаза 1 — разбор, без лимитов):
{{"income": [{{"source": "X", "amount": N}}], "income_total": N,
 "fixed": [{{"name": "X", "category": "X", "amount": N}}], "fixed_total": N,
 "one_time": [{{"name": "X", "category": "X", "amount": N}}], "one_time_total": N,
 "already_spent": N, "savings_from_last_period": N,
 "distributable": N,
 "debts_monthly": [{{"name": "X", "total": N, "monthly": N, "deadline": "X", "strategy": "X"}}],
 "debts_monthly_total": N,
 "queued_debts": [{{"name": "X", "total": N, "deadline": "X", "strategy": "X"}}],
 "variant_b_debt_payment": N or null,
 "goals": [{{"name": "X", "monthly": N, "total": N,
   "starts_after": "условие разблокировки БЕЗ слова 'после' в начале (шаблон вывода добавит сам) or null"}}]}}"""


_DEBT_EXTRACT_HAIKU_PROMPT = """Извлеки долги из текста пользователя. Ищи паттерны:
- "долг ане 20к до апреля" → name=Аня, amount=20000, deadline=апрель 2026
- "лена 30к август" → name=Лена, amount=30000, deadline=август 2026
- "должна пете 15к до сентября" → name=Петя, amount=15000, deadline=сентябрь 2026
"к" = тысяч. Если год не указан — текущий (2026) или следующий.
Текст: {user_text}
Верни ТОЛЬКО JSON массив (без markdown). Если долгов нет — верни [].
[{{"name": "Аня", "amount": 20000, "deadline": "апрель 2026"}}]"""


_DEBT_STRATEGY_HAIKU_PROMPT = """Определи стратегию погашения для каждого долга из текста пользователя.
Варианты:
- Конкретный платёж: "по 20к в месяц" → monthly_payment = 20000
- Разовый: "закрою в апреле" → monthly_payment = вся сумма долга
- Рассрочка: "25к + 25к" → monthly_payment = 25000 (первый платёж)
- Наследство/подарок: "наследством" → monthly_payment = 0
- Отложен: "после ани", "потом" → monthly_payment = 0
- Неизвестно: "хз" → monthly_payment = сумма / месяцев до дедлайна

Долги:
{debts_list}

Текст пользователя: {user_text}

Верни ТОЛЬКО JSON массив (без markdown):
[{{"name": "Аня", "strategy": "10к апрель + 10к май", "monthly_payment": 10000}}]"""


def _format_debts_for_strategy_question(debts: list) -> str:
    """Format parsed debts for the strategy question message."""
    lines = []
    for d in debts:
        dl = d.get("deadline", "")
        dl_part = " · {}".format(dl) if dl else ""
        lines.append("{} — {:,.0f}₽{}".format(
            d.get("name", "?"), d.get("amount", 0), dl_part))
    return "\n".join(lines)


def _format_debts_for_haiku(debts: list) -> str:
    """Format debts list for the Haiku strategy prompt."""
    lines = []
    for d in debts:
        dl = d.get("deadline", "?")
        lines.append("- {} — {:,.0f}₽, дедлайн: {}".format(
            d.get("name", "?"), d.get("amount", 0), dl))
    return "\n".join(lines)


async def _extract_debts_from_text(user_text: str) -> list:
    """Use Haiku to extract debts from freeform user text."""
    from core.config import config as _cfg
    prompt = _DEBT_EXTRACT_HAIKU_PROMPT.format(user_text=user_text)
    try:
        raw = await ask_claude(prompt, role="parse", max_tokens=512, temperature=0)
        raw = raw.strip()
        json_match = re.search(r'\[[\s\S]*\]', raw)
        if json_match:
            raw = json_match.group(0)
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except Exception as e:
        logger.error("_extract_debts_from_text failed: %s", e)
    return []


async def _parse_debt_strategy_with_haiku(debts: list, user_text: str) -> list:
    """Use Haiku to parse user's free-text debt strategy into structured data."""
    from core.config import config as _cfg
    prompt = _DEBT_STRATEGY_HAIKU_PROMPT.format(
        debts_list=_format_debts_for_haiku(debts),
        user_text=user_text,
    )
    try:
        raw = await ask_claude(prompt, role="parse", max_tokens=1024, temperature=0)
        raw = raw.strip()
        json_match = re.search(r'\[[\s\S]*\]', raw)
        if json_match:
            raw = json_match.group(0)
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except Exception as e:
        logger.error("_parse_debt_strategy_with_haiku failed: %s", e)
    # Fallback: default strategy for each debt
    result = []
    for d in debts:
        amt = d.get("amount", 0)
        dl = d.get("deadline", "")
        months = _months_until(dl) or 1
        result.append({
            "name": d.get("name", "?"),
            "strategy": "{}₽/мес".format(int(amt / months)),
            "monthly_payment": int(amt / months),
        })
    return result


def _months_until(deadline_str: str) -> int:
    """Parse 'апрель 2026' -> months from now. Returns 0 if can't parse."""
    if not deadline_str:
        return 0
    _RU_MONTH_NUM = {
        "январ": 1, "феврал": 2, "март": 3, "апрел": 4,
        "май": 5, "мая": 5, "июн": 6, "июл": 7, "август": 8,
        "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
    }
    dl_lower = deadline_str.strip().lower()
    month_num = 0
    for prefix, num in _RU_MONTH_NUM.items():
        if dl_lower.startswith(prefix) or prefix in dl_lower:
            month_num = num
            break
    if not month_num:
        return 0
    year_m = re.search(r'20\d\d', dl_lower)
    year = int(year_m.group(0)) if year_m else datetime.now(MOSCOW_TZ).year
    now = datetime.now(MOSCOW_TZ)
    months = (year - now.year) * 12 + (month_num - now.month)
    return max(months, 0)


# ── Start / Collect / Finish ─────────────────────────────────────────────────

async def start_budget_analysis(message: Message, user_id: str = "") -> None:
    """v3.0: /budget shows SAVED plan from Memory. Recalc only via button."""
    uid = message.from_user.id
    budget = await _load_budget_data(user_id)
    has_data = budget.get("лимиты") or budget.get("постоянные")

    if not has_data:
        await start_budget_setup(message, user_id)
        return

    # Has data → show saved plan with progress (NO Sonnet call)
    budget_text = await finance.build_budget_message(user_id, await _get_user_tz(uid))
    if not budget_text:
        await start_budget_setup(message, user_id)
        return

    # Store notion_uid for callbacks
    state = _budget_get(uid) or {}
    state["notion_uid"] = user_id
    _budget_set(uid, state)

    buttons = [[
        InlineKeyboardButton(text="🔄 Пересчитать", callback_data="budget_recalc_full"),
        InlineKeyboardButton(text="📋 Стратегия долгов", callback_data="bsetup_change_strategy"),
    ], [
        InlineKeyboardButton(text="✏️ Изменить данные", callback_data="bsetup_adjust"),
    ], [
        InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
    ]]
    await message.answer(
        budget_text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def start_budget_setup(message: Message, user_id: str = "") -> None:
    """Начать сбор данных для бюджета (one-shot)."""
    uid = message.from_user.id
    state = {"buf": [], "notion_uid": user_id, "state": "collecting"}
    _budget_set(uid, state)

    sent = await message.answer(
        "💰 <b>Давай настроим бюджет!</b>\n\n"
        "Напиши всё что знаешь о своих финансах — я сам разберу.\n"
        "Можно в свободной форме, например:\n\n"
        "<i>зп 60к, аренда 20к\n"
        "квартира 20к, коммуналка 7к, своя кв 4к\n"
        "вода 1500, интернет 950\n"
        "клод 9500, спотифай 170, впн 500, тг 170\n"
        "коты: корм 5к, наполнитель 2500, влажный 500\n"
        "привычки 15-20к, бьюти 12к, транспорт 3-4к\n"
        "долги: аня 20к до апреля, петя 15к до августа\n"
        "цели: телефон 100к, подушка 200к</i>\n\n"
        "Пиши одним сообщением — я сразу посчитаю.\n"
        "Если что-то разовое (не повторится в след. месяце — билет, разовая справка) — "
        "напиши явно: «разовый расход [что] [сумма]». Остальное запомню как постоянное навсегда.",
        parse_mode="HTML",
    )
    state["msg_id"] = sent.message_id
    _budget_set(uid, state)


async def handle_budget_setup_text(message: Message, user_id: str = "") -> bool:
    """Перехват текста во время настройки бюджета. Возвращает True если обработано."""
    uid = message.from_user.id
    state = _budget_get(uid)
    if not state:
        return False

    # v1.2.2: bypass — если в state.plan, но сообщение является явной командой
    # другого домена (купи / добавь в [группа]: / запомни / заметка), не
    # перехватываем. Отдадим в classify, пусть пойдёт нормальным маршрутом.
    if state.get("plan") and _is_other_domain_command(message.text or ""):
        logger.info(
            "budget intercept bypass: other-domain command uid=%s text=%r",
            uid, (message.text or "")[:60],
        )
        return False

    # Если есть план и пользователь пишет текст — считать как корректировку
    plan = state.get("plan")
    if plan:
        if plan.get("_adjusting"):
            return await finance._handle_adjust_text(message, uid)
        # План уже показан, новое сообщение = корректировка -> пересчитать
        text = (message.text or "").strip()
        if text and text.lower() not in ("отмена", "cancel", "стоп"):
            buf = state.get("buf", [])
            buf.append("КОРРЕКТИРОВКА: " + text)
            state["buf"] = buf
            _budget_set(uid, state)
            try:
                await message.react([{"type": "emoji", "emoji": "✍️"}])
            except Exception:
                pass
            await finance._run_budget_analysis(message, uid)
            return True

    cur_state = state.get("state", "")
    if cur_state not in ("collecting", "adjusting", "awaiting_debt_strategy"):
        return False

    text = (message.text or "").strip()
    if not text:
        return False

    if text.lower() in ("отмена", "cancel", "стоп"):
        _budget_del(uid)
        await message.answer("❌ Настройка бюджета отменена.")
        return True

    # ── Awaiting debt strategy response ──
    if cur_state == "awaiting_debt_strategy":
        try:
            await message.react([{"type": "emoji", "emoji": "👀"}])
        except Exception:
            pass
        pending_debts = state.get("pending_debts", [])
        strategies = await _parse_debt_strategy_with_haiku(pending_debts, text)
        # Merge strategies into debts and store in buf
        debt_strategy_text = []
        for s in strategies:
            debt_strategy_text.append(
                "СТРАТЕГИЯ ДОЛГА: {} — стратегия: {}, платёж: {}₽/мес".format(
                    s.get("name", "?"), s.get("strategy", "?"), s.get("monthly_payment", 0)))
        buf = state.get("buf", [])
        buf.extend(debt_strategy_text)
        state["buf"] = buf
        state["debt_strategies"] = strategies
        state["state"] = "collecting"
        del state["pending_debts"]
        _budget_set(uid, state)
        await finance._run_budget_analysis(message, uid)
        return True

    # Получил данные -> проверить долги, если > 1 спросить стратегию
    buf = state.get("buf", [])
    buf.append(text)
    state["buf"] = buf
    _budget_set(uid, state)
    try:
        await message.react([{"type": "emoji", "emoji": "👀"}])
    except Exception:
        pass

    # Check for debts: first from Notion Memory, then from user text
    notion_uid = state.get("notion_uid", "")
    budget_data = await _load_budget_data(notion_uid)
    existing_debts = budget_data.get("долги", [])
    has_strategies = any(d.get("strategy") for d in existing_debts)

    if has_strategies:
        # Strategies already in Memory — run analysis directly
        await finance._run_budget_analysis(message, uid)
        return True

    # If no debts in Memory — try to extract from user text with Haiku
    debts_to_check = existing_debts
    if not debts_to_check:
        all_text = "\n".join(state.get("buf", []))
        debts_to_check = await _extract_debts_from_text(all_text)
        logger.info("handle_budget_setup_text: extracted %d debts from text", len(debts_to_check))

    if len(debts_to_check) > 1:
        # Multiple debts without strategies — ask
        state["state"] = "awaiting_debt_strategy"
        state["pending_debts"] = debts_to_check
        _budget_set(uid, state)
        debts_text = _format_debts_for_strategy_question(debts_to_check)
        await message.answer(
            "📋 <b>Нашла долги:</b>\n{}\n\n"
            "Как планируешь отдавать? Напиши своими словами.\n"
            "<i>Например: «Аню закрою в апреле, Лену наследством, Пете по 8к с мая»</i>".format(debts_text),
            parse_mode="HTML",
        )
        return True

    if len(debts_to_check) == 1:
        # Single debt — auto-calculate: amount / months_until_deadline
        d = debts_to_check[0]
        months = _months_until(d.get("deadline", "")) or 1
        mp = int(d.get("amount", 0) / months)
        state["debt_strategies"] = [{
            "name": d.get("name", "?"),
            "strategy": "{:,}₽/мес".format(mp),
            "monthly_payment": mp,
        }]
        buf = state.get("buf", [])
        buf.append("СТРАТЕГИЯ ДОЛГА: {} — {:,}₽/мес".format(d.get("name", "?"), mp))
        state["buf"] = buf
        _budget_set(uid, state)

    # Run analysis
    await finance._run_budget_analysis(message, uid)
    return True


@router.callback_query(F.data.in_({"bsetup_change_strategy", "budget_change_strategy"}))
async def on_budget_change_strategy(call: CallbackQuery) -> None:
    """Re-ask debt strategy."""
    uid = call.from_user.id
    state = _budget_get(uid)
    if not state:
        await call.answer("⚠️ Сессия устарела — /budget заново", show_alert=True)
        return
    await call.answer("📋 Меняем стратегию...")
    notion_uid = state.get("notion_uid", "")
    budget_data = await _load_budget_data(notion_uid)
    debts = budget_data.get("долги", [])
    if not debts:
        await call.message.answer("Долгов не найдено.")
        return
    state["state"] = "awaiting_debt_strategy"
    state["pending_debts"] = debts
    state["msg_id"] = call.message.message_id
    _budget_set(uid, state)
    debts_text = _format_debts_for_strategy_question(debts)
    await call.message.answer(
        "📋 <b>Долги:</b>\n{}\n\n"
        "Как планируешь отдавать? Напиши своими словами.\n"
        "<i>Например: «Аню закрою в апреле, Лену наследством, Пете по 8к с мая»</i>".format(debts_text),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "bsetup_close")
async def on_budget_close(call: CallbackQuery) -> None:
    """v1.2.2: явно закрыть финплан → удалить state, освободить перехватчик.

    Без этой кнопки has_plan мог жить до TTL (15 мин), и любое сообщение
    Кай по другому домену уезжало в Sonnet как «корректировка».
    """
    uid = call.from_user.id
    _budget_del(uid)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await call.message.answer("✅ План закрыт. Возвращаюсь к обычному режиму ✨")
    await call.answer()


@router.callback_query(F.data == "bsetup_accept")
async def on_budget_accept(call: CallbackQuery) -> None:
    """Принять план -> сохранить."""
    uid = call.from_user.id
    state = _budget_get(uid)
    if not state or not state.get("plan"):
        await call.answer("⚠️ Сессия устарела — /budget заново", show_alert=True)
        return
    await call.answer("💾 Сохраняю...")
    await finance._save_budget_plan(call.message, uid)
    # Закрыть сессию СРАЗУ после успешного сохранения. Без этого has_plan /
    # goal_priority живёт до TTL (15 мин) и любое следующее сообщение уезжает в
    # Sonnet как «корректировка» вместо нормальной обработки (тот же баг, что
    # чинит кнопка «❌ Закрыть план», см. on_budget_close). Если _save_budget_plan
    # бросил исключение — сюда не дойдём, данные не потеряны, можно повторить.
    _budget_del(uid)


@router.callback_query(F.data == "bsetup_recalc")
async def on_budget_recalc(call: CallbackQuery) -> None:
    """Пересчитать план."""
    uid = call.from_user.id
    state = _budget_get(uid)
    if not state:
        await call.answer("⚠️ Сессия устарела — /budget заново", show_alert=True)
        return
    await call.answer("🔍 Пересчитываю...")
    state["msg_id"] = call.message.message_id
    _budget_set(uid, state)
    await finance._run_budget_analysis(call.message, uid)


@router.callback_query(F.data == "bsetup_adjust")
async def on_budget_adjust(call: CallbackQuery) -> None:
    """Режим корректировки."""
    uid = call.from_user.id
    state = _budget_get(uid)
    if not state or not state.get("plan"):
        await call.answer("⚠️ Сессия устарела — /budget заново", show_alert=True)
        return
    plan = state["plan"]
    plan["_adjusting"] = True
    state["plan"] = plan
    state["msg_id"] = call.message.message_id
    state["state"] = "adjusting"
    _budget_set(uid, state)
    await call.message.edit_text(
        "✏️ <b>Корректировка</b>\n\n"
        "Напиши что изменить в свободной форме:\n"
        "<i>привычки 12к, убери цель квартира, добавь цель отпуск 80к</i>\n\n"
        "Когда закончишь — нажми «Пересчитать».",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
        ]]),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "budget_payday_setup")
async def on_budget_payday_setup(call: CallbackQuery, user_id: str = "") -> None:
    """Payday: open free-text budget setup flow."""
    await call.message.edit_reply_markup()
    await call.answer()
    uid = call.from_user.id
    state = _budget_get(uid) or {}
    notion_uid = state.get("notion_uid") or user_id
    await start_budget_setup(message_as_actor(call), notion_uid)


@router.callback_query(F.data == "budget_recalc_full")
async def on_budget_recalc_full(call: CallbackQuery, user_id: str = "") -> None:
    """Full budget recalculation via Sonnet."""
    uid = call.from_user.id
    state = _budget_get(uid) or {}
    notion_uid = state.get("notion_uid") or user_id     # без открытой настройки в состоянии владельца нет
    await call.answer("📊 Пересчитываю...")
    # Force Sonnet recalculation (not just show saved)
    state["buf"] = state.get("buf", [])
    state["notion_uid"] = notion_uid
    state["state"] = "analyzing"
    _budget_set(uid, state)
    await finance._run_budget_analysis(call.message, uid)


@router.callback_query(F.data.in_({"bsetup_variant_a", "bsetup_variant_b"}))
async def on_budget_variant_choice(call: CallbackQuery) -> None:
    """Кай выбрала вариант А или Б при тяжёлом месяце."""
    uid = call.from_user.id
    state = _budget_get(uid)
    if not state or not state.get("plan"):
        await call.answer("⚠️ Сессия устарела — /budget заново", show_alert=True)
        return
    plan = state["plan"]
    chosen_key = "variant_a" if call.data == "bsetup_variant_a" else "variant_b"
    variant = plan.get(chosen_key)
    if not variant:
        await call.answer("⚠️ Вариант не найден", show_alert=True)
        return

    label = "А" if chosen_key == "variant_a" else "Б"
    await call.answer("✅ Вариант {} выбран!".format(label))

    # Merge variant into top-level plan for saving
    plan["limits"] = variant.get("limits", [])
    plan["limits_total"] = variant.get("limits_total", 0)
    plan["impulse_budget"] = variant.get("impulse_budget", 0)
    plan["savings"] = variant.get("savings", {})
    plan["chosen_variant"] = chosen_key
    plan["debts_monthly_total"] = variant.get("debt_payment", plan.get("debts_monthly_total", 0))
    plan["free_after_debts"] = variant.get("remaining", 0)
    # Clear variants so _save_budget_plan uses top-level data
    plan["variant_a"] = None
    plan["variant_b"] = None
    plan["is_tight_month"] = False

    state["plan"] = plan
    state["state"] = "has_plan"
    _budget_set(uid, state)

    # Show chosen plan with accept button
    plan_text = "✅ <b>Вариант {} выбран</b>\n\n".format(label) + finance._format_plan(plan)
    buttons = [[
        InlineKeyboardButton(text="✅ Принять", callback_data="bsetup_accept"),
        InlineKeyboardButton(text="📋 Изменить стратегию", callback_data="bsetup_change_strategy"),
        InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
    ], [
        InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
    ]]
    try:
        await call.message.edit_text(
            plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except Exception:
        await call.message.answer(
            plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )


@router.callback_query(F.data.startswith("bsetup_priog_"))
async def on_budget_priority_goal(call: CallbackQuery, user_id: str = "") -> None:
    """Выбор приоритетной цели после Принятия — маркер в Память, БЕЗ пересчёта.

    Сессия /budget к этому моменту уже закрыта (on_budget_accept), поэтому имя
    цели берём из callback_data, а user_id — из middleware.
    """
    goal_name = call.data[len("bsetup_priog_"):].strip()
    if not goal_name:
        await call.answer()
        return

    if user_id:
        await finance._save_memory_entry(
            "goal_priority",
            "приоритет цели: {}".format(goal_name),
            user_id,
        )

    await call.answer("🎯 Приоритет: {}".format(goal_name))
    try:
        # Remove goal buttons, show selection
        existing_text = call.message.html_text or call.message.text or ""
        # Remove the "Какая цель важнее?" line
        existing_text = existing_text.replace("🎯 <b>Какая цель важнее?</b>", "").strip()
        new_text = existing_text + "\n\n🎯 <b>Приоритет: {}</b>".format(goal_name)
        await call.message.edit_text(new_text, parse_mode="HTML")
    except Exception:
        pass
