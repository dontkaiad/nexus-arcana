"""Reconciles the NEW columns of `memories` with the OLD ones (ADR-0058 section 7, #425). Read only: it never writes, it prints
numbers and «совпало / не совпало», never a text, an id or a value.

  python -m scripts.memory_reconcile        run in the bot container: docker exec nexus-bot python -m scripts.memory_reconcile

Until the old columns are dropped, a trigger keeps the new ones in step with them. This is the check that it still does:
  • status: `status_id` against `is_archived` / `review_status` (the trigger rule); a fact without a status;
  • subject: `subject_id` against `person_id` / `cat_id` (their subject), `related_subject_id` against `related_person_id`;
  • sources: an erased fact (empty text) that still has a `fact_sources` row; a fact with source columns but no `fact_sources` row; the first source row against the columns.
Lines marked «инфо» are numbers to read, not failures: a fact the old flags call current but the new definition (`core.memory_current.current_sql`) does not can differ on purpose (a replaced fact, an
expired `valid_to`); the other direction is empty by construction and is not printed. Exit code 1 when any check does not match.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.memory_current import current_sql  # noqa: E402
from scripts.fact_sources_move import HAS_SOURCE, rows_of  # noqa: E402
from scripts.memory_status_move import _STATUS_SQL  # noqa: E402


def _engine():
    from core.db import get_engine
    return get_engine()


def _count(conn, where: str) -> int:
    return int(conn.execute(text(f"SELECT count(*) FROM memories WHERE {where}")).scalar_one())


def status_checks(conn) -> Dict[str, int]:
    return {
        "status: facts without a status": _count(conn, "status_id IS NULL"),
        "status: status differs from the flags": _count(conn, f"status_id IS DISTINCT FROM {_STATUS_SQL}"),
    }


def subject_checks(conn) -> Dict[str, int]:
    return {
        "subject: person_id set, subject differs from the person's": _count(
            conn, "person_id IS NOT NULL AND subject_id IS DISTINCT FROM (SELECT p.subject_id FROM people p WHERE p.id = memories.person_id)"),
        "subject: cat_id set, subject differs from the cat's": _count(
            conn, "person_id IS NULL AND cat_id IS NOT NULL AND subject_id IS DISTINCT FROM "
                  "(SELECT c.subject_id FROM cats c WHERE c.id = memories.cat_id)"),
        "subject: related_person_id differs from related_subject_id": _count(
            conn, "(related_person_id IS NOT NULL AND related_subject_id IS DISTINCT FROM "
                  "(SELECT p.subject_id FROM people p WHERE p.id = memories.related_person_id)) "
                  "OR (related_person_id IS NULL AND related_subject_id IS NOT NULL)"),
    }


def source_checks(conn) -> Dict[str, int]:
    has = HAS_SOURCE.replace("m.", "memories.")
    out = {"sources: a fact with source columns and no source row": _count(
        conn, f"{has} AND NOT EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = memories.id)")}
    diff = 0
    fields = ("platform", "chat_id", "message_date", "quote", "quote_author")
    for r in conn.execute(text(
            "SELECT m.id, m.source_quote, m.source_chat_id, m.source_message_date, m.quote_author, m.source_platform, m.import_sources "
            f"FROM memories m WHERE {HAS_SOURCE} AND EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = m.id)")).fetchall():
        want = rows_of(r)
        src = conn.execute(text("SELECT platform, chat_id, message_date, quote, quote_author, import_batch FROM fact_sources "
                                "WHERE fact_id = :i ORDER BY id"), {"i": r.id}).fetchall()
        # the first row carries the quote, the day, the chat; an import batch of a LATER repeat is a row of its own, so batches are
        # compared as a set and never as a part of the first row
        first_ok = not want or any(all(dict(s._mapping)[k] == want[0][k] for k in fields) for s in src[:1])
        batches_ok = set(r.import_sources or []) <= {s.import_batch for s in src}
        if not (first_ok and batches_ok):
            diff += 1
    out["sources: the source rows differ from the columns"] = diff
    # the other direction: an erased fact (empty text) must keep no source row (#481)
    out["sources: an erased fact that still has a source row"] = _count(
        conn, "fact_text = '' AND EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = memories.id)")
    return out


def info(conn) -> Dict[str, int]:
    old_current = "(review_status = 'confirmed' AND NOT is_archived AND is_current AND fact_text <> '')"
    return {
        "current by the old flags, not by the new definition": _count(conn, f"{old_current} AND NOT {current_sql()}"),
        "facts in total": _count(conn, "TRUE"),
    }


def run() -> Tuple[Dict[str, int], Dict[str, int]]:
    with _engine().connect() as conn:
        checks: Dict[str, int] = {}
        for part in (status_checks, subject_checks, source_checks):
            checks.update(part(conn))
        return checks, info(conn)


def main(argv: Optional[list] = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args(argv)
    checks, extra = run()
    for k, n in checks.items():
        print(f"{k}: {n} — {'совпало' if n == 0 else 'НЕ совпало'}")
    for k, n in extra.items():
        print(f"инфо: {k}: {n}")
    bad: List[str] = [k for k, n in checks.items() if n]
    print("итог:", "совпало" if not bad else f"НЕ совпало ({len(bad)} из {len(checks)})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
