#!/usr/bin/env python3
"""scripts/memory_final.py — the final consolidation of the accepted facts, applied as ONE batch (#424).

    python -m scripts.memory_final --tg-id 123 --plan PLAN.json                dry run (default): checks, counts, price; writes nothing
    python -m scripts.memory_final --tg-id 123 --plan PLAN.json --apply        WRITES: only after the owner's «go apply» and a full dump
    python -m scripts.memory_final --tg-id 123 --undo-batch N                  puts the memory back exactly as it was

The plan is a private file (mode 600, outside the repository); see `core/repos/pg_memory_final_repo.py` for its shape.
Nothing here prints a fact: only counts and ids. The only paid call is the embedding of the new facts, after the commit."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import stat
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.rag import VOYAGE_MODEL, _embed  # noqa: E402
from core.repos import pg_memory_cleanup_repo as cleanup  # noqa: E402
from core.repos import pg_memory_final_repo as final  # noqa: E402

# List price of the Voyage lite models per 1M tokens; the free pool of the account is spent first. A Russian text is about
# 2 characters per token, so the estimate below uses that (an over-count).
VOYAGE_USD_PER_MTOK = 0.02
CHARS_PER_TOKEN = 2.0
EMBED_BATCH = 64


def load_plan(path: str) -> dict:
    mode = os.stat(path).st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"ERROR: {path} читается другими пользователями; нужен режим 600")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def price(plan: dict) -> str:
    texts = [n["text"] for g in plan["groups"] for n in g.get("new", [])
             if not (len(g["was"]) == 1 and n["text"] == plan["sources"][str(g["was"][0])]["fact_text"]
                     and n["person_id"] == plan["sources"][str(g["was"][0])]["person_id"] and not n.get("history"))]
    chars = sum(len(t) + 16 for t in texts)                 # + the name of the card the fact is read with
    tokens = chars / CHARS_PER_TOKEN
    return (f"эмбеддинги ({VOYAGE_MODEL}): {len(texts)} новых фактов, ~{int(tokens)} токенов (оценка с запасом), "
            f"запросов {-(-len(texts) // EMBED_BATCH)}; по прайсу ${tokens / 1e6 * VOYAGE_USD_PER_MTOK:.5f} "
            f"(сначала тратится бесплатный пул). Других платных вызовов нет.")


def embed_all(user_id: str, pairs: list) -> int:
    """Embeds the new facts after the commit; a failed batch leaves its facts without a vector (they are filled in later)."""
    done = 0
    for i in range(0, len(pairs), EMBED_BATCH):
        part = pairs[i:i + EMBED_BATCH]
        vectors = _embed([t for _, t in part], input_type="document")
        for (fact_id, _), vector in zip(part, vectors or []):
            cleanup.set_vector(user_id, fact_id, vector)
            done += 1
    return done


async def run(a) -> int:
    from core.user_manager import get_user_id
    user_id = await get_user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    if a.undo_batch:
        try:
            print(final.undo(user_id, a.undo_batch))
        except final.Changed as e:
            print(f"СТОП: после пакета изменились строки {e.ids}; ничего не откатано", file=sys.stderr)
            return 3
        except (LookupError, ValueError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        return 0
    plan = load_plan(a.plan)
    try:
        result = final.apply(user_id, plan, write=a.apply)
    except final.Changed as e:
        print(f"СТОП: после среза изменились строки {e.ids}; ничего не записано, нужен новый план", file=sys.stderr)
        return 3
    except final.BadPlan as e:
        print(f"СТОП: план не годится ({e}); ничего не записано", file=sys.stderr)
        return 2
    embed = result.pop("embed")
    batch = result.pop("batch")
    print(json.dumps(result, ensure_ascii=False))
    print(price(plan))
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано.")
        return 0
    print(f"записано одним пакетом: {batch}")
    if a.no_embed:
        print("эмбеддинги пропущены (--no-embed): у новых фактов пока нет вектора")
    else:
        print(f"эмбеддинги: {embed_all(user_id, embed)} из {len(embed)}")
    print(f"откат: python -m scripts.memory_final --tg-id <тот же> --undo-batch {batch}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tg-id", type=int, required=True)
    ap.add_argument("--plan", help="the private plan file (mode 600)")
    ap.add_argument("--apply", action="store_true", help="WRITE the batch; only after the owner's «go apply» and a full dump")
    ap.add_argument("--no-embed", action="store_true", help="with --apply: do not embed (a copy of the database for a check)")
    ap.add_argument("--undo-batch", type=int, metavar="ID", help="put the memory back exactly as it was before this batch")
    a = ap.parse_args(argv)
    if not a.undo_batch and not a.plan:
        ap.error("--plan is required")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
