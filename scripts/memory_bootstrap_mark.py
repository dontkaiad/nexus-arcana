#!/usr/bin/env python3
"""scripts/memory_bootstrap_mark.py — files facts into a section and/or sets the mark «offered only to a direct question» (#467).

    python -m scripts.memory_bootstrap_mark --user-id U --ids 1,2 --section about.who       dry run (default): counts only
    python -m scripts.memory_bootstrap_mark --user-id U --ids 3 --hide --apply               WRITES: only after the owner's «go apply»
    python -m scripts.memory_bootstrap_mark --undo                                           puts back what the newest manifest holds

`--hide` sets `offer_unasked = false` (the first call of an agent never offers the fact; a direct question finds it), `--show`
sets it back to true. The ids come from the command line, never from the repository. Nothing here prints a fact text.
`--apply` saves the previous section and mark of each fact in `data/` (mode 600); `--undo` restores exactly those."""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.data_paths import data_dir  # noqa: E402
from core.repos import pg_memory_taxonomy_repo as repo  # noqa: E402


def _manifest_dir() -> str:
    return data_dir()


def _manifests() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "memory_bootstrap_mark_*.json")))


def plan(user_id: str, ids: List[int], section: Optional[str], offer: Optional[bool]) -> dict:
    found = repo.marks(user_id, ids)
    missing = sorted(set(ids) - {r[0] for r in found})
    sid = None
    if section:
        known = repo.sections()
        if section not in known:
            raise SystemExit(f"ERROR: no such section {section!r}")
        sid = known[section].id
    new = [(i, sid if sid is not None else s, o if offer is None else offer) for i, s, o in found]
    changed = [n for n, old in zip(new, found) if (n[1], n[2]) != (old[1], old[2])]
    return {"old": found, "new": changed, "missing": missing}


def apply(user_id: str, p: dict) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"memory_bootstrap_mark_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    changed = {n[0] for n in p["new"]}
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
        json.dump({"user_id": user_id, "old": [list(r) for r in p["old"] if r[0] in changed]}, fh)
    try:
        repo.set_marks(user_id, p["new"])
    except Exception:
        os.remove(path)
        raise
    return path


def undo() -> int:
    files = _manifests()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    with open(files[-1], encoding="utf-8") as fh:
        man = json.load(fh)
    n = repo.set_marks(man["user_id"], [tuple(r) for r in man["old"]])
    os.rename(files[-1], files[-1] + ".undone")
    return n


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user-id")
    ap.add_argument("--ids", help="comma-separated fact ids")
    ap.add_argument("--section", help="topic.section the facts go to, e.g. about.who")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--hide", action="store_true", help="offer_unasked = false")
    g.add_argument("--show", action="store_true", help="offer_unasked = true")
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply»")
    ap.add_argument("--undo", action="store_true")
    a = ap.parse_args(argv)
    if a.undo:
        print(f"rows put back: {undo()}")
        return 0
    if not (a.user_id and a.ids) or not (a.section or a.hide or a.show):
        ap.error("--user-id, --ids and one of --section / --hide / --show are required")
    ids = [int(x) for x in a.ids.split(",") if x.strip()]
    p = plan(a.user_id, ids, a.section, True if a.show else False if a.hide else None)
    print(f"facts asked: {len(ids)}, found: {len(p['old'])}, not found: {len(p['missing'])}, to change: {len(p['new'])}")
    if not a.apply:
        print("DRY RUN: nothing written.")
        return 0
    print(f"manifest: {os.path.basename(apply(a.user_id, p))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
