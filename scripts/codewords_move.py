#!/usr/bin/env python3
"""scripts/codewords_move.py — the Arcana codeword dictionary leaves memory for `arcana_codewords` (#421, ADR-0058 section 7).

    python -m scripts.codewords_move                 dry run (default): counts only, writes nothing
    python -m scripts.codewords_move --apply         WRITES: only after the owner's «go apply» and a dump
    python -m scripts.codewords_move --undo          puts back ONLY the rows this move archived and removes ONLY the words it created

What moves: the live memory rows of the category «🎭 Фигуранты» (read the way the session parser reads them). A word the table
already has is kept (a newer write wins). The old rows are archived; so are the switched-off old rows (not copied). Rows that do
not read as «word = meaning» are left alone and counted. The words and meanings name real people: nothing here prints one, only
counts and «совпало / не совпало». `--apply` saves a manifest in `data/` (mode 600) before the commit; `--undo` reads the newest
unused one. After `--apply` the dictionary the session parser reads is asked again and compared with its answer from before.

AFTER STEP 4 of #421 (the readers no longer fall back to the old memory rows; the trigger `memories_reserved_guard` refuses a live
row with these keys): `--undo` does NOT give a working rollback. It cannot un-archive a row (the guard refuses it) and nothing
would read the row if it did. A rollback needs the code before step 4 and the migration `e2a4c6b8d0f3` downgraded first. The
script is kept as the record of how the rows were moved; `--apply` has nothing left to move.
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core import codewords  # noqa: E402
from core.data_paths import data_dir  # noqa: E402


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _rows(conn, live: bool) -> List[dict]:
    flag = "is_current AND NOT is_archived" if live else "NOT is_current AND NOT is_archived"
    return [dict(r._mapping) for r in conn.execute(text(
        f"SELECT id, key_name, related_to, fact_text, user_id FROM memories WHERE category = :c AND {flag} ORDER BY id"),
        {"c": codewords.CATEGORY})]


def plan(conn) -> dict:
    live, old = _rows(conn, True), _rows(conn, False)
    want, left, archive = [], 0, []
    for r in live:
        e = codewords.split_fact(r["fact_text"], r["key_name"] or r["related_to"])
        if e is None:
            left += 1
            continue
        want.append({"user_id": r["user_id"] or "", "entry": e})
        archive.append(r["id"])
    have = {(r.user_id, r.word) for r in conn.execute(text("SELECT user_id, word FROM arcana_codewords"))}
    write = [w for w in want if (w["user_id"], w["entry"].word) not in have]
    return {"write": write, "archive": archive + [r["id"] for r in old], "stats": {
        "live old rows": len(live), "words to write": len(write), "words already in the table (kept)": len(want) - len(write),
        "live rows left alone (do not read as «word = meaning»)": left, "live rows to archive": len(archive),
        "switched-off old rows to archive (not copied)": len(old)}}


def _manifest_dir() -> str:
    return data_dir()


def _manifest_files() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "codewords_move_*.json")))


def apply(write: bool) -> dict:
    manifest = None
    try:
        with _engine().begin() as conn:
            p = plan(conn)
            if write:
                created = []
                for w in p["write"]:
                    e = w["entry"]
                    created.append(conn.execute(text(
                        "INSERT INTO arcana_codewords (user_id, word, meaning) VALUES (:u, :w, :m) "
                        "ON CONFLICT (user_id, word) DO NOTHING RETURNING id"), {"u": w["user_id"], "w": e.word, "m": e.meaning}).scalar())
                if p["archive"]:
                    conn.execute(text("UPDATE memories SET is_archived = true WHERE id = ANY(:ids)"), {"ids": p["archive"]})
                os.makedirs(_manifest_dir(), exist_ok=True)
                manifest = os.path.join(_manifest_dir(), f"codewords_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
                with os.fdopen(os.open(manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
                    json.dump({"archived": p["archive"], "words": [i for i in created if i]}, fh)   # before the commit
    except Exception:
        if manifest and os.path.exists(manifest):
            os.remove(manifest)
        raise
    p["manifest"] = manifest
    return p


def undo() -> dict:
    files = _manifest_files()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    with open(files[-1], encoding="utf-8") as fh:
        man = json.load(fh)
    with _engine().begin() as conn:
        removed = kept = 0
        for i in man["words"]:
            n = conn.execute(text("DELETE FROM arcana_codewords WHERE id = :i AND updated_at = created_at"), {"i": i}).rowcount
            removed, kept = removed + n, kept + (1 - n)
        back = 0
        if man["archived"]:
            back = conn.execute(text("UPDATE memories SET is_archived = false WHERE id = ANY(:ids) AND is_archived"),
                                {"ids": man["archived"]}).rowcount
    os.rename(files[-1], files[-1] + ".undone")
    return {"rows put back": back, "words removed": removed, "words kept (edited since)": kept}


async def snapshot(user_ids: List[str]) -> dict:
    """What the session parser reads now: the prompt block per owner, normalised as sorted lines."""
    from core.memory import figurant_prompt_block, get_figurant_facts
    out = {}
    for u in user_ids:
        facts = await get_figurant_facts(u)
        out[u] = (sorted(facts), figurant_prompt_block(sorted(facts)))
    return out


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    if a.undo:
        print(undo())
        return 0
    with _engine().connect() as conn:
        owners = sorted({r["user_id"] or "" for r in _rows(conn, True)})
    before = asyncio.run(snapshot(owners)) if a.apply else None
    p = apply(a.apply)
    for k, v in p["stats"].items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано.")
        return 0
    print(f"манифест для отката: {os.path.basename(p['manifest'])}")
    after = asyncio.run(snapshot(owners))
    same = sum(1 for u in before if before[u] == after.get(u))
    print(f"сверка, словарь для разбора сессий: {'совпало' if same == len(before) else 'НЕ совпало'} ({same} из {len(before)})")
    return 0 if same == len(before) else 3


if __name__ == "__main__":
    sys.exit(main())
