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
from core.repos import pg_memory_placement_repo as placement  # noqa: E402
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
    groups = [{"ids": ids[i:i + 2], "text": ""} for i in range(0, len(ids) - 1, 2)]
    if merge.mode_of(call) == "status":
        return json.dumps({"facts": [{"id": i, "kind": "correction", "of": ids[0]} for i in ids], "groups": groups[:len(ids) // 4]})
    return json.dumps({"groups": groups})


async def price(plans: list, sections: dict, model: str, saved: dict = None, redo_single: bool = False) -> str:
    total_in = total_out = n = 0
    for chunk, _done, blocks, _left in plans:
        for call in merge.packs(blocks, answered=merge.answered(blocks, (saved or {}).get(chunk.key, []), redo_single)):
            system, user = merge.prompt(chunk, call, sections, date.today())
            total_in += await count_input_tokens(system, user, model)
            total_out += await count_input_tokens("", mock_answer(call), model)
            n += 1
    price_in, price_out = models.PRICE_PER_MTOK[model]
    cost = lambda out: total_in / 1e6 * price_in + out / 1e6 * price_out  # noqa: E731
    return (f"вызовов: {n}; модель {model}\nвход (точно): {total_in} токенов; выход ~{total_out}\n"
            f"цена: ${cost(total_out):.4f}; потолок (каждый ответ на лимите {MAX_OUTPUT}): ${cost(MAX_OUTPUT * n):.4f}")


async def ask(plans: list, sections: dict, model: str, path: str, stop_at: float = 0.0, resume: bool = False,
              redo_single: bool = False) -> tuple:
    """The paid part. Every answer is saved at once: {chunk key: [{block keys, answer, truncated}]}."""
    if os.path.exists(path) and not resume:
        raise SystemExit(f"ERROR: {path} уже есть; оплаченные ответы не перезаписываются (--resume дописывает недостающее)")
    saved, spent, cut, failed, stopped = {}, {"input_tokens": 0, "output_tokens": 0}, 0, 0, ""
    if resume and os.path.exists(path):             # a run cut off by a restart goes on: the paid calls are not asked again
        with open(path, encoding="utf-8") as fh:
            saved = json.load(fh)["calls"]
        if redo_single:                              # the sorting of single-value sections is asked again: the old one is dropped
            saved = {k: [c for c in calls if c.get("mode") != "status"] for k, calls in saved.items()}
    price_in, price_out = models.PRICE_PER_MTOK[model]

    def now() -> float:
        return spent["input_tokens"] / 1e6 * price_in + spent["output_tokens"] / 1e6 * price_out
    for chunk, _done, blocks, _left in plans:
        for call in merge.packs(blocks, answered=merge.answered(blocks, saved.get(chunk.key, []), redo_single)):
            if stop_at and now() >= stop_at:            # the hard stop: what is done stays saved
                stopped = f"; СТОП: расход ${now():.4f} дошёл до ${stop_at}"
                break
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
            saved.setdefault(chunk.key, []).append({"blocks": [list(b.key) for b in call], "mode": merge.mode_of(call),
                                                    "ids": [e.ids[0] for b in call for e in b.entries], "answer": answer,
                                                    "truncated": truncated})
            private(path, json.dumps({"model": model, "calls": saved}, ensure_ascii=False))
            print(f"{chunk.key}: блоков {len(call)}, фактов {sum(len(b.entries) for b in call)}, "
                  f"обрыв: {'ДА' if truncated else 'нет'}", flush=True)
    return saved, (f"обрывов: {cut}; без ответа: {failed}; токены {spent['input_tokens']}/{spent['output_tokens']}, "
                   f"${now():.4f}{stopped}")


def found_groups(plans: list, saved: dict, sections: dict) -> tuple:
    """→ (groups, kinds, [calls that gave nothing]): groups {chunk key: {block key: [(ids, wording)]}}, kinds {chunk key: {fact id:
    (kind, section, of)}}. A cut or unreadable answer gives nothing: the facts of the call stay as they are."""
    groups: dict = {}
    kinds: dict = {}
    lost = []
    for chunk, _done, blocks, _left in plans:
        allowed = set(merge.cons.open_codes(sections, chunk.kind))
        for call in saved.get(chunk.key, []):
            asked = merge.call_blocks(blocks, call)
            keys = [b.key for b in asked]
            if call["truncated"] or not asked:
                lost.append((chunk.key, keys))
                continue
            found = merge.parse_groups(call["answer"], asked)
            sorted_ = merge.parse_kinds(call["answer"], asked, allowed) if call.get("mode") == "status" else {}
            if found is None or sorted_ is None:
                lost.append((chunk.key, keys))
                continue
            for n, ids, wording in found:
                if asked[n].single and call.get("mode") != "status":
                    continue                       # an old call that only looked for repeats: its groups ignore statuses and events
                groups.setdefault(chunk.key, {}).setdefault(keys[n], []).append((ids, wording))
            kinds.setdefault(chunk.key, {}).update(sorted_)
    return groups, kinds, lost


def cards_of(plans: list, groups: dict, sections: dict, kinds: dict = None) -> list:
    return [(chunk, merge.build(chunk, done, blocks, groups.get(chunk.key, {}), sections, (kinds or {}).get(chunk.key)))
            for chunk, done, blocks, _ in plans]


KINDS = (("question", "вопрос «что сейчас?»"), ("arcana", "в Arcana"), ("split", "разрез"), ("merge", "склейка"), ("list", "список"), ("history", "история («раньше»)"), ("drop", "отклонить"),
         ("check", "на проверку"), ("atelier", "в Ателье"), ("move", "перенос или правка текста"))


def kind_of(card: dict) -> str:
    """The sort of review card (the batch of section-only facts is not a card)."""
    if card["action"] == "split":
        return "split"
    if card["action"] == "drop":
        return "drop"
    if card["action"] == "arcana":
        return "arcana"
    if card["action"] == "choose":
        return "question"
    if card["action"] in ("appearance", "item", "routine"):
        return "atelier"
    if card.get("check"):
        return "check"
    if card["was"] or card.get("how") == "history":
        return "history"
    if card.get("how") == "list":
        return "list"
    if len(card["ids"]) > 1 or card.get("how") in ("cover", "model", "joined"):
        return "merge"
    return "move"


def breakdown(made: list, batch: list, held: int = 0) -> str:
    counts = {k: 0 for k, _ in KINDS}
    for card in made:
        counts[kind_of(card)] += 1
    lines = [f"пакетом (без карточек, только раздел): {len(batch)} фактов"]
    lines += [f"карточек «{name}»: {counts[k]}" for k, name in KINDS]
    tail = f"\nна проверку без раздела (в файле, карточки нет): {held}" if held else ""
    return "; ".join(lines[:1]) + "\n" + "\n".join(lines[1:]) + f"\nвсего карточек: {len(made)}" + tail


def examples(made: list, batch: list, rows: dict, sections: dict, held: list = (), per_kind: int = 6) -> str:
    """A private file for the owner: a few real cards of every sort and a few of the batch. Never goes to the repo."""
    names = {s.id: f"{s.topic_name} → {s.name}" for s in sections.values()}
    out = ["# Примеры по каждому виду (приватно)\n"]
    out.append(f"## Пакет: только раздел ({len(batch)} фактов)\n")
    for item in batch[:per_kind]:
        out.append(f"- {rows[item['id']].fact_text}  →  {names.get(item['section_id'], item['section_id'])}")
    for kind, name in KINDS:
        picked = [c for c in made if kind_of(c) == kind][:per_kind]
        out.append(f"\n## {name} ({sum(1 for c in made if kind_of(c) == kind)})\n")
        for card in picked:
            out.append(f"**{card['text'].replace(chr(10), ' | ')}**  [{names.get(card['section_id'], '')}]")
            out += [f"  - раньше: {w['fact']}" for w in card["was"]]
            if card.get("check"):
                out.append(f"  - проверь: {card['check']}")
            out += [f"  - из: {rows[i].fact_text}" for i in card["ids"] if i in rows]
            out += [f"  - часть: {p['text']}" for p in card.get("parts", [])]
    out.append(f"\n## на проверку, без карточки: нет раздела ({len(held)})\n")
    out += [f"- {fact}  — {why}" for fact, why in held]
    return "\n".join(out) + "\n"


def history_file(plans: list, results: list, sections: dict, names: list, extra: int = 3) -> str:
    """A private file for the owner: for the subjects asked for (by name) and for the `extra` most changed other ones, every
    section with one current value: the current text, «раньше», and what left the section (events, other facts).
    Real facts: it goes to the owner's disk, never to the repo."""
    done = {chunk.key: items for chunk, items in results}
    rows = []                                              # (chunk, block key, current items, moved items, score)
    for chunk, _done, blocks, _left in plans:
        texts = {f.id: f.text for f in chunk.facts}
        for block in blocks:
            if not block.single:
                continue
            ids = {e.ids[0] for e in block.entries}
            mine = [i for i in done[chunk.key] if set(i.all_ids) & ids]
            stay = [i for i in mine if i.section == block.key[0]]
            gone = [i for i in mine if i.section != block.key[0]]
            rows.append((chunk, block.key, stay, gone, sum(len(i.was) for i in stay) + len(gone), texts))
    wanted = [r for r in rows if any(n.lower() in r[0].name.lower() for n in names)]
    others = sorted((r for r in rows if r not in wanted and r[4]), key=lambda r: -r[4])[:extra]
    out = ["# История в разделах с одним значением (приватно)\n"]
    for chunk, key, stay, gone, _score, texts in wanted + others:
        section = sections[key[0]]
        out.append(f"\n## {chunk.name} — {section.topic_name} → {section.name}\n")
        current = [i for i in stay if not i.check]
        for item in current:
            if item.action == "choose":
                now, before = cons.written(item, next(c for c, _ in results if c.key == chunk.key), sections)
                chunk_ = next(c for c, _ in results if c.key == chunk.key)
                out.append(f"**ВОПРОС «что сейчас?»** ({item.why}); варианты:")
                out += [f"  - {v}" for v in [*cons.written_choices(item, chunk_, sections), now]]
                out += [f"  - раньше (точно): {old}" for old in before]
                continue
            now, before = cons.written(item, next(c for c, _ in results if c.key == chunk.key), sections)
            out.append(f"**сейчас:** {now}")
            out += [f"  - раньше: {old}" for old in before]
            if len(item.ids) > 1 or item.how == "joined":
                out += [f"  - из: {texts[i]}" for i in item.ids]
        out += [f"**на проверку (не второе «сейчас»):** {i.text} — {i.check}" for i in stay if i.check]
        if gone:
            out.append("\n**ушло из раздела (не статус):**")
            out += [f"  - → {sections[i.section].topic_name} → {sections[i.section].name}: {i.text}" for i in gone]
    return "\n".join(out) + "\n"


def to_cards(user_id: str, results: list, sections: dict) -> tuple:
    """What the results would make: (cards, stats, batch). Nothing is written. A fact on an open card, or one that has changed
    since the model read it, is skipped. `batch`: [{id, section_id, mark}] of the facts that only get a section."""
    find, covered = people_of(user_id), set(cleanup_covered(user_id))
    out, batch, stats = [], [], {"cards": 0, "changed_since": 0, "nothing_to_do": 0, "batch": 0}
    for chunk, items in results:
        rows = {r.id: r for r in cons.load_facts(user_id, ids=[f.id for f in chunk.facts])}
        marks = {str(f.id): f.mark for f in chunk.facts}
        cards_from_items(user_id, chunk.key, chunk, items, rows, marks, find, sections, covered, stats, out, batch)
    stats["cards"] = len(out)
    return out, stats, batch


async def run(a) -> int:
    from core.user_manager import get_user_id
    user_id = await get_user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    if a.undo_batch:
        print(placement.undo(user_id, a.undo_batch))
        return 0
    sections = pg_memory_taxonomy_repo.sections()
    model = MODELS[a.model]
    with open(a.placed, encoding="utf-8") as f:
        placed = json.load(f)["placed"]
    rows = {r.id: r for r in cons.load_facts(user_id, ids=sorted(int(i) for i in placed))}
    plans = planned(chunks_of(rows), placed, sections)
    os.makedirs(a.out, exist_ok=True)
    answers_path = os.path.join(a.out, "merge-answers.json")
    previous: dict = {}
    if os.path.exists(answers_path):                 # the paid answers of an earlier run: what they answered is not asked again
        with open(answers_path, encoding="utf-8") as fh:
            previous = json.load(fh)["calls"]
    saved, lost, note = dict(previous), [], "шаг 2 (модель) не запускался: прежние ответы, новые вызовы не сделаны"
    if a.run:
        saved, note = await ask(plans, sections, model, answers_path, a.stop_at, a.resume, a.redo_single)
    elif a.answers:
        with open(a.answers, encoding="utf-8") as f:
            saved = json.load(f)["calls"]
        note = f"ответы модели из {a.answers}"
    groups, kinds, lost = found_groups(plans, saved, sections)
    results = cards_of(plans, groups, sections, kinds)
    find = people_of(user_id)
    texts = {f.id: f.text for c in chunks_of(rows) for f in c.facts}

    def names(item, kind: str) -> tuple:
        move, about = find(item, kind, " ".join(texts[i] for i in item.all_ids))
        return (move or {}).get("name", ""), (about or {}).get("name", "")

    private(os.path.join(a.out, "before-after.md"), cons.report(results, sections, None, names))
    items = [i for _, found in results for i in found]
    held = sum(len(left) for *_, left in plans)
    if a.cards or a.apply:
        made, stats, batch = to_cards(user_id, results, sections)
        unplaced = [(texts[i], str(placed[str(i)].get("check") or "нет раздела")) for *_, left in plans for i in left]
        print(breakdown(made, batch, len(unplaced)))
        print(f"уже на месте: {stats['nothing_to_do']}; факт изменился с прочтения: {stats['changed_since']}")
        if a.show:
            private(os.path.join(a.out, "history.md"), history_file(plans, results, sections, a.show))
        private(os.path.join(a.out, "examples.md"), examples(made, batch, {r.id: r for r in rows.values()}, sections, unplaced))
        if a.apply:                               # only after the owner's «go apply», and after a dump of memories
            print(f"записано карточек: {repo.save(user_id, made, model)}")
            print(f"пакет: {placement.apply(user_id, batch, model)}")
    print(f"{note}\nфактов {len(rows)}; карточек {len(items)}; не разложены (на проверку или без раздела): {held}; "
          f"{cons.summary(items)}; вызовов без результата: {len(lost)}")
    if not a.run and not a.answers:
        print(await price(plans, sections, model, previous, a.redo_single))
        print("\nОЦЕНКА: модель не запускалась, ничего не записано.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tg-id", type=int, required=True)
    ap.add_argument("--placed", help="answer of scripts.memory_place --place-rest")
    ap.add_argument("--out", help="directory for before-after.md and merge-answers.json")
    ap.add_argument("--undo-batch", type=int, metavar="ID", help="put every fact of an applied batch of sections back (one command)")
    ap.add_argument("--model", choices=sorted(MODELS), default="sonnet")
    ap.add_argument("--redo-single", action="store_true", help="sort the facts of single-value sections again (the rules changed)")
    ap.add_argument("--resume", action="store_true", help="with --run: ask only the calls the answers file does not have")
    ap.add_argument("--stop-at", type=float, default=0.0, metavar="USD", help="with --run: stop asking once the spend reaches this")
    ap.add_argument("--show", nargs="+", default=[], metavar="NAME", help="write history.md for these subjects (and 3 more)")
    ap.add_argument("--cards", action="store_true", help="count the cards the result would make (nothing is written)")
    ap.add_argument("--apply", action="store_true", help="WRITE the cards for review; only after the owner's «go apply»")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="call the model (PAID)")
    mode.add_argument("--answers", help="merge-answers.json of an earlier run: rebuild, free")
    a = ap.parse_args(argv)
    if not a.undo_batch and not (a.placed and a.out):
        ap.error("--placed and --out are required")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
