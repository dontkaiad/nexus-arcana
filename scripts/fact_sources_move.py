#!/usr/bin/env python3
"""scripts/fact_sources_move.py — the source columns of a fact move to `fact_sources` (#422, ADR-0058 section 5).

    python -m scripts.fact_sources_move           dry run (default): counts only, writes nothing
    python -m scripts.fact_sources_move --apply   WRITES: only after the owner's «go apply» and a dump of `memories` + `fact_sources`
    python -m scripts.fact_sources_move --undo    deletes ONLY the source rows this move created

What moves: for every fact with `source_quote`, `source_chat_id`, `source_message_date`, `quote_author`, `source_platform` or
`import_sources`: one source row with the quote, the chat, the day, the author, the platform and the first import project; one more row
(the project only) for every other project of `import_sources`. A fact that already has any source row is left alone (the write path
or an earlier run did it). The old columns are NOT changed and stay as they are until step 7.
Nothing here prints a text: only counts and «совпало / не совпало». `--apply` first saves a manifest in `data/` (a volume, mode 600): the
ids of the rows it created; `--undo` deletes exactly those. After `--apply` every moved fact is read back from `fact_sources` and compared
with its columns.
"""
from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.data_paths import data_dir  # noqa: E402

HAS_SOURCE = ("(NULLIF(btrim(m.source_quote), '') IS NOT NULL OR m.source_chat_id IS NOT NULL OR m.source_message_date IS NOT NULL "
              "OR NULLIF(btrim(m.quote_author), '') IS NOT NULL OR NULLIF(btrim(m.source_platform), '') IS NOT NULL "
              "OR COALESCE(cardinality(m.import_sources), 0) > 0)")


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def candidates(conn) -> List:
    return conn.execute(text(
        "SELECT m.id, m.user_id, m.source_quote, m.source_chat_id, m.source_message_date, m.quote_author, m.source_platform, "
        f"m.import_sources FROM memories m WHERE {HAS_SOURCE} "
        "AND NOT EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = m.id) ORDER BY m.id")).fetchall()


def rows_of(r) -> List[dict]:
    projects = list(r.import_sources or [])
    first = {"platform": (r.source_platform or "").strip() or None, "chat_id": r.source_chat_id, "message_date": r.source_message_date,
             "quote": (r.source_quote or "").strip() or None, "quote_author": (r.quote_author or "").strip() or None,
             "import_batch": projects[0] if projects else None}
    out = [first] if any(v is not None for v in first.values()) else []
    out += [{"platform": None, "chat_id": None, "message_date": None, "quote": None, "quote_author": None, "import_batch": p}
            for p in projects[1:]]
    return out


def plan(conn) -> dict:
    cands = candidates(conn)
    n_rows = sum(len(rows_of(r)) for r in cands)
    already = conn.execute(text(f"SELECT count(*) FROM memories m WHERE {HAS_SOURCE} "
                                "AND EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = m.id)")).scalar_one()
    return {"cands": cands, "stats": {"facts with source columns, no source rows yet": len(cands), "source rows to create": n_rows,
                                      "facts already with source rows (left alone)": already}}


def _manifest_dir() -> str:
    return data_dir()


def _manifest_files() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "fact_sources_move_*.json")))


def _write_manifest(ids: List[int]) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"fact_sources_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"created": ids}, fh)
    return path


def apply(write: bool) -> dict:
    manifest = None
    created: List[int] = []
    try:
        with _engine().begin() as conn:
            p = plan(conn)
            if write:
                for r in p["cands"]:
                    for row in rows_of(r):
                        created.append(int(conn.execute(text(
                            "INSERT INTO fact_sources (fact_id, user_id, platform, chat_id, message_date, quote, quote_author, import_batch) "
                            "VALUES (:f, :u, :platform, :chat_id, :message_date, :quote, :quote_author, :import_batch) RETURNING id"),
                            {"f": r.id, "u": r.user_id, **row}).scalar_one()))
                manifest = _write_manifest(created)          # before the commit: no manifest, no change
    except Exception:
        if manifest and os.path.exists(manifest):
            os.remove(manifest)
        raise
    p["manifest"] = manifest
    p["created"] = created
    return p


def undo() -> dict:
    files = _manifest_files()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    path = files[-1]
    with open(path, encoding="utf-8") as fh:
        ids = json.load(fh)["created"]
    with _engine().begin() as conn:
        n = conn.execute(text("DELETE FROM fact_sources WHERE id = ANY(:i)"), {"i": ids}).rowcount if ids else 0
    os.rename(path, path + ".undone")
    return {"source rows deleted": n}


def verify(fact_ids: List[int]) -> Tuple[int, int]:
    """Reads every moved fact back from `fact_sources` and compares with its columns. → (same, different)."""
    same = diff = 0
    with _engine().connect() as conn:
        for fid in fact_ids:
            r = conn.execute(text(
                "SELECT source_quote, source_chat_id, source_message_date, quote_author, source_platform, import_sources "
                "FROM memories WHERE id = :i"), {"i": fid}).first()
            src = conn.execute(text("SELECT platform, chat_id, message_date, quote, quote_author, import_batch FROM fact_sources "
                                    "WHERE fact_id = :i ORDER BY id"), {"i": fid}).fetchall()
            want = rows_of(r)
            ok = len(src) == len(want) and all(
                dict(s._mapping) == w for s, w in zip(src, want))
            same, diff = (same + 1, diff) if ok else (same, diff + 1)
    return same, diff


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="delete the source rows the last move created")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    if a.undo:
        print(undo())
        return 0
    p = apply(a.apply)
    for k, v in p["stats"].items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано.")
        return 0
    print(f"манифест для отката: {os.path.basename(p['manifest'])}")
    same, diff = verify([r.id for r in p["cands"]])
    print(f"сверка (источники каждого факта против колонок): совпало {same}, не совпало {diff}")
    return 0 if diff == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
