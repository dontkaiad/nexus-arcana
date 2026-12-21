#!/usr/bin/env python3
"""scripts/memory_merge.py — steps 2 and 3 of the consolidation (#424, ADR-0058 §12): from the placed facts to the cards.

    python -m scripts.memory_merge --tg-id 123 --placed placed.json --out DIR            free: step 3 only, price of step 2
    python -m scripts.memory_merge --tg-id 123 --placed placed.json --out DIR --run      PAID (only after the owner's yes)
    python -m scripts.memory_merge --tg-id 123 --placed placed.json --out DIR --answers merge.json   rebuild, free

`placed.json` is the answer of `scripts.memory_place --place-rest`. The model only says which facts repeat each other or are
items of one list; texts and history are code. Files are written with mode 600 (they hold facts); nothing goes to Memory."""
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

from core import memory_consolidate as cons, memory_merge as merge, memory_place as place, models  # noqa: E402
from core.claude_client import LLMUnavailable, ask_claude, count_input_tokens  # noqa: E402
from core.repos import pg_memory_taxonomy_repo  # noqa: E402
from core.repos import pg_memory_consolidate_repo as repo  # noqa: E402
from scripts.memory_consolidate import card_for, cards_of as cards_from_items, cleanup_covered, people_of  # noqa: E402
from scripts.memory_place import MODELS, private  # noqa: E402

MAX_OUTPUT = 3000


def chunks_of(rows: dict) -> list:
    """One chunk per subject, whole: the groups are made inside a section, so nothing is cut."""
    by_subject: dict = {}
    for row in rows.values():
        by_subject.setdefault(place.subject_key(row), []).append(row)
    out = []
    for key, found in sorted(by_subject.items()):
        kind = place.kind_of(found[0])
        name = found[0].person if kind == cons.PERSON else found[0].cat if kind == cons.CAT else "Кай"
        out.append(cons.Chunk(key, kind, name or "", [cons._fact(r) for r in found], found[0].person_id if kind == cons.PERSON else None))
    return out


def planned(chunks: list, placed: dict, sections: dict) -> list:
    return [(c, *merge.plan(c, placed, sections)) for c in chunks]


def mock_answer(call) -> str:
    """The answer if every fact were paired with the next: the realistic upper bound of the output."""
    ids = [e.ids[0] for b in call for e in b.entries]
    return json.dumps({"groups": [{"ids": ids[i:i + 2], "text": ""} for i in range(0, len(ids) - 1, 2)]})


async def price(plans: list, sections: dict, model: str) -> str:
    total_in = total_out = n = 0
    for chunk, _done, blocks, _left in plans:
        for call in merge.packs(blocks):
            system, user = merge.prompt(chunk, call, sections, date.today())
            total_in += await count_input_tokens(system, user, model)
            total_out += await count_input_tokens("", mock_answer(call), model)
            n += 1
    price_in, price_out = models.PRICE_PER_MTOK[model]
    cost = lambda out: total_in / 1e6 * price_in + out / 1e6 * price_out  # noqa: E731
    return (f"вызовов: {n}; модель {model}\nвход (точно): {total_in} токенов; выход ~{total_out}\n"
            f"цена: ${cost(total_out):.4f}; потолок (каждый ответ на лимите {MAX_OUTPUT}): ${cost(MAX_OUTPUT * n):.4f}")


async def ask(plans: list, sections: dict, model: str, path: str) -> tuple:
    """The paid part. Every answer is saved at once: {chunk key: [{block keys, answer, truncated}]}."""
    if os.path.exists(path):
        raise SystemExit(f"ERROR: {path} уже есть; оплаченные ответы не перезаписываются")
    saved, spent, cut, failed = {}, {"input_tokens": 0, "output_tokens": 0}, 0, 0
    for chunk, _done, blocks, _left in plans:
        for call in merge.packs(blocks):
            system, user = merge.prompt(chunk, call, sections, date.today())
            usage: dict = {}
            try:
                answer = await ask_claude(user, system=system, model=model, role="parse", temperature=0,
                                          max_tokens=MAX_OUTPUT, usage_out=usage, strict=True, label="memory_merge", timeout=300)
            except LLMUnavailable:
                answer, failed = "", failed + 1
            for key in spent:
                spent[key] += usage.get(key, 0)
            truncated = bool(usage.get("truncated"))
            cut += truncated
            saved.setdefault(chunk.key, []).append({"blocks": [list(b.key) for b in call], "answer": answer, "truncated": truncated})
            private(path, json.dumps({"model": model, "calls": saved}, ensure_ascii=False))
            print(f"{chunk.key}: блоков {len(call)}, фактов {sum(len(b.entries) for b in call)}, "
                  f"обрыв: {'ДА' if truncated else 'нет'}", flush=True)
    price_in, price_out = models.PRICE_PER_MTOK[model]
    return saved, (f"обрывов: {cut}; без ответа: {failed}; токены {spent['input_tokens']}/{spent['output_tokens']}, "
                   f"${spent['input_tokens'] / 1e6 * price_in + spent['output_tokens'] / 1e6 * price_out:.4f}")


