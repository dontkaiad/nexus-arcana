#!/usr/bin/env python3
"""scripts/erased_sources_clean.py — deletes the source rows of facts that were erased before #481 (the erase did not touch `fact_sources`).

    python -m scripts.erased_sources_clean           dry run (default): counts only, writes nothing
    python -m scripts.erased_sources_clean --apply   DELETES: only after the owner's «go apply» and a dump

An erased fact is a tombstone: its text is empty. Only the source rows of such facts are deleted; a fact with text is never touched. There is no
undo: the point is that the quote is gone (the dump taken before is the only copy, and it is the owner's to keep or to drop).
Prints only counts: no text, no id. After `--apply` it reads the count back and expects 0.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

_ERASED = "fact_id IN (SELECT id FROM memories WHERE fact_text = '')"


def _engine():
    from core.db import get_engine
    return get_engine()


def counts(conn) -> dict:
    return {
        "source rows of erased facts": int(conn.execute(text(f"SELECT count(*) FROM fact_sources WHERE {_ERASED}")).scalar_one()),
        "erased facts that have any": int(conn.execute(text(
            f"SELECT count(DISTINCT fact_id) FROM fact_sources WHERE {_ERASED}")).scalar_one()),
        "source rows of facts with text (never touched)": int(conn.execute(text(
            "SELECT count(*) FROM fact_sources WHERE fact_id IN (SELECT id FROM memories WHERE fact_text <> '')")).scalar_one()),
    }


def apply(do: bool) -> dict:
    with _engine().begin() as conn:
        before = counts(conn)
        deleted = 0
        if do:
            deleted = conn.execute(text(f"DELETE FROM fact_sources WHERE {_ERASED}")).rowcount
        after = counts(conn)
    return {"before": before, "deleted": int(deleted), "after": after}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="DELETE; only after the owner's «go apply» and a dump")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    r = apply(a.apply)
    for k, v in r["before"].items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не удалено.")
        return 0
    print(f"удалено строк источников: {r['deleted']}")
    left = r["after"]["source rows of erased facts"]
    kept = r["after"]["source rows of facts with text (never touched)"]
    same = kept == r["before"]["source rows of facts with text (never touched)"]
    print(f"осталось у стёртых: {left} — {'совпало' if left == 0 else 'НЕ совпало'}")
    print(f"строки фактов с текстом не изменились — {'совпало' if same else 'НЕ совпало'}")
    return 0 if left == 0 and same else 3


if __name__ == "__main__":
    sys.exit(main())
