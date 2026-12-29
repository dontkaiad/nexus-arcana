"""core/budget_lines.py — the budget plan: income, fixed costs, one-time items, category limits (#421, ADR-0058 section 7).

The plan lives in `budget_lines` (`core/repos/pg_budget_repo.py`), not in Memory. This module is the only door to it: readers take
`lines()`, writers take `save()` / `deactivate_missing()`, the impulse counter takes `windfall_*`. Amounts are never logged.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from core.budget import (
    INCOME_RE, LIMIT_AMOUNT_RE, LIMIT_FACT_RE, ONE_TIME_FACT_RE, PERMANENT_RE, cat_link, parse_amount,
)
from core.repos import pg_budget_repo
from core.repos.pg_budget_repo import Line

logger = logging.getLogger("core.budget_lines")

KINDS = ("income", "fixed", "one_time", "limit")
MANUAL_TAG = "[ручной]"

# «постоянный расход …», «убери обязательный платёж …»: a line of the plan that repeats every month, never one spending
_ADJ = r"(?:постоянн|обязательн|ежемесячн)(?:ый|ая|ые|ых|ым|ого|ую|ой)(?![а-яё])"
_NOUN = r"(?:расход|трат|плат[её]ж)[а-яё]*"
# «расход интернет постоянный»: one word between, never a preposition («расход на обязательную прививку» is a spending)
_BETWEEN = r"(?:\s+(?!(?:на|за|по|для|в|во|от|с|со|к|ко|о|об|у|из|при|про)(?![а-яё]))[а-яё]+)?"
_FIXED_LINE_RE = re.compile(
    rf"(?<![а-яё])(?:{_ADJ}\s+{_NOUN}|{_NOUN}{_BETWEEN}\s+{_ADJ}"
    r"|(?:убери|измени|поменяй|удали)[а-яё]*\s+(?:постоянн|обязательн)[а-яё]*(?![а-яё])"
    r"(?!\s*(?:встреч|задач|дел|напомин|созвон|визит)))",
    re.IGNORECASE)
# «оплатила ежемесячный платёж 500» is money already gone: an ordinary spending («внеси» is a command, not a payment)
_PAID_RE = re.compile(r"(?<![а-яё])(?:(?:оплатил|заплатил|внесл|перев[её]л|отдал|списал)[а-яё]*|вн[её]с(?![а-яё]))",
                      re.IGNORECASE)
_CLAUSE_END_RE = re.compile(r"[;\n+]+|,\s+|\.\s+|(?<![а-яё])(?:и|а|плюс)(?![а-яё])", re.IGNORECASE)
# numbers that are no sum: a date, a day, a size of a tariff
_NOT_SUM_RE = re.compile(
    r"\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|(?<![а-яё])(?:в|с|до)\s+\d{1,2}(?![\d.,])(?!\s*(?:₽|р(?![а-яё])|руб|к(?![а-яё])|тыс))"
    r"|\d+\s*(?:%|(?:мбит|гб|тб|шт|кг|мл|числ[а-я]*|дн[а-я]*|месяц[а-я]*|год[а-я]*)(?![а-яё]))", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)\s*(тыс[а-я]*|[кk](?![а-яёa-z]))?", re.IGNORECASE)


def _clause(text: str, at: int) -> tuple:
    """Where the clause holding the position starts and ends."""
    start, end = 0, len(text)
    for m in _CLAUSE_END_RE.finditer(text):
        if m.end() <= at:
            start = m.end()
        elif m.start() >= at:
            end = m.start()
            break
    return start, end


def _phrases(text: str) -> list:
    """The places that speak of a fixed line and of no payment already made."""
    return [m for m in _FIXED_LINE_RE.finditer(text) if not _PAID_RE.search(text[slice(*_clause(text, m.start()))])]


def fixed_line(text: str) -> bool:
    """Whether some part of the message speaks of a fixed line."""
    return bool(_phrases(text or ""))


def _sums(text: str) -> list:
    """(value, start, end) of every sum."""
    clean = _NOT_SUM_RE.sub(lambda x: " " * len(x.group(0)), text)
    return [(float(re.sub(r"[ \u00a0]", "", m.group(1)).replace(",", ".")) * (1000 if m.group(2) else 1), m.start(), m.end())
            for m in _AMOUNT_RE.finditer(clean)]


def _has_name(part: str, name: str) -> bool:
    return any(w[:max(3, len(w) - 2)] in part.casefold() for w in re.findall(r"[a-zа-яё]{3,}", name.casefold()))


def _owns(text: str, phrase, only: tuple, name: str) -> bool:
    """Whether the one sum of the message is the phrase's. In another clause it is not when that clause is about something
    else: «кофе 300, убери постоянный расход интернет»."""
    here, there = _clause(text, phrase.start()), _clause(text, only[1])
    if here == there:
        return True
    if phrase.group(0).casefold().startswith(("убери", "удали")):           # a removal brings no sum
        return False
    return not (_has_name(text[slice(*there)], name) and not _has_name(text[slice(*here)], name))


def fixed_part(text: str, amount: float, name: str = "") -> str:
    """The words about the fixed line that has this sum; «» when the sum is an ordinary one. One sum in the message is the
    line's. Of several, each phrase owns the first sum after it (or the last before): «такси 450 плюс постоянный расход
    облако 200» leaves the taxi a spending. Two equal sums are told apart by the name of the thing."""
    text = text or ""
    phrases, sums = _phrases(text), _sums(text)
    same = [s for s in sums if abs(s[0] - float(amount or 0)) < 0.005]
    if not phrases or not same:
        return ""
    if len(sums) == 1:
        return text.strip() if any(_owns(text, p, sums[0], name) for p in phrases) else ""
    for phrase in phrases:
        own = next((s for s in sums if s[1] >= phrase.end()), None) or \
            next((s for s in reversed(sums) if s[2] <= phrase.start()), None)
        if own not in same:
            continue
        before = max([s[2] for s in sums if s[2] <= min(phrase.start(), own[1])], default=0)
        start = max(before, _clause(text, min(phrase.start(), own[1]))[0])
        part = text[start:max(phrase.end(), own[2])].strip(" ,.;+")
        if len(same) > 1 and re.search(r"[a-zа-яё]{3,}", name, re.IGNORECASE) and not _has_name(part, name):
            continue
        return part
    return ""


def slug_for(kind: str, name: str, category: str = "") -> str:
    """The identity of a line inside its kind. A fixed cost: the category link plus the name (the same name in two categories is two
    lines); a limit: the category link; income and one-time items: the name."""
    n = (name or "").strip().lower().replace(" ", "_")
    if kind == "fixed":
        return cat_link(category or "📌 Прочее") + "_" + n
    if kind == "limit":
        return cat_link(name)
    return n


def display_name(line: Line) -> str:
    """How the old readers saw the name of a fixed cost: `name (category)` when the category is known."""
    return f"{line.name} ({line.category})" if line.kind == "fixed" and line.category else line.name


async def lines(user_id: str, kind: str, *, active_only: bool = True) -> List[Line]:
    """The plan lines of one kind, in the order they were written."""
    return await pg_budget_repo.list_lines(user_id, kind, active_only=active_only)


async def save(user_id: str, kind: str, name: str, amount: float, *, category: str = "", manual: bool = False,
               slug: Optional[str] = None) -> bool:
    """Writes one line (a new one, or an update that also switches it back on). Returns True when the line existed."""
    slug = slug or slug_for(kind, name, category)
    name = cat_link(name) if kind == "limit" else name.strip()        # a limit is named by its category link, as the readers key it
    return await pg_budget_repo.upsert(user_id, kind, slug, name, float(amount or 0), category=category, manual=manual)


def kind_of_key(key: str) -> Optional[str]:
    """The kind a legacy-shaped key (`лимит_кафе`, `постоянно_жильё_квартира`, …) names; None for any other key."""
    low = (key or "").strip().lower()
    return next((k for k, pre in LEGACY_PREFIX.items() if low.startswith(pre)), None)


async def save_from_fact(user_id: str, key: str, fact: str, related_to: str = "") -> Optional[bool]:
    """Writes the line a model-parsed or hand-built (key, fact) pair describes — the shape every writer of the plan speaks
    (`ключ`: `лимит_кафе`, fact: `лимит: 🍱 Кафе/Доставка — 3000₽/мес`). Returns True for an update, False for a new line,
    None when the key is not a plan key or the fact does not read as one."""
    kind = kind_of_key(key)
    if kind is None:
        return None
    ln = parse_legacy(kind, key.strip().lower(), fact, related_to)
    if ln is None:
        logger.warning("budget line not written: the fact does not read as a %s", kind)
        return None
    return await pg_budget_repo.upsert(user_id, kind, ln.slug, ln.name, ln.amount, category=ln.category, manual=ln.manual)


async def deactivate_missing(user_id: str, kind: str, keep: set) -> int:
    """Switches off every active line of the kind whose slug is not in `keep` (the plan was replaced)."""
    n = 0
    for ln in await lines(user_id, kind):
        if ln.slug not in keep:
            await pg_budget_repo.upsert(ln.user_id or user_id, kind, ln.slug, ln.name, ln.amount, category=ln.category,
                                        manual=ln.manual, active=False)
            n += 1
    return n


async def switch_off(user_id: str, line: Line) -> None:
    """One line leaves the plan; it is kept, switched off."""
    await pg_budget_repo.upsert(line.user_id or user_id, line.kind, line.slug, line.name, line.amount, category=line.category,
                                manual=line.manual, active=False)


async def is_manual_limit(user_id: str, slug: str) -> bool:
    return any(ln.slug == slug and ln.manual for ln in await lines(user_id, "limit"))


async def windfall_get(user_id: str, period_start: str) -> float:
    return await pg_budget_repo.windfall_get(user_id, period_start)


async def windfall_add(user_id: str, period_start: str, amount: float) -> float:
    new_total = await pg_budget_repo.windfall_get(user_id, period_start) + float(amount or 0)
    await pg_budget_repo.windfall_set(user_id, period_start, new_total)
    return new_total


# ── the shape of a plan fact: `ключ` `лимит_кафе` + text `лимит: 🍱 Кафе — 3000₽/мес` (what every writer speaks) ───────────────

LEGACY_PREFIX = {"income": "income_", "fixed": "постоянно_", "one_time": "разовый_", "limit": "лимит_"}
_PAREN_TAIL = re.compile(r"^(.*?)\s*\(([^)]*)\)\s*$")


def parse_legacy(kind: str, key: str, fact: str, related_to: str = "") -> Optional[Line]:
    """One old memory row → a plan line; None when the fact does not read as that kind (the old readers skipped such rows too)."""
    fact = fact or ""
    slug = (key or "")[len(LEGACY_PREFIX[kind]):]
    if kind in ("income", "one_time"):
        m = (INCOME_RE if kind == "income" else ONE_TIME_FACT_RE).search(fact)
        return Line(kind, slug, m.group(1).strip(), "", parse_amount(m.group(2))) if m else None
    if kind == "fixed":
        m = PERMANENT_RE.search(fact)
        if not m:
            return None
        raw = m.group(1).strip()
        t = _PAREN_TAIL.match(raw)
        name, category = (t.group(1).strip(), t.group(2).strip()) if t else (raw, "")
        return Line(kind, slug, name, category, parse_amount(m.group(2)))
    amount_m = LIMIT_AMOUNT_RE.search(fact)
    if not amount_m:
        return None
    fm = LIMIT_FACT_RE.search(fact)
    related = (related_to or "").strip().lower()
    name = related or (cat_link(fm.group(1).strip()) if fm else slug)
    return Line(kind, slug, name, fm.group(1).strip() if fm else "", parse_amount(amount_m.group(1)), manual=MANUAL_TAG in fact)


async def state(user_id: str) -> dict:
    return await pg_budget_repo.state(user_id)


async def put_back(user_id: str, rows: dict) -> None:
    await pg_budget_repo.put_back(user_id, rows)
