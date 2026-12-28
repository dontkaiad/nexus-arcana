"""Finance reports: statistics of a month or several, the advice, the summary.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

import json
import re
from core.categories import label as category_label
from core import categories
from core.budget import cat_link as _cat_link, get_limits as _get_limits
from core.claude_client import ask_claude
from core.config import FINANCE_CATEGORIES as CATEGORIES
from core.location import get_user_tz as _get_user_tz
from core.repos.finance_repo import _repo
from datetime import datetime
from typing import Dict, List, Optional
from nexus.handlers import finance

logger = finance.logger
MOSCOW_TZ = finance.MOSCOW_TZ


async def get_finance_stats(month: str, user_id: str = "", compare_prev: bool = False,
                            tz_offset: int = 3) -> str:
    """Сводка за месяц с лимитами. month = 'YYYY-MM'. tz_offset — личный tz (для
    прогноза «до конца месяца» — день считается по дню пользователя)."""
    from core.praise import get_praise
    try:
        records = await _repo.month(month, user_id=user_id)
    except Exception as e:
        logger.error("get_finance_stats: %s", e)
        return "⚠️ Ошибка получения данных"

    total_expense = 0.0
    total_income = 0.0
    by_cat: Dict[str, float] = {}

    for r in records:
        amount = float(r.amount or 0)
        type_name = r.type_
        cat = r.category
        if "Доход" in type_name:
            total_income += amount
        elif "Расход" in type_name:
            total_expense += amount
            if cat:
                by_cat[cat] = by_cat.get(cat, 0) + amount

    # Сравнение с предыдущим месяцем — отдельный чистый вид
    if compare_prev:
        try:
            prev_month = _month_offset(1)
            prev_records = await _repo.month(prev_month, user_id=user_id)
            prev_by_cat: Dict[str, float] = {}
            prev_expense_total = 0.0
            for r in prev_records:
                amount = float(r.amount or 0)
                type_name = r.type_
                cat = r.category
                if "Расход" in type_name:
                    prev_expense_total += amount
                    if cat:
                        prev_by_cat[cat] = prev_by_cat.get(cat, 0) + amount

            m_num = int(month[5:7])
            prev_m_num = int(prev_month[5:7])
            cur_label = finance._RU_MONTHS.get(m_num, month)
            prev_label = finance._RU_MONTHS.get(prev_m_num, prev_month)

            cmp_lines = [f"📊 <b>Сравнение: {cur_label} vs {prev_label}</b>", ""]
            all_cats = set(list(by_cat.keys()) + list(prev_by_cat.keys()))
            cat_deltas: List[tuple] = []  # (cat, cur, prev, delta)
            for cat in sorted(all_cats, key=lambda c: -by_cat.get(c, 0.0)):
                cur = by_cat.get(cat, 0.0)
                prev = prev_by_cat.get(cat, 0.0)
                delta = cur - prev
                cat_deltas.append((cat, cur, prev, delta))
                if delta > 50:
                    pct_str = f"+{delta / prev * 100:.0f}%" if prev else ""
                    arrow = f"↑ +{delta:,.0f}₽" + (f" / {pct_str}" if pct_str else "")
                elif delta < -50:
                    pct_str = f"{delta / prev * 100:.0f}%" if prev else ""
                    arrow = f"↓ {delta:,.0f}₽" + (f" / {pct_str}" if pct_str else "")
                else:
                    arrow = "→ без изм."
                prev_str = f" ← {prev:,.0f}₽" if prev else ""
                cmp_lines.append(f"<b>{category_label(cat)}</b>: {cur:,.0f}₽{prev_str}  <i>({arrow})</i>")

            cmp_lines.append("")
            exp_delta = total_expense - prev_expense_total
            if exp_delta > 50:
                exp_arrow = f"↑ +{exp_delta:,.0f}₽"
            elif exp_delta < -50:
                exp_arrow = f"↓ {exp_delta:,.0f}₽"
            else:
                exp_arrow = "→ без изм."
            cmp_lines.append(f"<b>Итого расходы: {total_expense:,.0f}₽</b>  <i>({exp_arrow})</i>")

            # Краткое ревью на основе дельт
            improved = sorted(
                [(cat, d) for cat, cur, prev, d in cat_deltas if d < -100],
                key=lambda x: x[1]
            )[:3]
            worsened = sorted(
                [(cat, d) for cat, cur, prev, d in cat_deltas if d > 100],
                key=lambda x: -x[1]
            )[:3]

            review: List[str] = []
            if improved:
                parts = ", ".join(f"<b>{category_label(cat)}</b> (<i>{d:,.0f}₽</i>)" for cat, d in improved)
                review.append(f"✅ Сократил: {parts}")
            if worsened:
                parts = ", ".join(f"<b>{category_label(cat)}</b> (<i>+{d:,.0f}₽</i>)" for cat, d in worsened)
                review.append(f"⚠️ Выросло: {parts}")
            if not improved and not worsened:
                review.append("→ Расходы стабильны, существенных изменений нет")
            elif exp_delta < -200:
                review.append(f"💚 Отличный результат — в целом на <b>{abs(exp_delta):,.0f}₽</b> меньше")
            elif exp_delta > 200:
                review.append(f"💡 Общий перерасход <b>+{exp_delta:,.0f}₽</b> — есть над чем поработать")

            if review:
                cmp_lines.append("")
                cmp_lines.extend(review)

            advice = await _get_finance_advice("\n".join(cmp_lines))
            if advice:
                cmp_lines.append(advice)

            report_title = f"Сравнение: {cur_label} vs {prev_label}"
            return await _stats_publish(report_title, cmp_lines)
        except Exception as e:
            logger.error("compare_prev: %s", e, exc_info=True)
            # fallback — продолжить обычный вывод

    limits = await _get_limits(user_id)
    logger.info("get_finance_stats: limits=%s by_cat=%s", limits, by_cat)

    y, m = int(month[:4]), int(month[5:7])
    month_label = f"{finance._RU_MONTHS.get(m, month)} {y}"

    lines = [f"\n<b>📊 Финансы за {month_label}:</b>"]

    # cat → (spent, limit_val) для ревью
    cat_review: list[tuple[str, float, float]] = []

    for cat, amount in sorted(by_cat.items(), key=lambda x: -x[1]):
        link = _cat_link(cat)
        limit_val: Optional[float] = None
        for key, val in limits.items():
            logger.info("get_finance_stats: matching cat=%r link=%r key=%r → %s",
                        cat, link, key, key in link or link in key)
            if key in link or link in key:
                limit_val = val
                break
        if limit_val:
            pct = amount / limit_val * 100
            if pct > 100:
                status = f"🔴 (+{amount - limit_val:,.0f}₽)"
            elif pct >= 80:
                status = f"🟡 ({pct:.0f}%)"
            else:
                status = f"🟢 ({pct:.0f}%)"
            lines.append(f"  <i>{category_label(cat)}: {amount:,.0f}₽ / {limit_val:,.0f}₽ {status}</i>")
            cat_review.append((cat, amount, limit_val))
        else:
            lines.append(f"  <i>{category_label(cat)}: {amount:,.0f}₽</i>")

    lines.append(f"<b>💸 Расходы: {total_expense:,.0f}₽</b>")
    lines.append(f"<b>📥 Доходы: {total_income:,.0f}₽</b>")
    balance = total_income - total_expense
    sign = "+" if balance >= 0 else ""
    lines.append(f"<b>💰 Баланс: {sign}{balance:,.0f}₽</b>")

    # Ревью по лимитам — только если есть хотя бы один лимит
    if cat_review:
        review_lines: List[str] = []
        for cat, spent, lim in cat_review:
            pct = spent / lim * 100
            if pct > 100:
                over = spent - lim
                review_lines.append(
                    f"😬 <b>{category_label(cat)}</b>: лимит превышен на {over:,.0f}₽. "
                    f"В следующем месяце попробуй уложиться в {lim:,.0f}₽"
                )
            elif pct >= 80:
                review_lines.append(
                    f"⚠️ <b>{category_label(cat)}</b>: почти весь лимит — {spent:,.0f}₽ из {lim:,.0f}₽"
                )
            elif pct < 50:
                praise = get_praise("finance_under_limit")
                review_lines.append(
                    f"🎉 <b>{category_label(cat)}</b>: отличный результат! Потратил {spent:,.0f}₽ из {lim:,.0f}₽\n"
                    + praise
                )
            # 50-80% — без комментария
        if review_lines:
            lines.append("\n<b>Ревью по лимитам:</b>")
            lines.extend(review_lines)

    # Прогноз до конца месяца
    import calendar as _cal
    now_fc = datetime.now(finance._user_tz(tz_offset))
    day = now_fc.day
    if day >= 5 and day < 25 and cat_review:
        days_in_month = _cal.monthrange(now_fc.year, now_fc.month)[1]
        forecast_lines: List[str] = []
        for cat, spent, lim in cat_review:
            cat_forecast = spent / day * days_in_month
            if cat_forecast > lim * 1.1:
                forecast_lines.append(
                    f"📈 Прогноз <b>{category_label(cat)}</b> до конца месяца: ~{cat_forecast:,.0f}₽ "
                    f"(лимит {lim:,.0f}₽) — темп высоковат"
                )
        if forecast_lines:
            lines.append("")
            lines.extend(forecast_lines)

    if total_expense > 0:
        advice = await _get_finance_advice("\n".join(lines))
        if advice:
            lines.append(advice)

    return "\n".join(lines)

SOURCES = ["💳 Карта", "💵 Наличные", "🔄 Бартер"]

STATS_SYSTEM = f"""Определи, запрашивает ли пользователь статистику по конкретной категории или конкретному имени/объекту.
Ответь ТОЛЬКО JSON без markdown:
{{
  "category": "одна из: {', '.join(CATEGORIES)} или null если запрос общей сводки",
  "type_": "expense если спрашивает о расходах, income если о доходах, null если оба",
  "description_search": "ключевое слово/имя для фильтра описания или null. Извлекай имена людей, магазины, организации после слов 'на/у/за/для/от'. Пример: 'у олега' → 'олег', 'на клинику' → 'клиника', 'за маму' → 'мама'",
  "months": 1,
  "compare": false
}}

