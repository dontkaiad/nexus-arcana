#!/usr/bin/env python3
"""scripts/memory_dedup.py — find repeated statements in the whole Memory. Issue #393, ADR-0056.

Dry run by default: the plan is computed and saved, the database is not changed. `--apply` stores the SAVED plan as open
proposals and calls no model; no text or status of a fact changes until the owner accepts a cluster on the screen.

    python -m scripts.memory_dedup --tg-id 123 > top20.md        # dry run; numbers go to stderr, texts to stdout
    python -m scripts.memory_dedup --tg-id 123 --apply

The plan and the report hold fact texts: keep them in the data volume or outside the repository, never in a log.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("LLM_KEY_SCOPE", "tools")   # LLM only through ANTHROPIC_API_KEY_TOOLS, never the bots' key

from core import memory_dedup, models  # noqa: E402
from core.claude_client import ask_claude  # noqa: E402
from core.data_paths import data_db_path  # noqa: E402
from core.rag import _embed  # noqa: E402
from core.repos import pg_memory_repeats_repo as repo  # noqa: E402

PLAN_NAME = "memory_dedup_plan.json"


async def _user_id(tg_id: int) -> str:
    from core.user_manager import get_user_id
    return await get_user_id(tg_id) or ""


def _say(line: str) -> None:
    print(line, file=sys.stderr)


def _save(path: str, plan: dict) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)


async def dry_run(user_id: str, path: str) -> int:
    usage = {"input_tokens": 0, "output_tokens": 0}

    async def ask(system: str, user: str, max_tokens: int) -> str:
        spent: dict = {}
        answer = await ask_claude(user, system=system, model=models.HAIKU_NEW, role="parse", temperature=0,
                                  max_tokens=max_tokens, usage_out=spent, strict=True, label="memory_dedup")
        for key in usage:
            usage[key] += spent.get(key, 0)
        return answer

    plan, stats = await memory_dedup.build_plan(user_id, ask=ask, embed=lambda texts: _embed(texts, input_type="document"))
    _save(path, plan)
    for name, value in {**stats, **memory_dedup.summary(plan)}.items():
        _say(f"{name}: {value}")
    price_in, price_out = models.PRICE_PER_MTOK[models.HAIKU_NEW]
    money = usage["input_tokens"] / 1e6 * price_in + usage["output_tokens"] / 1e6 * price_out
    _say(f"tokens: {usage['input_tokens']} in, {usage['output_tokens']} out; model cost: ${money:.4f}")
    _say(f"plan saved: {path}\nDRY RUN: nothing written to the database.")
    print(memory_dedup.top_report(plan))
    return 0


def apply(user_id: str, path: str) -> int:
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if plan.get("user_id") != user_id:
        _say("ERROR: the saved plan belongs to another owner")
        return 2
    statements = plan["statements"]
    vectors = {}
    for start in range(0, len(statements), memory_dedup.EMBED_BATCH):
        chunk = statements[start:start + memory_dedup.EMBED_BATCH]
        got = _embed([value for _, _, value in chunk], input_type="document")
        if len(got) != len(chunk):
            _say("ERROR: embeddings are unavailable, nothing written")
            return 1
        vectors.update({(fact_id, pos): vector for (fact_id, pos, _), vector in zip(chunk, got)})
    for name, value in repo.apply_plan(user_id, plan, vectors).items():
        _say(f"{name}: {value}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the default: compute and save the plan")
    mode.add_argument("--apply", action="store_true", help="store the saved plan as open proposals")
    ap.add_argument("--plan", help=f"the plan file (default: {PLAN_NAME} in the data volume)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)

    user_id = a.user_id or asyncio.run(_user_id(a.tg_id))
    if not user_id:
        _say("ERROR: no user for this telegram id")
        return 2
    path = a.plan or data_db_path(PLAN_NAME)
    return apply(user_id, path) if a.apply else asyncio.run(dry_run(user_id, path))


if __name__ == "__main__":
    sys.exit(main())
