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
_FIXED_LINE_RE = re.compile(
    rf"(?<![а-яё])(?:{_ADJ}\s+{_NOUN}|{_NOUN}(?:\s+[а-яё]+)?\s+{_ADJ}"
    r"|(?:убери|измени|поменяй|удали)[а-яё]*\s+(?:постоянн|обязательн)[а-яё]*(?!\s*(?:встреч|задач|дел|напомин|созвон|визит)))",
    re.IGNORECASE)
# «оплатила ежемесячный платёж 500» is money already gone: an ordinary spending
_PAID_RE = re.compile(r"(?<![а-яё])(?:оплатил|заплатил|внесл|вн[её]с|перев[её]л|отдал|списал)[а-яё]*", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"[;\n]+|,\s+|\.\s+|(?<![а-яё])и(?![а-яё])", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)\s*(тыс[а-я]*|[кk](?![а-яёa-z]))?", re.IGNORECASE)


def _clauses(text: str) -> List[str]:
    """The parts of a message; a part with no word of its own («…, 500») belongs to the one before it."""
    out: List[str] = []
    for part in _CLAUSE_RE.split(text or ""):
        if out and not re.search(r"[а-яёa-z]{3,}", part, re.IGNORECASE):
            out[-1] += " " + part
        elif part.strip():
            out.append(part.strip())
    return out


def _is_fixed(clause: str) -> bool:
    return bool(_FIXED_LINE_RE.search(clause)) and not _PAID_RE.search(clause)


def fixed_line(text: str) -> bool:
    """Whether some part of the message speaks of a fixed line."""
    return any(_is_fixed(c) for c in _clauses(text))


def _amounts(clause: str) -> List[float]:
    return [float(re.sub(r"[ \u00a0]", "", number).replace(",", ".")) * (1000 if unit else 1)
            for number, unit in _AMOUNT_RE.findall(clause)]


def fixed_part(text: str, amount: float) -> str:
    """The part of the message with this sum, when it speaks of a fixed line; «» otherwise. «такси 450 и постоянный расход
    облако 200»: the taxi is a spending, the cloud is not."""
    parts = _clauses(text)
    mine = [c for c in parts if any(abs(v - float(amount or 0)) < 0.005 for v in _amounts(c))]
    if not mine and len(parts) == 1:
        mine = parts
    return next((c for c in mine if _is_fixed(c)), "")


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
