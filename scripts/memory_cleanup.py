#!/usr/bin/env python3
"""scripts/memory_cleanup.py — propose one summary per group of pending facts. Issue #392, ADR-0054.

Dry run by default: the model is called, nothing is written, the report has numbers only. `--apply` stores the proposals;
they change no fact until the owner decides on the review screen.

    python -m scripts.memory_cleanup --source import_claude,import_chatgpt --tg-id 123            # dry run
    python -m scripts.memory_cleanup --source import_claude --tg-id 123 --apply
    python -m scripts.memory_cleanup --source import_claude --tg-id 123 --compare 30 --compare-out /tmp/x/compare.json

`--compare N` runs N groups through both Haiku generations and writes both answers to a file (private data: mode 600,
outside the repository).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("LLM_KEY_SCOPE", "tools")   # LLM only through ANTHROPIC_API_KEY_TOOLS, never the bots' key

from core import memory_cleanup, models  # noqa: E402
from core.claude_client import ask_claude  # noqa: E402
from core.repos import pg_memory_cleanup_repo as repo  # noqa: E402

MODELS = {"5.5": models.HAIKU_NEW, "4.5": models.HAIKU_DEFAULT}


def asker(model: str):
    async def ask(system: str, user: str, usage: dict) -> str:
        return await ask_claude(user, system=system, model=model, role="parse", temperature=0, max_tokens=1500, usage_out=usage,
                                strict=True, label="memory_cleanup")
    return ask


def cost(model: str, usage: dict) -> float:
    price_in, price_out = models.PRICE_PER_MTOK[model]
    return usage["input_tokens"] / 1e6 * price_in + usage["output_tokens"] / 1e6 * price_out


def report(groups, proposals, usage, model, threshold) -> str:
    made = [p for p in proposals if p]
    sizes = [len(g) for g in groups]
    return "\n".join([
        f"фактов на проверке без предложения: {sum(sizes)}",
        f"групп: {len(groups)} (порог cosine ≥ {threshold}); из одного факта: {sizes.count(1)}, из двух и больше: "
        f"{len(sizes) - sizes.count(1)}, самая большая: {max(sizes, default=0)}, средний размер: "
        f"{sum(sizes) / max(len(sizes), 1):.2f}",
        f"предложений: {len(made)} (без ответа модели: {len(proposals) - len(made)})",
        f"subject_ok=false: {sum(not p.subject_ok for p in made)}",
        f"stale: {sum(p.stale for p in made)}",
        f"итог заменён свежим исходником (в нём было число не из исходников): {sum(p.numbers_replaced for p in made)}",
        f"модель {model}: токены {usage['input_tokens']}/{usage['output_tokens']}, ${cost(model, usage):.4f}",
    ])


async def compare(groups, n: int, out: str, today: date) -> str:
    sample = sorted(groups, key=lambda g: (-len(g), g[0].id))[: n // 2]
    rest = [g for g in groups if g not in sample]
    sample += rest[:: max(len(rest) // max(n - len(sample), 1), 1)][: n - len(sample)]
    results, lines = {}, []
    for name, model in MODELS.items():
        proposals, usage = await memory_cleanup.propose(sample, asker(model), today)
        results[name] = proposals
        made = [p for p in proposals if p]
        lines.append(f"Haiku {name}: предложений {len(made)} из {len(sample)}, subject_ok=false "
                     f"{sum(not p.subject_ok for p in made)}, stale {sum(p.stale for p in made)}, ${cost(model, usage):.4f}")
    a, b = results["5.5"], results["4.5"]
    both = [(x, y) for x, y in zip(a, b) if x and y]
    lines.append(f"из {len(both)} общих: та же категория {sum(x.category == y.category for x, y in both)}, "
                 f"тот же subject_ok {sum(x.subject_ok == y.subject_ok for x, y in both)}, "
                 f"тот же stale {sum(x.stale == y.stale for x, y in both)}, "
                 f"дословно тот же итог {sum(x.summary == y.summary for x, y in both)}")
    rows = [{"about": g[0].subject, "sources": [f"{f.day or 'без даты'}: {f.text}" for f in g],
             **{name: (vars(results[name][i]) if results[name][i] else None) for name in MODELS}}
            for i, g in enumerate(sample)]
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return "\n".join(lines)


async def _user_id(tg_id: int):
    from core.user_manager import get_user_id
    return await get_user_id(tg_id)


async def run(a) -> int:
    user_id = a.user_id or await _user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    sources = [s.strip() for s in a.source.split(",") if s.strip()]
    skip = repo.covered_ids(user_id) if a.apply else []
    groups = memory_cleanup.build_groups(user_id, sources, threshold=a.threshold, skip_ids=skip)
    if a.compare:
        print(await compare(groups, a.compare, a.compare_out, date.today()))
        return 0
    model = MODELS[a.model]
    proposals, usage = await memory_cleanup.propose(groups, asker(model), date.today())
    print(report(groups, proposals, usage, model, a.threshold))
    if not a.apply:
        print("\nDRY RUN: ничего не записано.")
        return 0
    print(f"\nзаписано предложений: {repo.save(user_id, [p for p in proposals if p], model)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", required=True, help="comma-separated values of memories.source")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the default: call the model, report, write nothing")
    mode.add_argument("--apply", action="store_true", help="store the proposals")
    ap.add_argument("--model", choices=sorted(MODELS), default="5.5")
    ap.add_argument("--threshold", type=float, default=memory_cleanup.THRESHOLD)
    ap.add_argument("--compare", type=int, default=0, metavar="N")
    ap.add_argument("--compare-out")
    a = ap.parse_args(argv)
    if a.compare and not a.compare_out:
        ap.error("--compare needs --compare-out")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
