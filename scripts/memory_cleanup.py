#!/usr/bin/env python3
"""scripts/memory_cleanup.py — propose one summary per group of pending facts. Issue #392, ADR-0054.

Dry run by default: the model is called, nothing is written, the report has numbers only. `--apply` stores the proposals
and marks the processed facts; no text or status of a fact changes until the owner decides on the review screen. A marked
fact is not sent to the model again (dry run too) until it changes.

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


def report(cards, proposals, stats, model, threshold, related, skipped=0) -> str:
    kept = [p for p in proposals if memory_cleanup.needs_decision(p)]
    groups = [g for card in cards for g in card]
    sizes = [len(g) for g in groups]
    return "\n".join([
        f"фактов на проверке к обработке: {sum(sizes)}; уже обработанных, модели не отправляются: {skipped}",
        f"карточек: {len(cards)} (похожие рядом, cosine ≥ {related}); с двумя и больше группами: "
        f"{sum(len(c) > 1 for c in cards)}",
        f"групп к объединению (cosine ≥ {threshold}): {sum(s > 1 for s in sizes)}, в них фактов: "
        f"{sum(s for s in sizes if s > 1)}; разобрано обратно на отдельные: {stats['split']} (из них итог не прошёл проверку длины или чисел: {stats['too_long']})",
        f"предложений: {len(kept)} на {len({p.card_id for p in kept})} карточках (из двух и больше фактов: "
        f"{sum(len(p.fact_ids) > 1 for p in kept)}); фактов остаются как есть, без предложения: "
        f"{len(proposals) - len(kept)}; без ответа модели: {stats['failed']}",
        f"subject_ok=false: {sum(not p.subject_ok for p in proposals)} (из них чувства Кай → на «я»: "
        f"{sum(p.to_self for p in proposals)})",
        f"stale: {sum(p.stale for p in proposals)}",
        f"итог заменён текстом исходника (длиннее нормы или лишнее число): {sum(p.replaced for p in proposals)}",
        f"модель {model}: токены {stats['input_tokens']}/{stats['output_tokens']}, ${cost(model, stats):.4f}",
    ])


async def compare(groups, n: int, out: str, today: date) -> str:
    sample = sorted(groups, key=lambda g: (-len(g), g[0].id))[: n // 2]
    rest = [g for g in groups if g not in sample]
    sample += rest[:: max(len(rest) // max(n - len(sample), 1), 1)][: n - len(sample)]
    results, lines = {}, []
    for name, model in MODELS.items():
        proposals, stats = await memory_cleanup.propose([[g] for g in sample], asker(model), today)
        results[name] = proposals
        lines.append(f"Haiku {name}: предложений {len(proposals)} на {len(sample)} групп, subject_ok=false "
                     f"{sum(not p.subject_ok for p in proposals)}, stale {sum(p.stale for p in proposals)}, "
                     f"разобрано {stats['split']}, ${cost(model, stats):.4f}")
    rows = [{"about": g[0].subject, "sources": [f"{f.day or 'без даты'}: {f.text}" for f in g],
             **{name: [vars(p) for p in results[name] if p.fact_ids[0] in {f.id for f in g}] for name in MODELS}}
            for g in sample]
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
    new_only = not a.compare                          # a comparison of models may look at anything again
    cards = memory_cleanup.build_cards(user_id, sources, threshold=a.threshold, related=a.related,
                                       skip_ids=repo.covered_ids(user_id) if new_only else [], new_only=new_only)
    if a.compare:
        print(await compare([g for card in cards for g in card], a.compare, a.compare_out, date.today()))
        return 0
    model = MODELS[a.model]
    proposals, stats = await memory_cleanup.propose(cards, asker(model), date.today())
    marks = {f.id: f.mark for card in cards for g in card for f in g}
    skipped = len(memory_cleanup.pending_facts(user_id, sources)) - len(marks)
    print(report(cards, proposals, stats, model, a.threshold, a.related, skipped))
    if not a.apply:
        print("\nDRY RUN: ничего не записано.")
        return 0
    kept = [p for p in proposals if memory_cleanup.needs_decision(p)]
    seen = {i: marks[i] for p in proposals for i in p.fact_ids}      # a fact without an answer is asked about next time
    print(f"\nзаписано предложений: {repo.save(user_id, kept, model, seen=seen)}; отмечено обработанными фактов: {len(seen)}")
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
    ap.add_argument("--related", type=float, default=memory_cleanup.RELATED)
    ap.add_argument("--compare", type=int, default=0, metavar="N")
    ap.add_argument("--compare-out")
    a = ap.parse_args(argv)
    if a.compare and not a.compare_out:
        ap.error("--compare needs --compare-out")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
