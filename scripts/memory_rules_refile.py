#!/usr/bin/env python3
"""scripts/memory_rules_refile.py — the rules about how to treat the owner move to «Общение» (#638).

    python -m scripts.memory_rules_refile                 dry run (default): ids and sections, writes nothing
    python -m scripts.memory_rules_refile --show          the dry run with the texts, for the owner's eyes only
    python -m scripts.memory_rules_refile --apply         WRITES: only after the owner's «go apply»
    python -m scripts.memory_rules_refile --apply --only 1,2   only these ids of the dry run

Only `section_id` changes. The old section of every moved fact is printed: that is the way back."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import memory_shelf  # noqa: E402
from core import memory_taxonomy as taxonomy  # noqa: E402
from core.config import config  # noqa: E402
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


def apply(user_id: str, moves: list) -> int:
    sections = repo.sections()
    for fact_id, _, _, to in moves:
        repo.set_section(user_id, fact_id, sections[to].id)
    return len(moves)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    only = {int(x) for x in args.only.split(",") if x.strip()}
    owners = {asyncio.run(get_user_id(t)) for t in config.allowed_ids} - {None, ""}
    for user_id in sorted(owners):
        moves = [m for m in plan(user_id) if not only or m[0] in only]
        for fact_id, fact, was, to in moves:
            print(f"#{fact_id}: {was} -> {to}" + (f" | {fact}" if args.show else ""))
        print(f"{len(moves)} facts " + (f"moved: {apply(user_id, moves)}" if args.apply else "would move (dry run)"))


if __name__ == "__main__":
    main()
