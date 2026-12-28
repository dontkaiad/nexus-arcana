"""Expenses and incomes by the agent. The sum is read by code from her words, the model has no field for it; two sums or
none are asked about. The category is the one the same words had before, else the model's from the closed list, else she
is asked. The limit check and the crossing off of what was bought stay as the old way has them; «Вернуть» takes the
record and the crossing back."""
from __future__ import annotations

import logging
import re
from datetime import timedelta, timezone
from typing import Any, Dict, List, Optional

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

# numbers that are no sum: a time, a date, a year, a count of things, a term. A unit is a whole word: «450 минералка»
# is not minutes.
_MONTH = r"(?:январ|феврал|март|апрел|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]{0,3}|ма[яей]"
_UNIT = (r"шт(?:ук[аи]?)?|кг|гр(?:амм(?:а|ов)?)?|г|л|литр(?:а|ов)?|мл|пач(?:ка|ки|ек|ку)|уп(?:аковк[аиу]|аковок)?|"
         r"дн(?:я|ей)|день|недел[юиь]|месяц(?:а|ев)?|раза?|час(?:а|ов)?|мин(?:ут[ауы]?)?|числ[оа]|год(?:а|у)?")
_MONEY_AFTER = r"(?!\s*(?:₽|р(?![а-яё])|руб|к(?![а-яё])|тыс))"
_NOT_SUM = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b|"
    rf"(?<![а-яё])(?:в|к|с|до)\s+\d{{1,2}}(?![:.]?\d){_MONEY_AFTER}\b|"
    rf"(?<![\d.,])\d{{1,2}}(?:-?(?:е|го))?\s+(?:{_MONTH})(?![а-яё])|"
    rf"(?<![а-яё])числ[оа]\s+\d{{1,2}}(?!\d)|"
    rf"(?<![а-яё])(?:{_MONTH})\s+20\d\d(?!\d){_MONEY_AFTER}|"
    rf"\d+(?:[.,]\d+)?\s*(?:%|(?:{_UNIT})(?![а-яё]))", re.I)
_SUM = re.compile(r"(?<![\w.,№#])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)(?:\s*(тыс\.?|₽|руб\w*|р\b)|(к|k)\b)?", re.I)
SMALLEST_BARE = 10                                      # a smaller bare number is a count far more often than a price


def found(text: str) -> List[tuple]:
    """Every sum of the words with its place: «450», «1 500», «2к», «5 тыс», «300 руб»."""
    out = []
    for m in _SUM.finditer(_NOT_SUM.sub(lambda x: " " * len(x.group(0)), text or "")):
        value = float(re.sub(r"[ \u00a0]", "", m.group(1)).replace(",", "."))
        unit = (m.group(2) or m.group(3) or "").lower()
        if unit.startswith("тыс") or unit in ("к", "k"):
            value *= 1000
        if value and (unit or value >= SMALLEST_BARE):
            out.append((value, m.start()))
    return out


def sums(text: str) -> List[float]:
    return [value for value, _place in found(text)]


def _call_of(calls: List[dict], text: str, amounts: List[tuple], at: int) -> dict:
    """The call whose words stand before this sum and after the one before it; only when none does, the words after it
    up to the next sum: «такси до дома 450 кофе 200» keeps both names."""
    low = text.casefold()
    place = amounts[at][1]
    start = amounts[at - 1][1] if at else 0
    end = amounts[at + 1][1] if at + 1 < len(amounts) else len(low)

    def last_in(call: dict, lo: int, hi: int) -> int:
        words = re.findall(r"[a-zа-яё]{3,}", str(call.get("what") or "").casefold())
        return max((low.rfind(w[:max(3, len(w) - 2)], lo, hi) for w in words), default=-1)

    # «300 такси, 200 кофе»: nothing is named before the first sum, so the names follow their sums
    named_first = any(last_in(c, 0, amounts[0][1]) >= 0 for c in calls)
    sides = ((start, place), (place, end)) if named_first else ((place, end), (start, place))
    for lo, hi in sides:
        hits = [(last_in(c, lo, hi), n) for n, c in enumerate(calls)]
        best, n = max(hits, key=lambda x: (x[0], -x[1]))
        if best >= 0:
            return calls[n]
    return calls[min(at, len(calls) - 1)]


def _pairs(calls: List[dict], text: str, amounts: List[tuple]) -> Optional[List[dict]]:
    """A call for every sum, in the order of the sums, only when the words leave no other reading: as many things as
    sums, and all names stand before their sums or all after them. None → she is asked and nothing is written."""
    if len(calls) != len(amounts):
        return None
    low = text.casefold()
    places = [place for _value, place in amounts]

    def key(call: dict) -> tuple:
        return str(call.get("what") or "").casefold(), str(call.get("type")), str(call.get("category"))

    def inside(lo: int, hi: int) -> dict:
        words = {key(c): re.findall(r"[a-zа-яё]{3,}", key(c)[0]) for c in calls}
        return {k: c for c in calls for k in [key(c)] if any(w[:max(3, len(w) - 2)] in low[lo:hi] for w in words[k])}

    readings = []
    for spans, outside in ((zip([0, *places], places), (places[-1], len(low))),
                           (zip(places, [*places[1:], len(low)]), (0, places[0]))):
        hits = [inside(lo, hi) for lo, hi in spans]
        if inside(*outside) or any(len(h) != 1 for h in hits):
            continue
        order = [next(iter(h.values())) for h in hits]
        if sorted(map(key, order)) == sorted(map(key, calls)):
            readings.append(order)
    return readings[0] if len(readings) == 1 else None