Правила:
- Если в запросе есть имя/магазин/организация/объект рядом со словами 'на/у/за/для/от/по' → description_search = это слово
- Для доходов: 'получила X', 'пришло X', 'заработала X', 'доход по X', 'аренда', 'аренды' → description_search = X, type_=income
- Категория и description_search могут быть вместе: 'расходы на транспорт для олега' → category=Транспорт, description_search=олег
- Если категория явно указана (коты, транспорт, продукты...) → category; если имя/человек/объект → description_search
- months: сколько месяцев захватить. "за 3 месяца" → 3, "за полгода" → 6, "за год" → 12. По умолчанию 1
- compare=true если просят сравнить месяцы: "сравни", "сравнение", "как изменились расходы"

Примеры:
"сколько потратила на коты" → {{"category": "🐾 Коты", "type_": "expense", "description_search": null, "months": 1, "compare": false}}
"расходы на транспорт" → {{"category": "🚕 Транспорт", "type_": "expense", "description_search": null, "months": 1, "compare": false}}
"кола" → {{"category": "🚬 Привычки", "type_": "expense", "description_search": null, "months": 1, "compare": false}}
"заработала на практике" → {{"category": "🔮 Практика", "type_": "income", "description_search": null, "months": 1, "compare": false}}
"сколько перевела олегу" → {{"category": null, "type_": "expense", "description_search": "олег", "months": 1, "compare": false}}
"расходы на клинику" → {{"category": "🏥 Здоровье", "type_": "expense", "description_search": "клиника", "months": 1, "compare": false}}
"у мамы" → {{"category": null, "type_": null, "description_search": "мама", "months": 1, "compare": false}}
"сколько получила аренды" → {{"category": null, "type_": "income", "description_search": "аренда", "months": 1, "compare": false}}
"сколько пришло от олега" → {{"category": null, "type_": "income", "description_search": "олег", "months": 1, "compare": false}}
"доход по аренде" → {{"category": null, "type_": "income", "description_search": "аренда", "months": 1, "compare": false}}
"все доходы" → {{"category": null, "type_": "income", "description_search": null, "months": 1, "compare": false}}
"сводка за месяц" → {{"category": null, "type_": null, "description_search": null, "months": 1, "compare": false}}
"статистика" → {{"category": null, "type_": null, "description_search": null, "months": 1, "compare": false}}
"сколько потратила на еду за 3 месяца" → {{"category": "🍜 Продукты", "type_": "expense", "description_search": null, "months": 3, "compare": false}}
"расходы на кафе за 2 месяца" → {{"category": "🍱 Кафе/Доставка", "type_": "expense", "description_search": null, "months": 2, "compare": false}}
"статистика за полгода" → {{"category": null, "type_": null, "description_search": null, "months": 6, "compare": false}}
"сравни месяцы" → {{"category": null, "type_": null, "description_search": null, "months": 2, "compare": true}}
"сравнение расходов" → {{"category": null, "type_": null, "description_search": null, "months": 2, "compare": true}}
"сравни расходы на кафе" → {{"category": "🍱 Кафе/Доставка", "type_": "expense", "description_search": null, "months": 2, "compare": true}}"""

ADVICE_SYSTEM = """Ты смотришь на финансовые данные пользователя и даёшь ОДИН конкретный инсайт.

