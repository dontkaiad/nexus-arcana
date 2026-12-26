#!/usr/bin/env python3
"""scripts/memory_rules_refile.py — the rules about how to treat the owner move to «Общение» (#638).

    python -m scripts.memory_rules_refile                 dry run (default): ids and sections, writes nothing
    python -m scripts.memory_rules_refile --show          the dry run with the texts, for the owner's eyes only
    python -m scripts.memory_rules_refile --apply         WRITES: only after the owner's «go apply»
    python -m scripts.memory_rules_refile --apply --only 1,2   only these ids of the dry run
    python -m scripts.memory_rules_refile --undo          puts back what the newest manifest holds

Only `section_id` changes. `--apply` first saves a manifest in `data/` (mode 600) with the old section of every fact."""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import memory_shelf  # noqa: E402
from core import memory_taxonomy as taxonomy  # noqa: E402
from core.config import config  # noqa: E402
from core.data_paths import data_dir  # noqa: E402
from core.memory_mcp_scope import TrustedScope  # noqa: E402
from core.repos import pg_memory_taxonomy_repo as repo  # noqa: E402
from core.user_manager import get_user_id  # noqa: E402


def plan(user_id: str) -> list:
    """[(id, text, from, to)] for the facts outside «Общение» that are rules about how to treat the owner."""
    topics = sorted({s.topic for s in repo.sections().values() if s.subject == taxonomy.SELF} - {"communication"})
    facts = memory_shelf.fetch(user_id, memory_shelf.Subject("self"), TrustedScope.from_setting(""), topics)
    found = []
    for f in sorted(facts, key=lambda f: f.id):
        to = taxonomy.behaviour_rule(f.text)
        if to:
            found.append((f.id, f.text, f"{f.topic}.{f.section}", to))
    return found


def _manifests() -> list:
    return sorted(glob.glob(os.path.join(data_dir(), "memory_rules_refile_*.json")))


def _put(user_id: str, wanted: list) -> int:
    """[(id, «тема.раздел»)] → written; returns how many facts lie there afterwards."""
    sections = repo.sections()
    for fact_id, code in wanted:
        repo.set_section(user_id, fact_id, sections[code].id)
    return sum((repo.section_of(user_id, i) or ("",))[0] == code for i, code in wanted)


def apply(user_id: str, moves: list) -> int:
    if not moves:
        return 0
    os.makedirs(data_dir(), exist_ok=True)
    path = os.path.join(data_dir(), f"memory_rules_refile_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
        json.dump({"user_id": user_id, "moved": [[i, was] for i, _, was, _ in moves]}, fh)
    return _put(user_id, [(i, to) for i, _, _, to in moves])


def undo() -> tuple:
    """(put back, held by the newest manifest); (0, 0) when there is none."""
    if not _manifests():
        return 0, 0
    with open(_manifests()[-1], encoding="utf-8") as fh:
        data = json.load(fh)
    return _put(data["user_id"], [(i, was) for i, was in data["moved"]]), len(data["moved"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--undo", action="store_true")
    args = parser.parse_args()
    if args.undo:
        done, held = undo()
        print(f"put back {done} of {held}: " + ("match" if held and done == held else "NO MATCH" if held else "no manifest"))
        return
    only = {int(x) for x in args.only.split(",") if x.strip()}
    owners = {asyncio.run(get_user_id(t)) for t in config.allowed_ids} - {None, ""}
    for user_id in sorted(owners):
        moves = [m for m in plan(user_id) if not only or m[0] in only]
        for fact_id, fact, was, to in moves:
            print(f"#{fact_id}: {was} -> {to}" + (f" | {fact}" if args.show else ""))
        if not args.apply:
            print(f"{len(moves)} facts would move (dry run)")
            continue
        done = apply(user_id, moves)
        print(f"moved {done} of {len(moves)}: " + ("match" if done == len(moves) else "NO MATCH"))


if __name__ == "__main__":
    main()
