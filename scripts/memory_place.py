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
from core.repos import pg_memory_taxonomy_repo, pg_people_repo  # noqa: E402

MAX_OUTPUT = 3800
MODELS = {"sonnet": models.SONNET_NEW, "haiku": models.HAIKU_NEW}   # a one-off cleanup; the bots stay on Haiku


def everything(user_id: str) -> tuple:
    """→ (rows by id, {id: subject}) for all the current facts of Memory: the scope of the whole cleanup."""
    rows = {r.id: r for r in cons.load_facts(user_id)}
    return rows, {i: place.subject_key(r) for i, r in rows.items()}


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


def call_of(rows: dict, ids: list) -> tuple:
    """→ (kind, the name of the subject, the facts) of one saved call."""
    facts = [rows[i] for i in ids if i in rows]
    kind = place.kind_of(facts[0])
    name = facts[0].person if kind == cons.PERSON else facts[0].cat if kind == cons.CAT else "Кай"
    return kind, name or "", facts


def reparse(saved: dict, rows: dict, sections: dict, names: tuple) -> dict:
    """The saved answers of the model read again with today's rules: free, nothing is asked."""
    placed: dict = {}
    for call in saved["raw"]:
        if call["truncated"] or not [i for i in call["ids"] if i in rows]:
            continue
        kind, name, facts = call_of(rows, call["ids"])
        found = place.parse_placed(call["answer"], {f.id: f.fact_text for f in facts}, kind, sections, names, (name, *cons.OWNER_NAMES))
        placed.update({str(i): v for i, v in (found or {}).items()})
    return placed


def to_redo(base: dict, rows: dict, only: tuple = ()) -> dict:
    """{kind: ids} of the facts placed in «общее» or held for the owner's check (a cut fact is not asked again). `only`: just
    the facts whose section starts with one of these prefixes («home.», «person.»)."""
    out: dict = {}
    for i, v in sorted(base.items(), key=lambda p: int(p[0])):
        if only and not str(v.get("section", "")).startswith(only):
            continue
        if int(i) in rows and not v.get("parts") and (v.get("check") or v.get("section", "").endswith(".general")):
            out.setdefault(place.kind_of(rows[int(i)]), []).append(int(i))
    return out