Правила:
- 2–3 предложения максимум
- Называй конкретные суммы, категории и цифры из данных
- ЗАПРЕЩЕНО: "откладывай X% дохода", "создай подушку безопасности" без расчёта, "веди учёт расходов", "избегай импульсивных покупок", любые советы-клише не из данных
- Ищи: перекос между категориями, конкретную возможность с расчётом, паттерн роста/снижения, реальное достижение с объяснением почему оно значимо
- Если всё ровно — найди что-то интересное в соотношениях, не выдумывай проблемы
- Тон: умный друг, без нотаций, без "следует", "рекомендую"
- Язык: русский, разговорный
- Только текст инсайта, никаких заголовков и префиксов"""

PARSE_SYSTEM = f"""Извлеки финансовую запись. Исправляй опечатки. Ответь ТОЛЬКО JSON без markdown:
{{
  "amount": число (всегда положительное),
  "type_": "💰 Доход" или "💸 Расход",
  "category": "одна из: {', '.join(CATEGORIES)}",
  "source": "одна из: {', '.join(SOURCES)}",
  "description": "краткое описание на русском: кто/что/куда (исправь опечатки)",
  "is_update": false,
  "update_field": null,
  "update_value": null,
  "confidence": "high" или "low",
  "question": "уточняющий вопрос если confidence=low, иначе null"
}}

