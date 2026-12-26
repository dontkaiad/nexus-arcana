#!/usr/bin/env python3
"""scripts/cushion_payday_rollback.py — the automatic payday credits of the cushion and their reversal (#493).

    python -m scripts.cushion_payday_rollback                     dry run (default): reads, writes nothing
    python -m scripts.cushion_payday_rollback --apply             WRITES: only after the owner's «go apply» and a dump
    python -m scripts.cushion_payday_rollback --ids 3,5 [--apply] only these credits

A reversal is a new row (`payday_rollback`, negative amount); old rows stay. A second run changes nothing. Amounts go
to stdout only, never to a log or a file."""
from __future__ import annotations

import argparse
import asyncio
import calendar
import os
import re
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.repos.finance_repo import _repo as _finance_repo  # noqa: E402
from core.repos.pg_cushion_repo import _repo as _cushion_repo  # noqa: E402

_PERIOD_RE = re.compile(r"период (\d{4})-(\d{2})")


def period_of(note: str, created: date, payday: int) -> "tuple[date, date]":
    """The period a credit was made for: from its note, else the one that ended before the day it was made."""
    m = _PERIOD_RE.search(note or "")
    if m:
        year, month = int(m.group(1)), int(m.group(2))
    else:
        year, month = (created.year, created.month - 1) if created.month > 1 else (created.year - 1, 12)

    def day(y: int, mo: int) -> date:
        return date(y, mo, min(payday, calendar.monthrange(y, mo)[1]))

    following = day(year + 1, 1) if month == 12 else day(year, month + 1)
    return day(year, month), following - timedelta(days=1)


async def run(payday: "int | None", apply: bool = False, ids: "set[int] | None" = None) -> "list[str]":
    credits = await _cushion_repo.list_auto_entries_all_owners("payday_auto")
    if ids is not None:
        credits = [c for c in credits if c.id in ids]
    out = [f"автоматических начислений: {len(credits)}"]
    balances: "dict[str, list[float]]" = {}                # owner → [now, after the rollback]
    for c in credits:
        own = payday
        if own is None:                                    # the payday is a setting of the owner of the credit
            from nexus.handlers.finance import _get_payday
            own = await _get_payday(c.user_id)
        start, end = period_of(c.note, c.created_at.date(), own)
        records = await _finance_repo.query_records(
            type_="💸 Расход", date_from=start.isoformat(), date_to=end.isoformat(), page_size=500,
            user_id=c.user_id)
        if c.user_id not in balances:
            row = await _cushion_repo.get(c.user_id)
            balances[c.user_id] = [row.balance if row else 0.0] * 2
        if not c.reversed:
            balances[c.user_id][1] -= c.amount
        out.append(
            f"#{c.id} {c.created_at:%d.%m.%Y} · {c.amount:+,.0f}₽ · {c.note} · период {start:%d.%m}–{end:%d.%m}: "
            f"{'записей о тратах ' + str(len(records)) if records else 'ЗАПИСЕЙ О ТРАТАХ НЕТ'}"
            f"{' · уже откачено' if c.reversed else ''}")
    for n, (owner, (now, after)) in enumerate(balances.items(), 1):
        out.append(f"подушка {n}: баланс {now:,.0f}₽ → после отката {after:,.0f}₽"
                   f"{' (МЕНЬШЕ НУЛЯ)' if after < 0 else ''}")
    if not apply:
        out.append("пробный прогон: ничего не записано")
        return out
    done = 0
    for c in credits:
        if not c.reversed and await _cushion_repo.reverse_entry("payday_auto", c.id) is not None:
            done += 1
    for n, (owner, (_, after)) in enumerate(balances.items(), 1):
        row = await _cushion_repo.get(owner)
        real = row.balance if row else 0.0
        out.append(f"подушка {n}: после записи {real:,.0f}₽, " + ("совпало" if round(real - after, 2) == 0 else "НЕ СОВПАЛО"))
    out.append(f"откачено записей: {done}")
    return out


async def _main(apply: bool, ids: "set[int] | None") -> None:
    for line in await run(None, apply, ids):
        print(line)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="write the reversals")
    ap.add_argument("--ids", help="comma-separated transaction ids")
    args = ap.parse_args()
    ids = None
    if args.ids is not None:
        ids = {int(x) for x in args.ids.split(",") if x.strip()}
        if not ids:
            ap.error("--ids is empty")
    asyncio.run(_main(args.apply, ids))


if __name__ == "__main__":
    main()
