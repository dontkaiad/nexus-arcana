"""Expenses and incomes by the agent. The sum is read by code from her words, the model has no field for it; two sums or
none are asked about. The category is the one the same words had before, else the model's from the closed list, else she
is asked. The limit check and the crossing off of what was bought stay as the old way has them; «Вернуть» takes the
record and the crossing back."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from core.classifier import finance_post_save, today_moscow
from core.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES
from core.record_card import plain, record_card
from core.repos.finance_repo import FinanceRepo
from core.repos.lists_repo import ListsRepo
from nexus.agent.changes import NO, Outcome, _esc, _keep

logger = logging.getLogger("nexus.agent")

TYPES = {"expense": "💸 Расход", "income": "💰 Доход"}
CATEGORIES = {"expense": EXPENSE_CATEGORIES, "income": INCOME_CATEGORIES}
ASKED = {"expense": ("🍜 Продукты", "🍱 Кафе/Доставка", "🚕 Транспорт", "💳 Прочее"),
         "income": ("💰 Зарплата", "💼 Фриланс", "🎁 Подарок", "💳 Прочее")}

# numbers that are no sum: a time, a date, a count of things, a term
_NOT_SUM = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b|"
    r"(?<![а-яё])(?:в|к|с|до)\s+\d{1,2}(?![:.]?\d)(?!\s*(?:₽|р\b|руб|к\b|тыс))\b|"
    r"\d+(?:[.,]\d+)?\s*(?:шт\w*|штук\w*|кг|гр?\b|л\b|мл|%|пач\w*|уп\w*|дн\w*|день|недел\w*|месяц\w*|раз\w*|час\w*|мин\w*)", re.I)
_SUM = re.compile(r"(?<![\w.,№#])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)(?:\s*(тыс\.?|₽|руб\w*|р\b)|(к|k)\b)?", re.I)
SMALLEST_BARE = 10                                      # a smaller bare number is a count far more often than a price


def sums(text: str) -> List[float]:
    """Every sum of the words, as they are said: «450», «1 500», «2к», «5 тыс», «300 руб»."""
    out = []
    for m in _SUM.finditer(_NOT_SUM.sub(" ", text or "")):
        value = float(re.sub(r"[ \u00a0]", "", m.group(1)).replace(",", "."))
        unit = (m.group(2) or m.group(3) or "").lower()
        if unit.startswith("тыс") or unit in ("к", "k"):
            value *= 1000
        if value and (unit or value >= SMALLEST_BARE):
            out.append(value)
    return out


def shown(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") if value == int(value) else f"{value:g}"


async def _history(user_id: str, title: str, kind: str) -> str:
    """The category the same words had the last time."""
    for row in await FinanceRepo().same_words(title, user_id):
        if str(row.description).strip().casefold() == title.casefold() and row.category in CATEGORIES[kind]:
            return row.category
    return ""


async def apply(ctx, msg, args: Dict[str, Any]) -> Outcome:
    kind = str(args.get("type"))
    title = " ".join(str(args.get("what") or "").split())[:200] or ctx.text[:50]
    found = sums(ctx.heard) or sums(ctx.text)
    source = "💵 Наличные" if re.search(r"налич", f"{ctx.text} {ctx.heard}", re.I) else "💳 Карта"
    category = await _history(ctx.user_id, title, kind) or str(args.get("category") or "")
    todo = {"what": "money", "op": kind, "title": title, "category": category, "source": source}
    if not found:
        return Outcome(question=f"Сколько за «{title}»? Ответь числом.", choices={NO: None})
    if len(found) > 1:
        choices = {f"Только {shown(v)}": {**todo, "amount": v} for v in found[:3]}
        return Outcome(question="Тут не одна сумма. Какую записать? Остальное пришли отдельно.", choices={**choices, NO: None})
    return await run(ctx, msg, {**todo, "amount": found[0]})


async def run(ctx, msg, todo: Dict[str, Any]) -> Outcome:
    kind, amount, title, category = todo["op"], float(todo["amount"]), todo["title"], todo["category"]
    if category not in CATEGORIES[kind]:
        return Outcome(question=f"Куда отнести «{title}», {shown(amount)}₽?",
                       choices={**{c: {**todo, "category": c} for c in ASKED[kind][:3]}, NO: None})
    entry = await FinanceRepo().add(date=today_moscow(ctx.tz_offset), amount=amount, category=category, type_=TYPES[kind],
                                    source=todo["source"], description=title, bot_label="☀️ Nexus", user_id=ctx.user_id)
    if not entry:
        return Outcome(f"Не записал: {_esc(title)}. Пришли ещё раз.", failed=True)
    under, gone = [], []
    try:
        under, gone = await finance_post_save(kind, category, title, amount, msg, ctx.user_id, ctx.tz_offset)
    except Exception as e:  # noqa: BLE001 — the record stands; only the remarks under it are lost
        logger.warning("agent money remarks failed (%s)", type(e).__name__)
    sign = "−" if kind == "expense" else "+"
    await _keep(ctx, {"what": "money", "op": kind, "id": str(entry), "crossed": gone},
                f"«{title}» — {sign}{shown(amount)}₽")
    card = record_card(title, f"{sign}{shown(amount)}₽", plain(category), plain(todo["source"]))
    return Outcome("\n".join([card, *under]))


async def take_back(user_id: str, data: dict) -> bool:
    await FinanceRepo().delete(data["id"])
    for item in data.get("crossed") or []:
        await ListsRepo().reopen_item(item, user_id)
    return True
