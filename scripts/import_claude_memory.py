#!/usr/bin/env python3
"""scripts/import_claude_memory.py — import facts exported from another assistant into Memory. Issue #389, ADR-0053.

Dry run by default: nothing is written. `--apply` writes every planned fact as `pending` (the owner confirms them in the
Mini App). The near-duplicate check calls the embedding model; a row close to an old fact is shown to the model (role
parse, the tools key), and one that says what Memory already says is not written (ADR-0056). The report has numbers, subjects and `n` of rows,
never a fact text.

    python -m scripts.import_claude_memory /tmp/import/facts.json --tg-id 123            # dry run
    python -m scripts.import_claude_memory /tmp/import/facts.json --tg-id 123 --apply

The input holds private data: keep it outside the repository (mode 600) and delete it after the import.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("LLM_KEY_SCOPE", "tools")   # LLM only through ANTHROPIC_API_KEY_TOOLS, never the bots' key


def _candidates(items) -> str:
    return "; ".join(f"{c['type']} #{c['id']} {c['name']}" + (" [отклонена]" if c["rejected"] else "") for c in items) or "нет"


def report(facts, plan, dropped=None) -> str:
    from core import import_filters
    from core.memory_import import source_of

    write = plan.write
    kinds = Counter(x["subject"].kind for x in write)
    lines = [
        f"фактов в файле: {len(facts) + sum((dropped or {}).values())}",
        f"отброшено фильтром, нигде не записано: {import_filters.summary(plan.dropped + (dropped or Counter()))}",
        f"субъект найден и будет записано: {len(write)} (я: {kinds['self']}, люди: {kinds['person']}, коты: {kinds['cat']})",
        f"вопросы (не пишем): {len(plan.questions)}",
        f"точные дубли с Nexus (не пишем): {len(plan.exact)}",
        f"уже есть запись с тем же ключом (не пишем): {len(plan.already)}",
        f"тот же смысл уже есть в памяти (не пишем, у старой ещё одно упоминание): {len(plan.repeats)}",
        f"близко к старому, но не то же (пишем с пометкой «похоже на»): {sum(bool(x.get('similar')) for x in write)}",
    ]
    if plan.near_checked:
        hist = Counter("≥0.95" if c >= 0.95 else "0.90–0.95" if c >= 0.90 else "0.85–0.90" if c >= 0.85 else "0.80–0.85"
                       for c in plan.closest)
        lines.append(f"похожие по смыслу (пишем pending, порог cosine ≥ 0.90): {len(plan.near)}; "
                     "ближайший сосед по диапазонам: " + ", ".join(f"{k}: {hist[k]}" for k in
                                                                 ("≥0.95", "0.90–0.95", "0.85–0.90", "0.80–0.85")))
    else:
        lines.append("похожие по смыслу: НЕ ПРОВЕРЕНЫ (эмбеддинги недоступны) — --apply откажет")
    if plan.moved:
        lines.append(f"перенесено из служебных категорий: {len(plan.moved)} ("
                     + ", ".join(f"{a} → {b}: {n}" for (a, b), n in Counter(plan.moved).most_common()) + ")")
    projects = Counter(p for x in write for p in (x["row"]["sources"] or ["—"]))
    lines.append("\nпо source записи:")
    lines += [f"  {name}: {n}" for name, n in Counter(source_of(x["row"]["sources"]) for x in write).most_common()]
    lines.append("\nпо проектам (факт из двух проектов считается в обоих):")
    lines += [f"  {name}: {n}" for name, n in projects.most_common()]
    lines.append("по категориям:")
    lines += [f"  {name}: {n}" for name, n in Counter(x["row"]["category"] for x in write).most_common()]
    if plan.near:
        lines.append("\nпохожие пары «n ↔ id в Nexus (cosine)»:")
        lines.append("  " + ", ".join(f"{p['n']}↔{p['id']} ({p['cos']})" for p in plan.near))
    if plan.exact:
        lines.append("\nточные дубли «n ↔ id»:")
        lines.append("  " + ", ".join(f"{p['n']}↔{p['id']}" for p in plan.exact))
    if plan.questions:
        lines.append("\nвопросы (n по «о ком» → кандидаты):")
        groups = {}
        for q in plan.questions:
            groups.setdefault(q["about"], (q["candidates"], []))[1].append(q["n"])
        for about, (candidates, ns) in sorted(groups.items(), key=lambda g: -len(g[1][1])):
            lines.append(f"  «{about}» ({len(ns)}): n = {', '.join(str(n) for n in ns)}; кандидаты: {_candidates(candidates)}")
    return "\n".join(lines)


async def _user_id(tg_id: int):
    from core.user_manager import get_user_id
    return await get_user_id(tg_id)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("facts", help="facts.json")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the default: plan and report, write nothing")
    mode.add_argument("--apply", action="store_true", help="write the planned facts as pending")
    ap.add_argument("--collapse-to", metavar="PATH",
                    help="first merge facts of the file that say the same, write the result here and plan from it")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)

    from core import memory_import

    user_id = a.user_id or asyncio.run(_user_id(a.tg_id))
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    facts = memory_import.load_facts(a.facts)
    dropped = Counter()
    if a.collapse_to:
        facts, dropped = memory_import.screen(facts)      # a refused fact must not land in the file written below
        before, facts = len(facts), memory_import.collapse(facts)
        fd = os.open(a.collapse_to, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(facts, f, ensure_ascii=False, indent=1)
        print(f"схлопнуто внутри файла: {before} → {len(facts)}")
    from core import memory_repeats

    plan = memory_import.build_plan(user_id, facts, judge=memory_repeats.ask_model)
    print(report(facts, plan, dropped))
    if not a.apply:
        print("\nDRY RUN: ничего не записано.")
        return 0
    if not plan.near_checked:
        print("\nERROR: похожие не проверены, ничего не записано.", file=sys.stderr)
        return 1
    print(f"\nзаписано на проверку: {memory_import.apply_plan(user_id, plan)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
