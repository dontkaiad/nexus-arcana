#!/usr/bin/env python3
"""scripts/memory_audience_move.py — every fact gets its audience and its status as a lookup (#423, ADR-0058 sections 2 and 4).

    python -m scripts.memory_audience_move           dry run (default): counts only, writes nothing
    python -m scripts.memory_audience_move --apply   WRITES: only after the owner's «go apply» and a dump of `memories`
    python -m scripts.memory_audience_move --undo    puts back exactly what the newest manifest holds

What it writes, only into rows that have no value yet (a value set by hand is never touched; a second run changes nothing):
  `audience_id` — DERIVED from the rules the readers run today (`core/memory_audience.py`): a fact the kai-mcp token sees is `agents`; one that
                  the sitter also sees (`cat_blocks.sitter_sql`) is `sitter`; the rest is `owner`. Nobody gains or loses a view by this.
  `status_id`   — the lookup status of `review_status` + `is_archived` (new rows get it from a trigger).
Old columns are not touched. `--apply` refuses to start when a fact is open to the sitter but closed to the token (the ladder owner < agents < sitter
cannot say that; the owner decides what to do with such facts). Nothing here prints a fact text: only counts and «совпало / не совпало».
`--apply` first saves a manifest in `data/` (mode 600): the ids written, by audience and for the status; `--undo` clears exactly those.
After `--apply` the new answer of every reader is compared with the old rule on every fact."""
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

from core import cat_blocks, memory_audience as aud  # noqa: E402
from core.data_paths import data_dir  # noqa: E402

_STATUS_SQL = ("(SELECT id FROM memory_statuses WHERE code = CASE WHEN memories.is_archived THEN 'archived' "
               "ELSE COALESCE(NULLIF(memories.review_status, ''), 'confirmed') END)")


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _manifest_dir() -> str:
    return data_dir()


def _manifests() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "memory_audience_move_*.json")))


def owners(c) -> List[str]:
    return [r[0] for r in c.execute(text("SELECT DISTINCT user_id FROM memories WHERE audience_id IS NULL OR status_id IS NULL ORDER BY 1"))]


def sitter_not_agents(c, user_id: str) -> int:
    """Facts the sitter reads today and the token does not: they cannot be put on the ladder as they are."""
    params: dict = {"u": user_id}
    agents = "TRUE " + aud._scope(user_id).sql(params, user_id, with_audience=False)
    return c.execute(text(f"SELECT count(*) FROM memories WHERE user_id = :u AND {cat_blocks.sitter_sql(with_audience=False)} "
                          f"AND NOT ({agents})"), params).scalar_one()


def plan() -> dict:
    with _engine().connect() as c:
        users = owners(c)
        groups: Dict[str, Dict[str, List[int]]] = {u: aud.plan(c, u) for u in users}
        no_status = {u: [r[0] for r in c.execute(text("SELECT id FROM memories WHERE user_id = :u AND status_id IS NULL ORDER BY id"), {"u": u})]
                     for u in users}
        blocked = sum(sitter_not_agents(c, u) for u in users)
    stats = {"owners with facts to move": len(users)}
    for code in aud.CODES:
        stats[f"facts that get audience {code}"] = sum(len(g[code]) for g in groups.values())
    stats["facts that get a status"] = sum(len(v) for v in no_status.values())
    stats["open to the sitter but closed to the token (blocks --apply)"] = blocked
    return {"users": users, "groups": groups, "no_status": no_status, "blocked": blocked, "stats": stats}


def _write_manifest(data: dict) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"memory_audience_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path


def apply(write: bool) -> dict:
    p = plan()
    p["manifest"] = None
    if not write:
        return p
    if p["blocked"]:
        raise SystemExit("ERROR: some facts are open to the sitter but closed to the token; nothing written. The owner decides first.")
    manifest = {"audience": {code: [i for g in p["groups"].values() for i in g[code]] for code in aud.CODES},
                "status": [i for v in p["no_status"].values() for i in v]}
    p["manifest"] = _write_manifest(manifest)
    with _engine().begin() as c:
        for u in p["users"]:
            aud.write(c, u, p["groups"][u])
            c.execute(text(f"UPDATE memories SET status_id = {_STATUS_SQL} WHERE user_id = :u AND status_id IS NULL"), {"u": u})
    return p


def undo() -> dict:
    files = _manifests()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    with open(files[-1], encoding="utf-8") as fh:
        man = json.load(fh)
    n = m = 0
    with _engine().begin() as c:
        for code, ids in man["audience"].items():
            if ids:
                n += c.execute(text("UPDATE memories SET audience_id = NULL WHERE id = ANY(:i) AND audience_id = "
                                    "(SELECT id FROM memory_audiences WHERE code = :c)"), {"i": ids, "c": code}).rowcount
        if man["status"]:
            m = c.execute(text("UPDATE memories SET status_id = NULL WHERE id = ANY(:i)"), {"i": man["status"]}).rowcount
    os.rename(files[-1], files[-1] + ".undone")
    return {"audiences cleared": n, "statuses cleared": m}


def moved_ids(p: dict) -> List[int]:
    return sorted({i for g in p["groups"].values() for ids in g.values() for i in ids})


def verify(users: List[str], moved: Optional[List[int]] = None) -> Dict[str, bool]:
    """The answer of the new rule against the old one on the facts this move wrote (a value set by hand before is the owner's decision and is not
    compared); the empty-value checks cover every fact. → {check: same}."""
    bad = {"facts without an audience": 0, "facts without a status": 0, "token: old rule != audience": 0,
           "sitter: old rule != audience": 0, "status != flags": 0}
    with _engine().connect() as c:
        for u in users:
            params: dict = {"u": u}
            only = ""
            if moved is not None:
                params["moved"] = moved
                only = " AND id = ANY(:moved)"
            closed = aud._closed_sql(params)
            agents = "TRUE " + aud._scope(u).sql(params, u, with_audience=False)
            rank = lambda code: (f"memories.audience_id IN (SELECT id FROM memory_audiences WHERE rank >= "          # noqa: E731
                                 f"(SELECT rank FROM memory_audiences WHERE code = '{code}'))")
            q = lambda cond: c.execute(text(f"SELECT count(*) FROM memories WHERE user_id = :u AND {cond}"), params).scalar_one()   # noqa: E731
            bad["facts without an audience"] += q("audience_id IS NULL")
            bad["facts without a status"] += q("status_id IS NULL")
            bad["token: old rule != audience"] += q(f"NOT ({closed}) AND (COALESCE(({agents}), false) <> COALESCE(({rank('agents')}), false)){only}")
            bad["sitter: old rule != audience"] += q(f"NOT ({closed}) AND (COALESCE((({agents}) AND {cat_blocks.sitter_sql(with_audience=False)}), false) "
                                                     f"<> COALESCE(({rank('sitter')}), false)){only}")
            bad["status != flags"] += q(f"status_id IS DISTINCT FROM {_STATUS_SQL}")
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
    print(f"манифест для отката: {os.path.basename(p['manifest'])}")
    res = verify(p["users"], moved_ids(p))
    for k, same in res.items():
        print(f"сверка {k}: {'совпало' if same else 'НЕ совпало'}")
    return 0 if all(res.values()) else 3


if __name__ == "__main__":
    sys.exit(main())