def mock_answer(facts) -> str:
    """A realistic answer: every third fact is cut into three parts that hold all its words."""
    placed = []
    for n, f in enumerate(facts):
        entry = {"id": f.id, "section": "person.general"}
        if n % 3 == 0:
            words = f.fact_text.split()
            third = max(1, len(words) // 3)
            entry["parts"] = [{"text": " ".join(chunk), "section": "person.general"}
                              for chunk in (words[:third], words[third:2 * third], words[2 * third:]) if chunk]
        placed.append(entry)
    return json.dumps({"placed": placed}, ensure_ascii=False)


def cost(model: str, used: dict) -> float:
    """$ of the tokens used: input, cache writes (1.25×), cache reads (0.1×), output."""
    price_in, price_out = models.PRICE_PER_MTOK[model]
    return (used.get("input_tokens", 0) * price_in + used.get("cache_creation_input_tokens", 0) * price_in * 1.25
            + used.get("cache_read_input_tokens", 0) * price_in * 0.1 + used.get("output_tokens", 0) * price_out) / 1e6


async def price(todo: list, sections: dict, model: str) -> str:
    """Exact input tokens (the API counts them), the output of a realistic answer, and the same with the system prompt cached
    (it is the same for every call of a kind; a cache below the minimum of the model is not made, so this is a guide)."""
    total_in = total_out = 0
    plain = cached = 0.0
    seen: set = set()
    price_in, price_out = models.PRICE_PER_MTOK[model]
    for kind, name, facts in todo:
        system, user = place.prompt(kind, name, facts, sections, date.today())
        whole = await count_input_tokens(system, user, model)
        head = await count_input_tokens(system, ".", model)
        out = await count_input_tokens("", mock_answer(facts), model)
        total_in, total_out = total_in + whole, total_out + out
        rate = 1.0 if head < 1024 else 0.1 if system in seen else 1.25
        seen.add(system)
        plain += (whole * price_in + out * price_out) / 1e6
        cached += ((whole - head) * price_in + head * price_in * rate + out * price_out) / 1e6
    ceiling = total_in / 1e6 * price_in + MAX_OUTPUT * len(todo) / 1e6 * price_out
    return (f"вызовов: {len(todo)}; фактов: {sum(len(f) for _, _, f in todo)}; модель {model}\n"
            f"вход (точно): {total_in} токенов; выход ~{total_out}\n"
            f"цена: ${plain:.4f} без кеша; ${cached:.4f} с кешем системного промпта (ориентир)\n"
            f"потолок (каждый ответ на лимите {MAX_OUTPUT}, без кеша): ${ceiling:.4f}")


async def place_rest(todo: list, sections: dict, model: str, path: str, names: tuple = (), base: dict = None,
                     base_raw: list = None, stop_at: float = 0.0) -> str:
    """`base`: placements to keep, with their saved answers `base_raw`; the facts of `todo` replace theirs when the model answers."""
    if os.path.exists(path):
        raise SystemExit(f"ERROR: {path} уже есть; оплаченные ответы не перезаписываются")
    placed: dict = dict(base or {})
    raw, cut, failed = list(base_raw or []), 0, 0
    spent = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    stopped = ""
    for kind, name, facts in todo:
        if stop_at and cost(model, spent) >= stop_at:      # the hard stop: what is done stays saved
            stopped = f"; СТОП: расход ${cost(model, spent):.4f} дошёл до ${stop_at}, дальше не спрашиваю"
            break
        system, user = place.prompt(kind, name, facts, sections, date.today())
        usage: dict = {}
        try:
            answer = await ask_claude(user, system=system, model=model, role="parse", temperature=0, max_tokens=MAX_OUTPUT,
                                      usage_out=usage, strict=True, label="memory_place", timeout=300, cache_ttl="5m")
        except LLMUnavailable:
            answer, failed = "", failed + 1
        for key in spent:
            spent[key] += usage.get(key, 0)
        truncated = bool(usage.get("truncated"))
        cut += truncated
        found = None if truncated else place.parse_placed(answer, {f.id: f.fact_text for f in facts}, kind, sections, names,
                                                          (name, *cons.OWNER_NAMES))
        placed.update({str(i): v for i, v in (found or {}).items()})
        raw.append({"ids": [f.id for f in facts], "truncated": truncated, "answer": answer})
        private(path, json.dumps({"model": model, "placed": placed, "raw": raw}, ensure_ascii=False))
        print(f"{len(facts)} фактов → разложено {len(found or {})}, из них разрезано {sum(1 for v in (found or {}).values() if v.get('parts'))}, "
              f"обрыв: {'ДА' if truncated else 'нет'}", flush=True)
    return (f"обрывов: {cut}; без ответа: {failed}; токены {spent['input_tokens']}/{spent['output_tokens']}, "
            f"кеш записан {spent['cache_creation_input_tokens']}, прочитан {spent['cache_read_input_tokens']}; ${cost(model, spent):.4f}{stopped}")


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
    said, subjects = place.votes(files) if files else ({}, {})
    rows = {r.id: r for r in cons.load_facts(user_id, ids=sorted(subjects))}
    if a.scope == "memory":                      # everything Memory holds, not only the facts of the trial runs
        rows, subjects = everything(user_id)
    text, stats, groups = place.compare(said, subjects, rows, sections, list(files))
    uncovered = groups["all"] if a.scope == "memory" else groups[a.scope]
    if not (a.scope == "memory" and not (a.place_rest or a.placed)):     # the whole memory's list of texts is not needed to price it
        private(a.report, text)
    print(f"фактов {stats['facts']}; ответов проб на факт: {dict(sorted(stats['by_votes'].items()))}; согласны {stats['agree']}, "
          f"внутри темы {stats['same_topic']}, по темам {stats['different_topic']}, одна проба {stats['single']}; "
          f"не разложил никто: {sum(len(v) for v in groups['uncovered'].values())}; "
          f"спорных: {sum(len(v) for v in groups['disputed'].values())}; к модели ({a.scope}): "
          f"{sum(len(v) for v in uncovered.values())}; отчёт: {a.report}")
    model = MODELS[a.model]
    names = tuple(p["name"] for p in pg_people_repo.list_people(user_id) if p.get("name"))
    base: dict = {}
    earlier: dict = {}
    if a.keep:                                   # the facts that file already placed are not asked again
        with open(a.keep, encoding="utf-8") as f:
            earlier = json.load(f)
        base = earlier["placed"]
        uncovered = {k: [i for i in ids if str(i) not in base] for k, ids in uncovered.items()}
        print(f"оставлено прежних: {len(base)}; к модели: {sum(len(v) for v in uncovered.values())}")
    if a.redo or a.reparse:
        with open(a.redo or a.reparse, encoding="utf-8") as f:
            earlier = json.load(f)
        base = reparse(earlier, rows, sections, names) if a.reparse else earlier["placed"]
        if a.reparse:
            private(a.reparse_out, json.dumps({**earlier, "placed": base}, ensure_ascii=False))
            print(f"прочитано заново: {len(base)} фактов; файл {a.reparse_out}")
        else:
            uncovered = to_redo(base, rows, tuple(a.redo_only))
            print(f"заново: {sum(len(v) for v in uncovered.values())} фактов («общее» и «на проверку»)")
    todo = calls(uncovered, rows, subjects)
    if a.place_rest:
        print(await place_rest(todo, sections, model, a.place_rest, names, base, earlier.get("raw", []) if (a.redo or a.keep) else [],
                               a.stop_at))
    placed_path = a.place_rest or a.placed or a.reparse_out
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
    ap.add_argument("--from", dest="sources", nargs="*", default=[], help="answers.json files of earlier runs")
    ap.add_argument("--model", choices=sorted(MODELS), default="sonnet")
    ap.add_argument("--report", required=True)
    ap.add_argument("--scope", choices=("uncovered", "disputed", "all", "memory"), default="uncovered",
                    help="which facts the model places: nobody's, the ones the runs disagree on, all of the runs, "
                         "or every current fact of Memory")
    ap.add_argument("--price-rest", action="store_true")
    ap.add_argument("--place-rest", metavar="FILE")
    ap.add_argument("--placed", metavar="FILE", help="compare an earlier --place-rest answer with the old runs (free)")
    ap.add_argument("--reparse", metavar="FILE", help="read the saved answers of an earlier --place-rest again with today's rules (free)")
    ap.add_argument("--reparse-out", metavar="FILE", help="where --reparse writes the result")
    ap.add_argument("--stop-at", type=float, default=0.0, metavar="USD", help="with --place-rest: stop asking once the spend reaches this")
    ap.add_argument("--redo-only", nargs="+", default=[], metavar="PREFIX", help="with --redo: only «общее» of these sections («home.», «person.»)")
    ap.add_argument("--keep", metavar="FILE", help="with --scope memory: facts this placed file already has are kept, only the rest is asked")
    ap.add_argument("--redo", metavar="FILE", help="with --price-rest / --place-rest: only the facts that file placed in «общее» "
                                                   "or held for check; the rest is kept")
    a = ap.parse_args(argv)
    if a.reparse and not a.reparse_out:
        ap.error("--reparse needs --reparse-out")
    if a.keep and a.scope != "memory":
        ap.error("--keep goes with --scope memory")
    if a.redo and not (a.price_rest or a.place_rest):
        ap.error("--redo goes with --price-rest or --place-rest")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
