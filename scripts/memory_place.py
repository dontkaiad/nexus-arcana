#!/usr/bin/env python3
"""scripts/memory_place.py — step 1 of the consolidation: the section of every fact (#424, ADR-0058 §12).

    --from A.json B.json …   compare the sections of saved answers (free) and write the report (mode 600, private)
    --price-rest             exact price of placing the facts of --scope (counts tokens, no generation)
    --place-rest FILE        place them with the model (PAID, only after the owner's yes); writes FILE (mode 600)
    --placed FILE            compare such a file with the old runs (free)
Nothing is written to Memory.

    python -m scripts.memory_place --tg-id 123 --from a.json b.json c.json --report r.md --price-rest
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
os.environ.setdefault("LLM_KEY_SCOPE", "tools")   # LLM only through ANTHROPIC_API_KEY_TOOLS

from core import memory_consolidate as cons, memory_place as place, models  # noqa: E402
from core.claude_client import LLMUnavailable, ask_claude, count_input_tokens  # noqa: E402
from core.repos import pg_memory_taxonomy_repo  # noqa: E402

MAX_OUTPUT = 5000


def private(path: str, value: str) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(value)


def calls(uncovered: dict, rows: dict, subjects: dict) -> list:
    """The model calls needed: (kind, subject name, facts), at most BATCH facts each, one subject per call."""
    out = []
    for kind, ids in sorted(uncovered.items()):
        by_subject: dict = {}
        for i in ids:
            by_subject.setdefault(subjects.get(i, "?"), []).append(i)
        for subject, found in sorted(by_subject.items()):
            name = rows[found[0]].person if kind == cons.PERSON else rows[found[0]].cat if kind == cons.CAT else "Кай"
            out += [(kind, name or "", [rows[i] for i in batch]) for batch in place.batches(found)]
    return out


def mock_answer(facts) -> str:
    return json.dumps({"placed": [{"id": f.id, "section": "person.general", "about": "", "whose": "", "new_section": "",
                                   "name": "", "steps": []} for f in facts]}, ensure_ascii=False)


async def price(todo: list, sections: dict, model: str) -> str:
    total_in = total_out = 0
    for kind, name, facts in todo:
        system, user = place.prompt(kind, name, facts, sections, date.today())
        total_in += await count_input_tokens(system, user, model)
        total_out += await count_input_tokens("", mock_answer(facts), model)
    price_in, price_out = models.PRICE_PER_MTOK[model]
    cost = lambda out: total_in / 1e6 * price_in + out / 1e6 * price_out  # noqa: E731
    return (f"вызовов: {len(todo)}; фактов: {sum(len(f) for _, _, f in todo)}; модель {model}\n"
            f"вход (точно): {total_in} токенов; выход ~{total_out}\n"
            f"цена: ${cost(total_out):.4f}; потолок (каждый ответ на лимите {MAX_OUTPUT}): ${cost(MAX_OUTPUT * len(todo)):.4f}")


async def place_rest(todo: list, sections: dict, model: str, path: str) -> str:
    if os.path.exists(path):
        raise SystemExit(f"ERROR: {path} уже есть; оплаченные ответы не перезаписываются")
    placed: dict = {}
    raw, cut, failed, spent = [], 0, 0, {"input_tokens": 0, "output_tokens": 0}
    for kind, name, facts in todo:
        system, user = place.prompt(kind, name, facts, sections, date.today())
        usage: dict = {}
        try:
            answer = await ask_claude(user, system=system, model=model, role="parse", temperature=0, max_tokens=MAX_OUTPUT,
                                      usage_out=usage, strict=True, label="memory_place", timeout=300)
        except LLMUnavailable:
            answer, failed = "", failed + 1
        for key in spent:
            spent[key] += usage.get(key, 0)
        truncated = bool(usage.get("truncated"))
        cut += truncated
        found = None if truncated else place.parse_placed(answer, [f.id for f in facts], kind, sections)
        placed.update({str(i): v for i, v in (found or {}).items()})
        raw.append({"ids": [f.id for f in facts], "truncated": truncated, "answer": answer})
        private(path, json.dumps({"model": model, "placed": placed, "raw": raw}, ensure_ascii=False))
        print(f"{len(facts)} фактов → разложено {len(found or {})}, обрыв: {'ДА' if truncated else 'нет'}", flush=True)
    price_in, price_out = models.PRICE_PER_MTOK[model]
    return (f"обрывов: {cut}; без ответа: {failed}; токены {spent['input_tokens']}/{spent['output_tokens']}, "
            f"${spent['input_tokens'] / 1e6 * price_in + spent['output_tokens'] / 1e6 * price_out:.4f}")


async def run(a) -> int:
    from core.user_manager import get_user_id
    user_id = await get_user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    sections = pg_memory_taxonomy_repo.sections()
    files = {}
    for n, path in enumerate(a.sources, 1):
        with open(path, encoding="utf-8") as f:
            files[f"проба {n}"] = json.load(f)
    said, subjects = place.votes(files)
    rows = {r.id: r for r in cons.load_facts(user_id, ids=sorted(subjects))}
    text, stats, groups = place.compare(said, subjects, rows, sections, list(files))
    uncovered = groups[a.scope]
    private(a.report, text)
    print(f"фактов {stats['facts']}; ответов проб на факт: {dict(sorted(stats['by_votes'].items()))}; согласны {stats['agree']}, "
          f"внутри темы {stats['same_topic']}, по темам {stats['different_topic']}, одна проба {stats['single']}; "
          f"не разложил никто: {sum(len(v) for v in groups['uncovered'].values())}; "
          f"спорных: {sum(len(v) for v in groups['disputed'].values())}; к модели ({a.scope}): "
          f"{sum(len(v) for v in uncovered.values())}; отчёт: {a.report}")
    model = models.HAIKU_NEW
    todo = calls(uncovered, rows, subjects)
    if a.place_rest:
        print(await place_rest(todo, sections, model, a.place_rest))
    placed_path = a.place_rest or a.placed
    if placed_path:
        with open(placed_path, encoding="utf-8") as f:
            placed = json.load(f)["placed"]
        again, numbers = place.against(placed, groups, rows, sections)
        private(a.report, text + "\n" + again)
        print("новая раскладка против прежних проб: " + ", ".join(f"{k} {v}" for k, v in numbers.items()))
    elif a.price_rest:
        print(await price(todo, sections, model))
        print("\nОЦЕНКА: модель не запускалась, ничего не записано.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tg-id", type=int, required=True)
    ap.add_argument("--from", dest="sources", nargs="+", required=True, help="answers.json files of earlier runs")
    ap.add_argument("--report", required=True)
    ap.add_argument("--scope", choices=("uncovered", "disputed", "all"), default="uncovered",
                    help="which facts the model places: nobody's, the ones the runs disagree on, or all")
    ap.add_argument("--price-rest", action="store_true")
    ap.add_argument("--place-rest", metavar="FILE")
    ap.add_argument("--placed", metavar="FILE", help="compare an earlier --place-rest answer with the old runs (free)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
