#!/usr/bin/env python3
"""scripts/memory_status_move.py — every old fact gets its status as a lookup (#423, ADR-0058 section 2).

    python -m scripts.memory_status_move           dry run (default): counts only, writes nothing
    python -m scripts.memory_status_move --apply   WRITES: only after the owner's «go apply» and a dump of `memories`
    python -m scripts.memory_status_move --undo    puts back exactly what the newest manifest holds

What it writes, only into rows that have no value yet (a second run changes nothing): `memories.status_id`, the lookup status of `review_status` +
`is_archived` (a row written after the migration gets it from a trigger). Nothing else: the old columns stay, and the owner's lock column is not touched: it
has no data to move, it is false everywhere until her hand sets it. Nothing here prints a fact text: only counts and «совпало / не совпало».
`--apply` first saves a manifest in `data/` (mode 600) with the ids written; `--undo` clears exactly those.
After `--apply` the status of every fact is compared with its flags."""
from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.data_paths import data_dir  # noqa: E402

_STATUS_SQL = ("(SELECT id FROM memory_statuses WHERE code = CASE WHEN memories.is_archived THEN 'archived' "
               "ELSE COALESCE(NULLIF(memories.review_status, ''), 'confirmed') END)")


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _manifest_dir() -> str:
    return data_dir()


def _manifests() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "memory_status_move_*.json")))


def plan() -> dict:
    with _engine().connect() as c:
        ids = [r[0] for r in c.execute(text("SELECT id FROM memories WHERE status_id IS NULL ORDER BY id"))]
        owners = c.execute(text("SELECT count(DISTINCT user_id) FROM memories WHERE status_id IS NULL")).scalar_one()
    return {"ids": ids, "manifest": None, "stats": {"owners with facts to move": owners, "facts that get a status": len(ids)}}


def _write_manifest(data: dict) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"memory_status_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path


def apply(write: bool) -> dict:
    p = plan()
    if not write or not p["ids"]:
        return p
    p["manifest"] = _write_manifest({"status": p["ids"]})
    with _engine().begin() as c:
        c.execute(text(f"UPDATE memories SET status_id = {_STATUS_SQL} WHERE id = ANY(:i) AND status_id IS NULL"), {"i": p["ids"]})
    return p


def undo() -> dict:
    files = _manifests()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    with open(files[-1], encoding="utf-8") as fh:
        man = json.load(fh)
    with _engine().begin() as c:
        n = c.execute(text("UPDATE memories SET status_id = NULL WHERE id = ANY(:i)"), {"i": man["status"]}).rowcount if man["status"] else 0
    os.rename(files[-1], files[-1] + ".undone")
    return {"statuses cleared": n}


def verify() -> Dict[str, bool]:
    """The status of every fact against its flags. → {check: same}."""
    with _engine().connect() as c:
        q = lambda cond: c.execute(text(f"SELECT count(*) FROM memories WHERE {cond}")).scalar_one()   # noqa: E731
        bad = {"facts without a status": q("status_id IS NULL"), "status != flags": q(f"status_id IS DISTINCT FROM {_STATUS_SQL}")}
    return {k: v == 0 for k, v in bad.items()}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="clear what the last move wrote")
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
    print(f"манифест для отката: {os.path.basename(p['manifest']) if p['manifest'] else 'нечего переносить'}")
    res = verify()
    for k, same in res.items():
        print(f"сверка {k}: {'совпало' if same else 'НЕ совпало'}")
    return 0 if all(res.values()) else 3


if __name__ == "__main__":
    sys.exit(main())