def shown(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") if value == int(value) else f"{value:g}"


async def _history(user_id: str, title: str, kind: str) -> str:
    """The category the same words had the last time."""
    for row in await FinanceRepo().same_words(title, user_id):
        if str(row.description).strip().casefold() == title.casefold() and row.category in CATEGORIES[kind]:
            return row.category
    return ""


async def _todo(ctx, args: Dict[str, Any], spoken: str) -> dict:
    kind = str(args.get("type"))
    title = " ".join(str(args.get("what") or "").split())[:200] or ctx.text[:50]
    source = "💵 Наличные" if re.search(r"налич", f"{ctx.text} {ctx.heard}", re.I) else "💳 Карта"
    category = await _history(ctx.user_id, title, kind) or str(args.get("category") or "")
    return {"what": "money", "op": kind, "title": title, "category": category, "source": source, "date": spoken}


async def apply(ctx, msg, calls: List[dict]) -> Outcome:
    """One record per thought: with two sums or none she is asked, and each button keeps the name of its own sum."""
    zone = timezone(timedelta(hours=ctx.tz_offset))
    said = ctx.spoken_at.astimezone(zone).date().isoformat() if ctx.spoken_at else today_moscow(ctx.tz_offset)
    text = ctx.heard if sums(ctx.heard) else ctx.text
    amounts = found(text)
    if len(amounts) > 1:
        order = _pairs(calls, text, amounts)
        if order:
            return await _each(ctx, msg, [{**await _todo(ctx, c, said), "amount": v}
                                          for c, (v, _place) in zip(order, amounts)])
        choices = {}
        for at, (value, _place) in enumerate(amounts[:3]):
            todo = await _todo(ctx, _call_of(calls, text, amounts, at), said)
            label = f"{todo['title'][:20]} {shown(value)}" if len(calls) > 1 else f"Только {shown(value)}"
            choices[label] = {**todo, "amount": value}
        return Outcome(question="Тут не одна сумма. Какую записать? Остальное пришли отдельно.", choices={**choices, NO: None})
    if len(calls) > 1:                       # several things and one sum or none: whose it is is not ours to guess
        choices = {}
        for call in calls[:3] if amounts else []:
            one = await _todo(ctx, call, said)
            choices[f"{one['title'][:20]} {shown(amounts[0][0])}"] = {**one, "amount": amounts[0][0]}
        named = ", ".join(str(c.get("what") or "?") for c in calls[:4])
        return Outcome(question=f"Тут несколько трат ({named}), а суммы не на каждую. Пришли каждую с суммой.",
                       choices={**choices, NO: None})
    todo = await _todo(ctx, calls[0], said)
    if not amounts:
        return Outcome(question=f"Сколько за «{todo['title']}»? Ответь числом.", choices={NO: None})
    return await run(ctx, msg, {**todo, "amount": amounts[0][0]})


async def _each(ctx, msg, todos: List[dict]) -> Outcome:
    """Every pair is a record of its own. One question under a reply: a second unknown category is said."""
    lines, question, failed = [], None, False
    for todo in todos:
        got = await run(ctx, msg, todo)
        failed = failed or got.failed
        if got.line:
            lines.append(got.line)
        elif question:
            lines.append(_esc(f"Не записал «{todo['title']}», {shown(todo['amount'])}₽: пришли отдельно с категорией."))
        else:
            question = got
    return Outcome("\n\n".join(lines), question=question.question if question else "",
                   choices=question.choices if question else {}, failed=failed)


async def run(ctx, msg, todo: Dict[str, Any]) -> Outcome:
    kind, amount, title, category = todo["op"], float(todo["amount"]), todo["title"], todo["category"]
    if category not in CATEGORIES[kind]:
        return Outcome(question=f"Куда отнести «{title}», {shown(amount)}₽?",
                       choices={**{c: {**todo, "category": c} for c in ASKED[kind][:3]}, NO: None})
    entry = await FinanceRepo().add(date=todo.get("date") or today_moscow(ctx.tz_offset), amount=amount, category=category, type_=TYPES[kind],
                                    source=todo["source"], description=title, bot_label="☀️ Nexus", user_id=ctx.user_id)
    if not entry:
        return Outcome(f"Не записал: {_esc(title)}. Пришли ещё раз.", failed=True)
    under, gone = [], []
    try:
        if not todo.get("quiet"):
            under, gone = await finance_post_save(kind, category, title, amount, msg, ctx.user_id, ctx.tz_offset)
    except Exception as e:  # noqa: BLE001 — the record stands; only the remarks under it are lost
        logger.warning("agent money remarks failed (%s)", type(e).__name__)
    sign = "−" if kind == "expense" else "+"
    await _keep(ctx, {"what": "money", "op": kind, "id": str(entry), "crossed": gone},
                f"«{title}» — {sign}{shown(amount)}₽")
    card = record_card(title, f"{sign}{shown(amount)}₽", plain(category), plain(todo["source"]))
    return Outcome("\n".join([card, *under]))


async def take_back(user_id: str, data: dict) -> bool:
    await FinanceRepo().delete(data["id"], user_id=user_id)
    for item in data.get("crossed") or []:
        await ListsRepo().reopen_item(item, user_id)
    return True