Если это запрос на ИЗМЕНЕНИЕ последней записи:
  Признаки: слова «измени, поменяй, исправь, обнови, нет это, это был/была, это доход, это расход, на самом деле»
  ИЛИ просто «это доход» / «это расход» без суммы (уточнение типа предыдущей записи)
  "is_update": true,
  "update_field": "source" | "category" | "amount" | "description" | "type_",
  "update_value": "новое значение в точном формате из списка",
  "amount": 0

Правила source: нал/наличные/кэш→"💵 Наличные", бартер→"🔄 Бартер", иначе→"💳 Карта"

Правила confidence:
- confidence=HIGH (не спрашивай): если type_ понятен ИЛИ сумма+категория понятны
- confidence=LOW (спроси): ТОЛЬКО если ВООБЩЕ непонятно — это доход или расход? (например "500р от олега")
- НЕ ставь low только потому что не знаешь описание — description="?" и high достаточно

Правила type_:
- "💸 Расход" если: имя товара/услуги (такси, продукты, кофе, энергетик), NEGATIVE сумма,
  слова купил/купила/потратила/заплатила/оплатила/потрачено/расход
- "💰 Доход" если: зарплата/аванс/перевод/пришло/получила/поступление/доход/аренда
- По умолчанию если неясно → "💸 Расход"

Категории (выбирай ближайшую, НЕ используй "💳 Прочее" если хоть что-то подходит):
- 🐾 Коты: корм, лоток, ветеринар, игрушки для кота/кошки
- 🏠 Жильё: аренда, ЖКХ, ремонт, мебель, квартира, дом
- 🚬 Привычки: {categories.habit_words_text()}
- 🍜 Продукты: еда, продукты, супермаркет, магазин, снеки, чипсы, орехи, сок, вода, молоко, хлеб
- 🍱 Кафе/Доставка: кафе, ресторан, кофейня, доставка, Самокат, Яндекс.Еда, бургер, пицца, роллы, суши
- 🚕 Транспорт: такси, Яндекс.Такси, метро, автобус, бензин, каршеринг
- 💅 Бьюти: маникюр, педикюр, стрижка, косметика, уходовая, салон красоты, депиляция
- 👗 Гардероб: одежда, обувь, аксессуары, Wildberries, OZON (вещи)
- 💻 Подписки: Netflix, Spotify, iCloud, VPN, ChatGPT, подписка, сервис
- 🏥 Здоровье: аптека, лекарства, врач, анализы, клиника, больница
- 🕯️ Расходники: свечи, масла, травы, ароматизатор, уборка, хозтовары
- 📚 Хобби/Учеба: книги, курсы, кино, театр, концерт, игры, спорт
- 💰 Зарплата: зарплата, аванс (только доход)
- 🔮 Практика: таро, ритуал, сеанс, гадание (доход от практики)
- 💳 Прочее: ТОЛЬКО если ни одна категория выше не подходит вообще