def found_groups(plans: list, saved: dict) -> tuple:
    """→ ({chunk key: {block key: [(ids, wording)]}}, [calls that gave nothing]): a cut or unreadable answer merges nothing."""
    out: dict = {}
    lost = []
    for chunk, _done, blocks, _left in plans:
        for call in saved.get(chunk.key, []):
            keys = [tuple(k) for k in call["blocks"]]
            parts = [b for b in merge.packs(blocks) if [x.key for x in b] == keys]
            found = None if call["truncated"] or not parts else merge.parse_groups(call["answer"], parts[0])
            if found is None:
                lost.append((chunk.key, keys))
                continue
            for n, ids, wording in found:
                out.setdefault(chunk.key, {}).setdefault(keys[n], []).append((ids, wording))
    return out, lost


def cards_of(plans: list, groups: dict, sections: dict) -> list:
    return [(chunk, merge.build(chunk, done, blocks, groups.get(chunk.key, {}), sections)) for chunk, done, blocks, _ in plans]


def to_cards(user_id: str, results: list, sections: dict) -> tuple:
    """The cards the results would make: (cards, stats). Nothing is written. A fact on an open card, or one that has changed
    since the model read it, is skipped."""
    find, covered = people_of(user_id), set(cleanup_covered(user_id))
    out, stats = [], {"cards": 0, "changed_since": 0, "nothing_to_do": 0}
    for chunk, items in results:
        rows = {r.id: r for r in cons.load_facts(user_id, ids=[f.id for f in chunk.facts])}
        marks = {str(f.id): f.mark for f in chunk.facts}
        cards_from_items(user_id, chunk.key, chunk, items, rows, marks, find, sections, covered, stats, out)
    stats["cards"] = len(out)
    return out, stats


async def run(a) -> int:
    from core.user_manager import get_user_id
    user_id = await get_user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    sections = pg_memory_taxonomy_repo.sections()
    model = MODELS[a.model]
    with open(a.placed, encoding="utf-8") as f:
        placed = json.load(f)["placed"]
    rows = {r.id: r for r in cons.load_facts(user_id, ids=sorted(int(i) for i in placed))}
    plans = planned(chunks_of(rows), placed, sections)
    os.makedirs(a.out, exist_ok=True)
    answers_path = os.path.join(a.out, "merge-answers.json")
    saved, lost, note = {}, [], "шаг 2 (модель) не запускался: только история по датам"
    if a.run:
        saved, note = await ask(plans, sections, model, answers_path)
    elif a.answers:
        with open(a.answers, encoding="utf-8") as f:
            saved = json.load(f)["calls"]
        note = f"ответы модели из {a.answers}"
    groups, lost = found_groups(plans, saved)
    results = cards_of(plans, groups, sections)
    find = people_of(user_id)
    texts = {f.id: f.text for c in chunks_of(rows) for f in c.facts}

    def names(item, kind: str) -> tuple:
        move, about = find(item, kind, " ".join(texts[i] for i in item.all_ids))
        return (move or {}).get("name", ""), (about or {}).get("name", "")

    private(os.path.join(a.out, "before-after.md"), cons.report(results, sections, None, names))
    items = [i for _, found in results for i in found]
    held = sum(len(left) for *_, left in plans)
    if a.cards or a.apply:
        made, stats = to_cards(user_id, results, sections)
        splits = sum(1 for c in made if c["action"] == "split")
        print(f"карточек: {stats['cards']} (из них разрезанных фактов: {splits}); уже на месте: {stats['nothing_to_do']}; "
              f"факт изменился: {stats['changed_since']}")
        if a.apply:                               # only after the owner's «go apply», and after a dump of memories
            print(f"записано карточек: {repo.save(user_id, made, model)}")
    print(f"{note}\nфактов {len(rows)}; карточек {len(items)}; не разложены (на проверку или без раздела): {held}; "
          f"{cons.summary(items)}; вызовов без результата: {len(lost)}")
    if not a.run and not a.answers:
        print(await price(plans, sections, model))
        print("\nОЦЕНКА: модель не запускалась, ничего не записано.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tg-id", type=int, required=True)
    ap.add_argument("--placed", required=True, help="answer of scripts.memory_place --place-rest")
    ap.add_argument("--out", required=True, help="directory for before-after.md and merge-answers.json")
    ap.add_argument("--model", choices=sorted(MODELS), default="sonnet")
    ap.add_argument("--cards", action="store_true", help="count the cards the result would make (nothing is written)")
    ap.add_argument("--apply", action="store_true", help="WRITE the cards for review; only after the owner's «go apply»")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="call the model (PAID)")
    mode.add_argument("--answers", help="merge-answers.json of an earlier run: rebuild, free")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
