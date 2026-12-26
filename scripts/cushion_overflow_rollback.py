#!/usr/bin/env python3
"""scripts/cushion_overflow_rollback.py — the automatic overspend debits of the cushion and their reversal (#510).

    python -m scripts.cushion_overflow_rollback                     dry run (default): reads, writes nothing
    python -m scripts.cushion_overflow_rollback --apply             WRITES: only after the owner's «go apply» and a dump
    python -m scripts.cushion_overflow_rollback --ids 3,5 [--apply] only these debits

A reversal is a new row (`overflow_rollback`, positive amount); old rows stay. A second run changes nothing. The debits
may already have been cancelling automatic credits, so the run also shows the journal by source and the credits still
standing. Amounts go to stdout only."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.repos.pg_cushion_repo import _repo as _cushion_repo  # noqa: E402


async def run(apply: bool = False, ids: "set[int] | None" = None) -> "list[str]":
    debits = await _cushion_repo.list_auto_entries_all_owners("overflow")
    if ids is not None:
        debits = [d for d in debits if d.id in ids]
    credits = await _cushion_repo.list_auto_entries_all_owners("payday_auto")
    out = [f"автоматических списаний за перерасход: {len(debits)}"]
    for d in debits:
        out.append(f"#{d.id} {d.created_at:%d.%m.%Y} · {d.amount:+,.0f}₽ · {d.note}{' · уже откачено' if d.reversed else ''}")
    expected: "dict[str, float]" = {}
    for n, owner in enumerate(dict.fromkeys(d.user_id for d in debits), 1):
        row = await _cushion_repo.get(owner)
        now = row.balance if row else 0.0
        expected[owner] = now - sum(d.amount for d in debits if d.user_id == owner and not d.reversed)
        standing = sum(c.amount for c in credits if c.user_id == owner and not c.reversed)
        totals = await _cushion_repo.source_totals(owner)
        out.append(f"подушка {n}: баланс {now:,.0f}₽ → после отката этих списаний {expected[owner]:,.0f}₽")
        out.append("  журнал по источникам: " + ", ".join(f"{k} {v:+,.0f}₽" for k, v in sorted(totals.items())))
        if standing:
            out.append(f"  неоткаченные автоматические начисления: {standing:+,.0f}₽; "
                       f"если откатить и их, останется {expected[owner] - standing:,.0f}₽")
    if not apply:
        out.append("пробный прогон: ничего не записано")
        return out
    done = 0
    for d in debits:
        if not d.reversed and await _cushion_repo.reverse_entry("overflow", d.id) is not None:
            done += 1
    for n, (owner, after) in enumerate(expected.items(), 1):
        row = await _cushion_repo.get(owner)
        real = row.balance if row else 0.0
        out.append(f"подушка {n}: после записи {real:,.0f}₽, " + ("совпало" if round(real - after, 2) == 0 else "НЕ СОВПАЛО"))
    out.append(f"откачено записей: {done}")
    return out


async def _main(apply: bool, ids: "set[int] | None") -> None:
    for line in await run(apply, ids):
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
