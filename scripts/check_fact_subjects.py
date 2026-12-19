#!/usr/bin/env python3
"""scripts/check_fact_subjects.py — does the quote of a pending imported fact agree with the card it stands on? (#389)

Dry run by default. `--apply` moves only the clear cases (the quote names one namesake by a full name or nickname): the fact
goes to that card and stays pending. Everything else is a question for the owner and is not touched.

    python -m scripts.check_fact_subjects --tg-id 123 > audit.json            # dry run
    python -m scripts.check_fact_subjects --tg-id 123 --apply --card 4,7 > audit.json

Numbers go to stderr. stdout is a JSON list with names, fact texts and quotes: private data, redirect it to a file.
`--card ids` also lists every fact of those cards, whatever the verdict.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import name_mentions  # noqa: E402
from core.rag import _embed  # noqa: E402
from core.repos import pg_memory_cleanup_repo as cleanup  # noqa: E402
from core.repos import pg_memory_import_repo as repo  # noqa: E402
from core.repos import pg_people_repo  # noqa: E402


def audit(user_id: str, also: set) -> list:
    cards = pg_people_repo.name_cards(user_id)
    names = {c.id: c.name for c in cards}
    out = []
    for r in repo.bound_facts(user_id):
        verdict, others = name_mentions.check(r.source_quote or "", r.person_id, cards)
        if verdict == "unnamed" and r.person_id not in also:
            continue
        if verdict != "ok" or r.person_id in also:
            out.append({"id": r.id, "verdict": verdict, "bound": [r.person_id, names.get(r.person_id, "")],
                        "named": [[i, names[i]] for i in others], "fact": r.fact_text, "quote": r.source_quote or ""})
    return out


def move(user_id: str, found: list, embed) -> dict:
    """Rebinds the clear cases. An open cleanup proposal holding one of them is dropped first (its facts stay)."""
    clear = {x["id"]: x["named"][0][0] for x in found if x["verdict"] == "rebind"}
    done = Counter()
    for group in cleanup.live(user_id):
        if any(s["id"] in clear for s in group["sources"]):
            cleanup.reject(user_id, group["id"])
            done["proposals_dropped"] += 1
    for fact_id, card_id in clear.items():
        text_to_embed = repo.rebind(user_id, fact_id, card_id)
        if text_to_embed is None:
            done["not_moved"] += 1
            continue
        done["moved"] += 1
        vectors = embed([text_to_embed])
        if vectors:
            cleanup.set_vector(user_id, fact_id, vectors[0])
        else:
            done["without_vector"] += 1
    return dict(done)


async def _user_id(tg_id: int):
    from core.user_manager import get_user_id
    return await get_user_id(tg_id)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    ap.add_argument("--card", default="", help="comma-separated card ids to list completely")
    ap.add_argument("--apply", action="store_true", help="move the clear cases")
    a = ap.parse_args(argv)
    user_id = a.user_id or asyncio.run(_user_id(a.tg_id))
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    found = audit(user_id, {int(i) for i in a.card.split(",") if i.strip()})
    print("verdicts:", dict(Counter(x["verdict"] for x in found)), file=sys.stderr)
    if a.apply:
        print("applied:", move(user_id, found, lambda texts: _embed(texts, input_type="document")), file=sys.stderr)
    else:
        print("DRY RUN: nothing was written", file=sys.stderr)
    json.dump(found, sys.stdout, ensure_ascii=False)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
