#!/usr/bin/env python3
"""scripts/memory_file_obvious.py — file the OLD facts that need no judgement into sections (ADR-0058, #419). No model.

A person's likes / dislikes / important (from the key) and a cat fact with a block. Everything else waits for the cleanup.
Dry run by default: only counts per section, no fact texts. `--apply` writes them and saves the changed ids to
`--rollback`; `--undo FILE` removes the sections from those ids.

    python -m scripts.memory_file_obvious --tg-id 123
    python -m scripts.memory_file_obvious --tg-id 123 --apply --rollback data/memory_filing_rollback.json
    python -m scripts.memory_file_obvious --tg-id 123 --undo data/memory_filing_rollback.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import memory_taxonomy as taxonomy  # noqa: E402
from core.repos import pg_memory_taxonomy_repo as repo  # noqa: E402


def plan(user_id: str) -> Dict[str, List[int]]:
    """{section code: [fact ids]}; the key "" holds what is left for the cleanup."""
    out: Dict[str, List[int]] = {}
    for r in repo.unfiled(user_id):
        code = taxonomy.obvious(r.fact_text, key=r.key_name, category=r.category, is_self=r.is_self,
                                person_id=r.person_id, cat_id=r.cat_id, cat_block=r.cat_block)
        out.setdefault(code, []).append(int(r.id))
    return out


def apply(user_id: str, found: Dict[str, List[int]], rollback: str) -> int:
    """The rollback file is written first: without it nothing changes."""
    sections = repo.sections()
    by_section = {sections[code].id: ids for code, ids in found.items() if code}
    with open(rollback, "x", encoding="utf-8") as f:             # never overwrite an earlier rollback
        json.dump(sorted(i for ids in by_section.values() for i in ids), f)
    return repo.file_facts(user_id, by_section)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tg-id", type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--undo", metavar="FILE")
    parser.add_argument("--rollback", metavar="FILE", help="where --apply saves the changed ids")
    args = parser.parse_args()
    if args.apply and not args.rollback:
        parser.error("--apply needs --rollback FILE")

    from core.user_manager import get_user_id
    user_id = asyncio.run(get_user_id(args.tg_id))
    if not user_id:
        parser.error("unknown --tg-id")
    if args.undo:
        with open(args.undo, encoding="utf-8") as f:
            print(f"sections removed: {repo.unfile(user_id, json.load(f))}")
        return

    found = plan(user_id)
    for code in sorted(c for c in found if c):
        print(f"{code}: {len(found[code])}")
    print(f"to file: {sum(len(v) for c, v in found.items() if c)}; left for the cleanup: {len(found.get('', []))}")
    if args.apply:
        print(f"filed: {apply(user_id, found, args.rollback)}")
    else:
        print("dry run: nothing changed")


if __name__ == "__main__":
    main()
