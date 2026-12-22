#!/usr/bin/env python3
"""scripts/fact_text_fix.py — replaces the text of ONE live fact and gives it a fresh vector.

    echo "new text" | python -m scripts.fact_text_fix --id N                  dry run (default): checks, lengths, price; writes nothing
    echo "new text" | python -m scripts.fact_text_fix --id N --apply          WRITES: only after the owner's «go apply» and a dump
    python -m scripts.fact_text_fix --id N --undo                             puts the old text back (and its vector)

The new text comes on stdin, so it never lands in a file of the repository or in a log. The old text is kept in `data/` (a volume,
mode 600) for `--undo`. Only lengths and ids are printed. The one paid call is one Voyage embedding of one short text (a few cents of a cent)."""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.data_paths import data_db_path  # noqa: E402
from core.memory_rag import _embed_text, index_memory  # noqa: E402

LIVE = "is_current AND NOT is_archived AND merged_into IS NULL"


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _backup_path(fact_id: int) -> str:
    return data_db_path(f"fact_text_fix_{fact_id}.was")


def _row(conn, fact_id: int):
    return conn.execute(text(f"SELECT id, fact_text, related_to, category, person_id FROM memories WHERE id = :i AND {LIVE}"),
                        {"i": fact_id}).first()


def fix(fact_id: int, new_text: str, write: bool) -> dict:
    new_text = (new_text or "").strip()
    if not new_text:
        raise SystemExit("ERROR: the new text is empty")
    with _engine().begin() as conn:
        r = _row(conn, fact_id)
        if r is None:
            raise SystemExit("ERROR: no live fact with this id")
        out = {"id": fact_id, "old chars": len(r.fact_text), "new chars": len(new_text), "same": r.fact_text.strip() == new_text}
        if write and not out["same"]:
            path = _backup_path(fact_id)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(r.fact_text)
            conn.execute(text("UPDATE memories SET fact_text = :t, updated_at = now() WHERE id = :i"), {"t": new_text, "i": fact_id})
            out["embed_text"] = _embed_text(new_text, r.related_to or "", r.category or "", r.person_id)
    return out


def undo(fact_id: int) -> dict:
    path = _backup_path(fact_id)
    if not os.path.exists(path):
        raise SystemExit("ERROR: no saved old text for this id")
    with open(path, encoding="utf-8") as fh:
        old = fh.read()
    with _engine().begin() as conn:
        r = _row(conn, fact_id)
        if r is None:
            raise SystemExit("ERROR: no live fact with this id")
        conn.execute(text("UPDATE memories SET fact_text = :t, updated_at = now() WHERE id = :i"), {"t": old, "i": fact_id})
        embed_text = _embed_text(old, r.related_to or "", r.category or "", r.person_id)
    return {"id": fact_id, "restored chars": len(old), "vector": index_memory(str(fact_id), embed_text)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--id", type=int, required=True)
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="put the old text back")
    a = ap.parse_args(argv)
    if a.undo:
        print(undo(a.id))
        return 0
    out = fix(a.id, sys.stdin.read(), a.apply)
    embed_text = out.pop("embed_text", None)
    for k, v in out.items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано. Платный вызов при --apply один: эмбеддинг одного короткого текста (~$0.000003).")
        return 0
    if embed_text:
        print(f"вектор: {'обновлён' if index_memory(str(a.id), embed_text) else 'НЕ обновлён (старый остался; повтори позже)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
