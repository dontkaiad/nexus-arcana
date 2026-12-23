#!/usr/bin/env python3
"""scripts/memory_inbox_move.py — everything that waits for the owner gets its card in `memory_proposals` (#422, ADR-0058 section 6).

    python -m scripts.memory_inbox_move           dry run (default): counts only, writes nothing
    python -m scripts.memory_inbox_move --apply   WRITES: only after the owner's «go apply» and a dump of `memory_proposals`
    python -m scripts.memory_inbox_move --undo    deletes ONLY the cards this move created

What gets a card: an imported fact on review, a cleanup card, an agent's guess, a fact marked «looks like fact N», a fact the bot took out
of a dialogue and that waits for a check, a cluster of repeated statements that can still be applied — each as it stands now (open).
An open cluster whose facts are already archived or merged (#424) gets no card; the dry run counts those apart. What is already decided gets none: a decided fact, card or cluster stays decided, nothing comes
back for a second review. The facts and the old cards are NOT changed. A card holds ids, never texts.
Nothing here prints a text: only counts and «совпало / не совпало». `--apply` first saves a manifest in `data/` (a volume, mode 600): the ids of
the cards it created; `--undo` deletes exactly those. After `--apply` the number of open cards of every kind is compared with the number of
open items counted from the old state.
"""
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
from core.repos import pg_memory_inbox_repo as inbox  # noqa: E402


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def owners(conn) -> List[str]:
    return [r[0] for r in conn.execute(text(
        "SELECT user_id FROM memories WHERE review_status = 'pending' AND NOT is_archived "
        "UNION SELECT user_id FROM memory_cleanup_groups WHERE status = 'open' "
        "UNION SELECT user_id FROM memory_clusters WHERE status = 'open' ORDER BY 1"))]


def plan() -> dict:
    """Per owner: the open items, the cards they already have, what would be created."""
    eng = _engine()
    with eng.connect() as conn:
        users = owners(conn)
        refs = {r.ref for r in conn.execute(text("SELECT ref FROM memory_proposals WHERE ref IS NOT NULL"))}
        items = {u: inbox._items(conn, u) for u in users}
    per_kind = {k: 0 for k in inbox.KINDS}
    new = {k: 0 for k in inbox.KINDS}
    stale = sum(inbox.stale_clusters(u) for u in users)
    for u, its in items.items():
        for i in its:
            per_kind[i["kind"]] += 1
            if i["ref"] not in refs:
                new[i["kind"]] += 1
    stats = {"owners with something waiting": len(users)}
    for k in inbox.KINDS:
        stats[f"open {k}"] = per_kind[k]
    stats["stale open clusters of repeats (their facts are archived or merged): no card"] = stale
    stats["cards to create"] = sum(new.values())
    return {"users": users, "expected": per_kind, "stats": stats}


def _manifest_dir() -> str:
    return data_dir()


def _manifest_files() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "memory_inbox_move_*.json")))


def _write_manifest(ids: List[int]) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"memory_inbox_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"created": ids}, fh)
    return path


def apply(write: bool) -> dict:
    p = plan()
    p["manifest"] = None
    if not write:
        return p
    with _engine().connect() as conn:
        before = {r.id for r in conn.execute(text("SELECT id FROM memory_proposals WHERE ref IS NOT NULL"))}
    for u in p["users"]:
        inbox.reconcile(u)
    with _engine().connect() as conn:
        after = {r.id for r in conn.execute(text("SELECT id FROM memory_proposals WHERE ref IS NOT NULL"))}
    p["manifest"] = _write_manifest(sorted(after - before))
    return p


def undo() -> dict:
    files = _manifest_files()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    path = files[-1]
    with open(path, encoding="utf-8") as fh:
        ids = json.load(fh)["created"]
    with _engine().begin() as conn:
        n = conn.execute(text("DELETE FROM memory_proposals WHERE id = ANY(:i) AND ref IS NOT NULL"), {"i": ids}).rowcount if ids else 0
    os.rename(path, path + ".undone")
    return {"cards deleted": n}


def verify(users: List[str], expected: Dict[str, int]) -> Dict[str, bool]:
    """The open cards of every kind against the open items counted from the old state. → {kind: same}."""
    cards = {k: 0 for k in inbox.KINDS}
    for u in users:
        for k, n in inbox.open_cards(u).items():
            cards[k] += n
    return {k: cards[k] == expected[k] for k in inbox.KINDS}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="delete the cards the last move created")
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
    res = verify(p["users"], p["expected"])
    for k, same in res.items():
        print(f"сверка {k}: {'совпало' if same else 'НЕ совпало'}")
    return 0 if all(res.values()) else 3


if __name__ == "__main__":
    sys.exit(main())
