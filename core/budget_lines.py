"""core/budget_lines.py — the budget plan: income, fixed costs, one-time items, category limits (#421, ADR-0058 section 7).

The plan lives in `budget_lines` (`core/repos/pg_budget_repo.py`), not in Memory. This module is the only door to it: readers take
`lines()`, writers take `save()` / `deactivate_missing()`, the impulse counter takes `windfall_*`. Amounts are never logged.

TRANSITION (removed with step 4 of #418, together with `ORDINARY_INSTEAD`): until `scripts/budget_move.py` has moved the old rows,
`lines()` also reads the plan from the old memory rows (`income_` / `постоянно_` / `разовый_` / `лимит_`) and a line of the table wins
over an old row with the same slug, so a plan edited between the deploy and the move never loses the rest of the plan. Everything
below the marker «── legacy ──» goes away then; nothing above it knows about memory.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional

from core.budget import (
    INCOME_RE, LIMIT_AMOUNT_RE, LIMIT_FACT_RE, ONE_TIME_FACT_RE, PERMANENT_RE, cat_link, parse_amount,
)
from core.repos import pg_budget_repo
from core.repos.pg_budget_repo import Line

logger = logging.getLogger("core.budget_lines")

KINDS = ("income", "fixed", "one_time", "limit")
MANUAL_TAG = "[ручной]"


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
    """The plan lines of one kind. The table wins over an old memory row with the same slug (transition, see the module doc)."""
    table = await pg_budget_repo.list_lines(user_id, kind, active_only=False)
    by_slug: Dict[tuple, Line] = {(ln.user_id, ln.slug): ln for ln in table}
    for old in await _legacy_lines(user_id, kind):
        by_slug.setdefault((old.user_id, old.slug), old)
    out = [ln for ln in by_slug.values() if ln.is_active or not active_only]
    out.sort(key=lambda ln: (ln.id <= 0, ln.id))
    return out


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
    """Switches off every active line of the kind whose slug is not in `keep` (the plan was replaced). An old memory row that is not
    in the table yet gets a switched-off line, so the merge in `lines()` hides it."""
    n = 0
    for ln in await lines(user_id, kind):
        if ln.slug not in keep:
            await pg_budget_repo.upsert(ln.user_id or user_id, kind, ln.slug, ln.name, ln.amount, category=ln.category,
                                        manual=ln.manual, active=False)
            n += 1
    return n


async def is_manual_limit(user_id: str, slug: str) -> bool:
    return any(ln.slug == slug and ln.manual for ln in await lines(user_id, "limit"))


async def windfall_get(user_id: str, period_start: str) -> float:
    return await pg_budget_repo.windfall_get(user_id, period_start)


async def windfall_add(user_id: str, period_start: str, amount: float) -> float:
    new_total = await pg_budget_repo.windfall_get(user_id, period_start) + float(amount or 0)
    await pg_budget_repo.windfall_set(user_id, period_start, new_total)
    return new_total


# ── legacy ── (removed with step 4 of #418) ─────────────────────────────────────────────────────────────────────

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


async def _legacy_lines(user_id: str, kind: str) -> List[Line]:
    try:
        from core.repos.memory_repo import _repo as _mem_repo
        mems = await _mem_repo.find_by_key_prefixes([LEGACY_PREFIX[kind]], user_id=user_id)
    except Exception as e:
        logger.error("budget legacy read failed: %s", type(e).__name__)
        return []
    out: List[Line] = []
    for i, m in enumerate(mems):
        if not m.is_current or not (m.key or "").lower().startswith(LEGACY_PREFIX[kind]):
            continue
        ln = parse_legacy(kind, (m.key or "").strip().lower(), m.fact or "", m.related_to or "")
        if ln is not None:
            ln.user_id = getattr(m, "user_id", "") or user_id or ""
            ln.id = -(i + 1)                                   # an old row: sorts after the table, never clashes with a table id
            out.append(ln)
    return out
