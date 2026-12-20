#!/usr/bin/env python3
"""scripts/memory_subjects_backfill.py — subjects for the rows written before #420 (ADR-0058 §1). No model.

A subject for every person and cat, `memories.subject_id` from `person_id` / `cat_id`, `related_subject_id` from
`related_person_id`; a general fact about cats is the owner's, filed under «Коты вообще». Everything else without a person
or a cat is left without a subject: the owner decides.

Dry run by default: numbers only. `--apply` writes and saves what changed to `--rollback`; `--undo FILE` takes it back.
`--report` prints the facts left without a subject and the clients not linked to a person, WITH texts and names:
redirect it to a file outside the repository, never to a log.

    python -m scripts.memory_subjects_backfill --tg-id 123
    python -m scripts.memory_subjects_backfill --tg-id 123 --apply --rollback data/memory_subjects_rollback.json
    python -m scripts.memory_subjects_backfill --tg-id 123 --report > report.md
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.memory_subjects import is_system  # noqa: E402
from core.repos import pg_subjects_repo as repo  # noqa: E402


def left_without_subject(user_id: str) -> list:
    """Settings, budget and dictionary rows are not facts: they leave Memory in #421."""
    return [r for r in repo.without_subject(user_id) if not is_system(r.category, r.key_name)]


def apply(user_id: str, rollback: str) -> dict:
    """The rollback file is opened first: without it nothing changes."""
    with open(rollback, "x", encoding="utf-8") as f:             # never overwrite an earlier rollback
        done = repo.apply(user_id)
        json.dump(done, f)
    return done


def report(user_id: str) -> str:
    from core.repos import pg_client_links
    rows = left_without_subject(user_id)
    out = [f"# Факты без субъекта: {len(rows)}", ""]
    out += [f"- #{r.id} [{r.category}, {r.review_status}] {r.fact_text}" for r in rows]
    clients = repo.unlinked_clients(user_id)
    out += ["", f"# Клиенты без человека: {len(clients)}", ""]
    for client in clients:
        found = pg_client_links.candidates(user_id, client.id)["candidates"]
        names = ", ".join(c["person"]["name"] for c in found) or "кандидатов нет"
        out.append(f"- {client.name}: {names}")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tg-id", type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--undo", metavar="FILE")
    mode.add_argument("--report", action="store_true")
    parser.add_argument("--rollback", metavar="FILE", help="where --apply saves what it changed")
    args = parser.parse_args()
    if args.apply and not args.rollback:
        parser.error("--apply needs --rollback FILE")

    from core.user_manager import get_user_id
    user_id = asyncio.run(get_user_id(args.tg_id))
    if not user_id:
        parser.error("unknown --tg-id")
    if args.undo:
        with open(args.undo, encoding="utf-8") as f:
            repo.undo(user_id, json.load(f))
        print("undone")
        return
    if args.report:
        print(report(user_id), end="")
        return

    for name, value in repo.missing(user_id).items():
        print(f"{name}: {value}")
    print(f"left without a subject: {len(left_without_subject(user_id))}")
    if args.apply:
        done = apply(user_id, args.rollback)
        print("filled: " + ", ".join(f"{k} {len(v)}" for k, v in done.items()))
    else:
        print("dry run: nothing changed")


if __name__ == "__main__":
    main()