Примеры:
"350 олег" → description="Олег", type_="💸 Расход", category="💳 Прочее", confidence="low", question="350р Олегу — за что?"
"450р такси" → description="Такси", type_="💸 Расход", category="🚕 Транспорт", confidence="high"
"редбулл 120" → description="Red Bull", type_="💸 Расход", category="🚬 Привычки", confidence="high"
"кофе 180р" → description="Кофе", type_="💸 Расход", category="🍱 Кафе/Доставка", confidence="high"
"снеки 300" → description="Снеки", type_="💸 Расход", category="🍜 Продукты", confidence="high"
"пришла зарплата 80к" → description="Зарплата", type_="💰 Доход", category="💰 Зарплата", confidence="high"
"500р от олега" → description="От Олега", type_="💸 Расход", category="💳 Прочее", confidence="low", question="500р от Олега — это доход или расход?"
"измени карту на бартер" → is_update=true, update_field="source", update_value="🔄 Бартер", amount=0
"поменяй категорию на продукты" → is_update=true, update_field="category", update_value="🍜 Продукты", amount=0
"это доход" → is_update=true, update_field="type_", update_value="💰 Доход", amount=0
"это расход" → is_update=true, update_field="type_", update_value="💸 Расход", amount=0
"нет это доход" → is_update=true, update_field="type_", update_value="💰 Доход", amount=0
"это был доход" → is_update=true, update_field="type_", update_value="💰 Доход", amount=0"""


_MONTH_MAP = {
    "январ": 1,  "янв": 1,
    "феврал": 2, "фев": 2,
    "март": 3,   "мар": 3,
    "апрел": 4,  "апр": 4,
    "май": 5,    "мая": 5,
    "июн": 6,
    "июл": 7,
    "август": 8, "авг": 8,
    "сентябр": 9,  "сен": 9,
    "октябр": 10,  "окт": 10,
    "ноябр": 11,   "ноя": 11,
    "декабр": 12,  "дек": 12,
}
_MONTH_RE = re.compile(
    r"\b(январ[яеь]?|янв|феврал[яеь]?|фев|март[ае]?|мар|апрел[яеь]?|апр"
    r"|май|мая|июн[яеь]?|июл[яеь]?|август[ае]?|авг"
    r"|сентябр[яеь]?|сен|октябр[яеь]?|окт|ноябр[яеь]?|ноя|декабр[яеь]?|дек)\b",
    re.IGNORECASE,
)


def _parse_month_from_query(text: str) -> str:
    """Вернуть 'YYYY-MM' из текста или текущий месяц."""
    now = datetime.now(MOSCOW_TZ)
    m = _MONTH_RE.search(text.lower())
    if not m:
        return finance._month()
    word = m.group(1).lower()
    # Найти номер месяца по максимальному совпадению префикса
    month_num = None
    for prefix, num in _MONTH_MAP.items():
        if word.startswith(prefix) or prefix.startswith(word[:3]):
            month_num = num
            break
    if month_num is None:
        return finance._month()
    # Год: текущий, но если месяц ещё не наступил — тот же год (не будущий)
    year = now.year
    if month_num > now.month:
        year -= 1  # "в декабре" в январе → прошлый декабрь
    return f"{year}-{month_num:02d}"


async def _get_finance_advice(data: str) -> str:
    """Один конкретный финансовый инсайт от Claude на основе данных статистики."""
    try:
        result = await ask_claude(data, system=ADVICE_SYSTEM, max_tokens=220, temperature=0.5, role="short_text")
        result = result.strip()
        if result:
            return f"\n💡 {result}"
    except Exception as e:
        logger.debug("_get_finance_advice: %s", e)
    return ""


def _month_offset(offset: int) -> str:
    """Вернуть 'YYYY-MM' для текущего месяца минус offset месяцев."""
    now = datetime.now(MOSCOW_TZ)
    month = now.month - offset
    year = now.year
    while month <= 0:
        month += 12
        year -= 1
    return f"{year}-{month:02d}"


async def _handle_multimonth_stats(
    months_count: int,
    category_filter: Optional[str],
    type_filter: Optional[str],
    description_search: Optional[str],
    compare_mode: bool,
    user_id: str,
    uid: int,
) -> str:
    """Статистика за несколько месяцев с разбивкой по каждому."""
    _MONTHS_SHORT = "янв фев мар апр май июн июл авг сен окт ноя дек".split()
    notion_desc_kw = (description_search or "")[:5].strip() if description_search else ""

    month_strings = [_month_offset(i) for i in range(months_count - 1, -1, -1)]
    month_totals: List[tuple] = []  # (month_str, total)

    for ms in month_strings:
        records = await _repo.month(
            ms,
            user_id=user_id,
            description_filter=notion_desc_kw,
            type_filter=type_filter or "",
        )
        total = 0.0
        for r in records:
            amount = float(r.amount or 0)
            cat_name = r.category
            type_name = r.type_
            if category_filter and cat_name != category_filter:
                continue
            if type_filter == "expense" and "Расход" not in type_name:
                continue
            if type_filter == "income" and "Доход" not in type_name:
                continue
            total += amount
        month_totals.append((ms, total))

    icon = "💸" if type_filter == "expense" else ("💰" if type_filter == "income" else "📊")
    label_parts = []
    if category_filter:
        label_parts.append(category_filter)
    if description_search:
        label_parts.append(f"«{description_search}»")
    label = " · ".join(label_parts) if label_parts else "Общая статистика"

    lines = [f"{icon} <b>{label} — {months_count} мес.</b>"]

    grand_total = 0.0
    for ms, total in month_totals:
        try:
            y, m = int(ms[:4]), int(ms[5:7])
            ml = f"{_MONTHS_SHORT[m - 1]} {y}"
        except Exception:
            ml = ms
        lines.append(f"<b>{ml}:</b> {total:,.0f}₽")
        grand_total += total

    avg = grand_total / months_count if months_count else 0
    lines.append(f"\n<b>Итого: {grand_total:,.0f}₽</b>  <i>· среднее: {avg:,.0f}₽/мес</i>")

    # Лимит если есть категория расходов
    if category_filter and type_filter != "income":
        try:
            limits = await _get_limits(user_id)
            if limits:
                link = _cat_link(category_filter)
                limit_val: Optional[float] = None
                for key, val in limits.items():
                    if key in link or link in key:
                        limit_val = val
                        break
                if limit_val:
                    avg_pct = avg / limit_val * 100
                    if avg_pct > 100:
                        indicator = "🔴"
                    elif avg_pct >= 80:
                        indicator = "🟡"
                    else:
                        indicator = "🟢"
                    lines.append(
                        f"📊 Лимит: {limit_val:,.0f}₽/мес → в среднем {avg_pct:.0f}% {indicator}"
                    )
        except Exception as e:
            logger.debug("multimonth limit: %s", e)

    advice = await _get_finance_advice("\n".join(lines))
    if advice:
        lines.append(advice)

    report_title = f"{label} — {months_count} мес."
    return await _stats_publish(report_title, lines)


async def handle_finance_summary(query: str = "", user_id: str = "", uid: int = 0) -> str:
    """Возвращает строку со статистикой. Вызывающий сам отправляет её пользователю."""
    logger.info("handle_finance_summary: user_id=%r query=%r", user_id, query)
    tz_offset = await _get_user_tz(uid)
    # Попробовать распарсить категорию и имя из запроса
    category_filter = None
    type_filter = None
    description_search = None
    parsed: dict = {}
    if query:
        raw = await ask_claude(query, system=STATS_SYSTEM, max_tokens=200, temperature=0, role="short_text")
        try:
            raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = json.loads(raw)
            category_filter = parsed.get("category") or None
            type_filter = parsed.get("type_") or None
            description_search = parsed.get("description_search") or None
            if description_search:
                description_search = description_search.lower().strip()
        except Exception:
            pass

    months_count = max(1, int(parsed.get("months") or 1))
    compare_mode = bool(parsed.get("compare"))

    # Сравнение текущий vs предыдущий — приоритет над мультимесячным режимом
    if compare_mode:
        return await get_finance_stats(finance._month(tz_offset), user_id=user_id,
                                      compare_prev=True, tz_offset=tz_offset)

    # Мультимесячный режим
    if months_count > 1:
        return await _handle_multimonth_stats(
            months_count=months_count,
            category_filter=category_filter,
            type_filter=type_filter,
            description_search=description_search,
            compare_mode=compare_mode,
            user_id=user_id,
            uid=uid,
        )

    # Месяц: из текста запроса или текущий
    month_str = _parse_month_from_query(query) if query else finance._month(tz_offset)

    # Первые 4-5 символов для Notion title contains (fuzzy: "олега" → "вади" → найдёт "олегу")
    notion_desc_kw = (description_search or "")[:5].strip() if description_search else ""

    # Notion делает фильтрацию по описанию и типу на стороне API
    records = await _repo.month(
        month_str,
        user_id=user_id,
        description_filter=notion_desc_kw,
        type_filter=type_filter or "",
    )
    now = datetime.now(finance._user_tz(tz_offset))

    # Запрос по категории, описанию ИЛИ конкретному типу дохода/расхода
    if category_filter or description_search or type_filter:
        total = 0.0
        matched = []
        for r in records:
            amount = float(r.amount or 0)
            cat_name = r.category
            type_name = r.type_
            desc = r.description

            # Фильтр по категории (Python-side, Notion не умеет exact match по select)
            if category_filter and cat_name != category_filter:
                continue
            # Фильтр по типу (Notion уже отфильтровал, но дублируем для надёжности)
            if type_filter == "expense" and "Расход" not in type_name:
                continue
            if type_filter == "income" and "Доход" not in type_name:
                continue

            total += amount
            date_str = r.date
            matched.append((date_str, desc, amount))

        icon = "💸" if type_filter == "expense" else ("💰" if type_filter == "income" else "📊")
        label = "Расходы" if type_filter == "expense" else ("Доходы" if type_filter == "income" else "Итого")

        # Заголовок
        header_parts = []
        if category_filter:
            header_parts.append(category_filter)
        if description_search:
            header_parts.append(f"«{description_search}»")
        header = " · ".join(header_parts) if header_parts else "Фильтр"

        # Человекочитаемый заголовок месяца
        try:
            month_dt = datetime.strptime(month_str, "%Y-%m")
            month_label = f"{('январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь'.split())[month_dt.month - 1]} {month_dt.year}"
        except Exception:
            month_label = now.strftime("%B %Y")

        report_title = f"{header} — {month_label}"

        # Сводка — строим всегда, независимо от пагинации
        lines = [
            f"{icon} <b>{header} — {month_label}</b>",
            f"{label}: <b>{total:,.0f}₽</b>  <i>({len(matched)} зап.)</i>" if matched else f"{label}: <b>{total:,.0f}₽</b>  <i>(0 зап.)</i>",
        ]

        if matched:
            all_sorted = sorted(matched, key=lambda x: x[0], reverse=True)
            from core.pagination import PAGE_SIZE as _PS, register_pages
            if uid and len(all_sorted) > _PS:
                # Регистрируем пагинацию для детального списка, в сводке добавляем подсказку
                _MONTHS = "янв фев мар апр май июн июл авг сен окт ноя дек".split()

                def _finance_fmt(it: dict) -> str:
                    try:
                        d = datetime.strptime(it["date"][:10], "%Y-%m-%d")
                        day = f"{d.day} {_MONTHS[d.month - 1]}"
                    except Exception:
                        day = it["date"][:10]
                    return f"• {day} — {it['desc'] or '—'} — {it['amount']:,.0f}₽"

                finance_items = [
                    {"date": ds, "desc": desc, "amount": amt}
                    for ds, desc, amt in all_sorted
                ]
                register_pages(uid, finance_items, f"{icon} {report_title} · {total:,.0f}₽", _finance_fmt)
                lines.append(f"\n📋 Записей много — список ниже ↓")
            else:
                lines.append("")
                for date_str, desc, amount in all_sorted:
                    try:
                        d = datetime.strptime(date_str[:10], "%Y-%m-%d")
                        day = f"{d.day} {('янв фев мар апр май июн июл авг сен окт ноя дек'.split())[d.month - 1]}"
                    except Exception:
                        day = date_str[:10]
                    lines.append(f"• {day} — {desc or '—'} — {amount:,.0f}₽")

        # Ревью по лимиту — только для запросов по категории (расходы)
        if category_filter and type_filter != "income":
            try:
                from core.praise import get_praise
                limits = await _get_limits(user_id)
                if limits:
                    link = _cat_link(category_filter)
                    limit_val: Optional[float] = None
                    for key, val in limits.items():
                        if key in link or link in key:
                            limit_val = val
                            break
                    if limit_val:
                        pct = total / limit_val * 100
                        remaining = limit_val - total
                        if pct > 100:
                            over = total - limit_val
                            lines.append(
                                f"\n📊 Лимит: {total:,.0f}₽ / {limit_val:,.0f}₽ ({pct:.0f}%)"
                                f"\n😬 Превышен на {over:,.0f}₽ — постараемся уложиться в следующем месяце"
                            )
                        elif pct >= 80:
                            lines.append(
                                f"\n📊 Лимит: {total:,.0f}₽ / {limit_val:,.0f}₽ ({pct:.0f}%)"
                                f"\n⚠️ Осталось {remaining:,.0f}₽ — почти весь бюджет"
                            )
                        else:
                            praise = get_praise("finance_under_limit")
                            lines.append(
                                f"\n📊 Лимит: {total:,.0f}₽ / {limit_val:,.0f}₽ ({pct:.0f}%)"
                                f"\n✅ Осталось {remaining:,.0f}₽\n{praise}"
                            )
            except Exception as e:
                logger.debug("stats limit review: %s", e)

        if total > 0:
            advice = await _get_finance_advice("\n".join(lines))
            if advice:
                lines.append(advice)

        return await _stats_publish(report_title, lines)

    # Общая сводка
    income_nexus_salary = 0.0
    income_arcana_salary = 0.0
    income_other = 0.0
    expense_total = 0.0
    cat_totals: dict = {}

    for r in records:
        amount = float(r.amount or 0)
        type_name = r.type_
        cat_name = r.category
        bot_name = r.bot

        if "Доход" in type_name:
            if cat_name == "💰 Зарплата":
                if "Nexus" in bot_name:
                    income_nexus_salary += amount
                elif "Arcana" in bot_name:
                    income_arcana_salary += amount
                else:
                    income_other += amount
            else:
                income_other += amount
        elif "Расход" in type_name:
            expense_total += amount
            cat_totals[cat_name] = cat_totals.get(cat_name, 0.0) + amount

    income_total = income_nexus_salary + income_arcana_salary + income_other
    balance = income_total - expense_total

    report_title = f"Финансы — {now.strftime('%B %Y')}"

    salary_detail = ""
    if income_nexus_salary or income_arcana_salary:
        salary_detail = (
            f"  ☀️ Nexus: {income_nexus_salary:,.0f}₽"
            f" | 🌒 Arcana: {income_arcana_salary:,.0f}₽"
        )

    lines = [
        report_title,
        "",
        f"💰 Доходы: {income_total:,.0f}₽",
    ]
    if salary_detail:
        lines.append(salary_detail)
    lines += [
        f"💸 Расходы: {expense_total:,.0f}₽",
        f"{'🟢' if balance >= 0 else '🔴'} Баланс: {'+' if balance >= 0 else ''}{balance:,.0f}₽",
    ]
    # Топ категорий расходов
    if cat_totals:
        lines.append("")
        lines.append("<b>Топ категорий:</b>")
        for cat, amt in sorted(cat_totals.items(), key=lambda x: x[1], reverse=True)[:5]:
            lines.append(f"  <b>{category_label(cat)}</b>: {amt:,.0f}₽")

    if expense_total > 0:
        advice = await _get_finance_advice("\n".join(lines))
        if advice:
            lines.append(advice)

    return await _stats_publish(report_title, lines)


async def _stats_publish(title: str, lines: List[str]) -> str:
    """Вернуть форматированный HTML-текст отчёта (рендерится в чат)."""
    out = []
    for line in lines:
        if not line:
            out.append("")
        elif line == lines[0]:  # title
            out.append(f"📊 <b>{line}</b>")
        elif line.startswith("💰") or line.startswith("💸") or line.startswith("🟢") or line.startswith("🔴"):
            out.append(f"<b>{line}</b>")
        else:
            out.append(line)
    return "\n".join(out)
