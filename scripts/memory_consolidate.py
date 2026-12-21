#!/usr/bin/env python3
"""scripts/memory_consolidate.py — gather and file the old facts (#424, ADR-0058 §12).

Three steps, each on its own:
    estimate (default)  — chunks, exact input tokens and the price. The model is not run, nothing is written.
    --run --out DIR     — calls the model (PAID), writes `answers.json` and `before-after.md` to DIR. No database writes.
    --apply --answers F — review cards from saved answers. The model is not called. Facts change only on the screen.

`--pilot --person NAME` limits estimate and run to the trial: that person's card, the owner's partners, her food.
`--same-as answers.json` takes the facts of an earlier run again (its answers are not used).
`--close-old` with `--apply` closes the open cards of the earlier cleanup. Files hold private facts: mode 600, never in
the repository or a log.

    python -m scripts.memory_consolidate --tg-id 123 --pilot --person Тучка
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("LLM_KEY_SCOPE", "tools")   # LLM only through ANTHROPIC_API_KEY_TOOLS, never the bots' key

from core import memory_consolidate as cons, models  # noqa: E402
from core.claude_client import LLMUnavailable, ask_claude, count_input_tokens  # noqa: E402
from core.repos import pg_memory_cleanup_repo as cleanup  # noqa: E402
from core.repos import pg_memory_consolidate_repo as repo  # noqa: E402
from core.repos import pg_memory_taxonomy_repo  # noqa: E402

MODELS = {"5.5": models.HAIKU_NEW, "4.5": models.HAIKU_DEFAULT}
MAX_OUTPUT = 16000            # answer limit of a chunk, several times what a chunk of 60 facts needs


def price(model: str, tokens_in: int, tokens_out: int) -> float:
    price_in, price_out = models.PRICE_PER_MTOK[model]
    return tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out


def same_as(user_id: str, path: str) -> list:
    """The chunks of the facts an earlier run had (its answers are not used), cut the current way."""
    with open(path, encoding="utf-8") as f:
        old = json.load(f)
    out, cards_ = [], []
    for key, saved in old.items():
        rows = cons.load_facts(user_id, ids=[int(i) for i in saved["marks"]])
        if saved["kind"] == cons.SELF:
            out.append(cons.Chunk(key, cons.SELF, "Кай", [cons._fact(r) for r in rows]))
        else:
            cards_ += rows
    return cons.chunks(cards_) + out


def people_of(user_id: str):
    """→ find(item, kind, texts) = (card to move to | None, whom else it is about | None), both as {id, name}."""
    from core.repos import pg_people_repo as prepo

    def one(mention: str, quote: str):
        found, _ = prepo.resolve_mention(user_id, mention, quote) if mention else ([], [])
        return found[0] if len(found) == 1 else None

    def find(item, kind: str, texts: str) -> tuple:
        if kind != cons.SELF or item.action != "keep":
            return None, None
        move = None
        if item.section.startswith("person."):
            move = one(item.whose, texts)
            if not move:                           # no card to move to: it stays with the owner
                item.section = "relationships.general"
        if move:
            return move, None
        about = one(item.about or item.whose, texts)
        if not about:                              # the model named nobody: whom does the text itself name
            named = {p["id"]: p for p in (one(w, texts) for w in re.findall(r"[А-ЯЁA-Z][а-яёa-z]+", texts)) if p}
            about = next(iter(named.values())) if len(named) == 1 else None
        return None, about

    return find


def max_output(chunk) -> int:
    """A part that had to stay whole and is bigger than usual gets a bigger answer limit."""
    return MAX_OUTPUT * 2 if len(chunk.facts) > cons.MAX_CHUNK * 3 // 2 else MAX_OUTPUT


def select(user_id: str, *, pilot: bool = False, person_id: int = 0, skip_keys: tuple = ()) -> list:
    rows = cons.load_facts(user_id, skip_ids=cleanup_covered(user_id))
    found = cons.chunks(rows)
    if pilot:
        found = cons.pilot(found, person_id)
    return [c for c in found if c.key not in skip_keys]


def cleanup_covered(user_id: str) -> list:
    """Facts already on a consolidation card (the cards of the earlier cleanup do not count)."""
    return [i for g in cleanup.live(user_id) if g["kind"] == repo.KIND for i in (s["id"] for s in g["sources"])]


def mock_answer(chunk) -> str:
    """The answer if nothing merged: every fact as its own item. Its size is the realistic upper bound of the output."""
    return json.dumps({"groups": [{"ids": [f.id], "section": "person.general", "changed": False, "text": f.text,
                                   "about": "", "whose": "", "new_section": "", "name": "", "steps": []}
                                  for f in chunk.facts]}, ensure_ascii=False)


async def estimate(found: list, sections: dict, model: str) -> str:
    lines, total_in, total_out = [], 0, 0
    for chunk in found:
        system, user = cons.prompt(chunk, sections, date.today())
        tokens_in = await count_input_tokens(system, user, model)
        tokens_out = await count_input_tokens("", mock_answer(chunk), model)
        total_in, total_out = total_in + tokens_in, total_out + tokens_out
        lines.append(f"{chunk.key}: фактов {len(chunk.facts)}, вход {tokens_in}, выход до ~{tokens_out}")
    ceiling = price(model, total_in, sum(max_output(c) for c in found))
    lines += [f"кусков: {len(found)}; фактов: {sum(len(c.facts) for c in found)}; модель {model}",
              f"вход (точно): {total_in} токенов; выход, если ничего не склеится: {total_out}",
              f"цена: ${price(model, total_in, total_out):.4f}; потолок (все ответы на лимите токенов): ${ceiling:.4f}"]
    return "\n".join(lines)


def _private(path: str, value: str) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(value)


async def run_model(found: list, sections: dict, model: str, out: str, user_id: str = "") -> str:
    os.makedirs(out, mode=0o700, exist_ok=True)
    path = os.path.join(out, "answers.json")
    if os.path.exists(path):
        raise SystemExit(f"ERROR: {path} уже есть; оплаченные ответы не перезаписываются, нужна другая --out")
    answers, results, failed, tokens, cut = {}, [], {}, {"input_tokens": 0, "output_tokens": 0}, 0
    for chunk in found:
        system, user = cons.prompt(chunk, sections, date.today())
        usage: dict = {}
        try:
            answer = await ask_claude(user, system=system, model=model, role="parse", temperature=0,
                                      max_tokens=max_output(chunk), usage_out=usage, strict=True,
                                      label="memory_consolidate", timeout=600)
        except LLMUnavailable:
            answer = ""
            failed[chunk.key] = "модель не ответила"
        for key in tokens:
            tokens[key] += usage.get(key, 0)
        truncated = bool(usage.get("truncated"))
        cut += truncated
        answers[chunk.key] = {"kind": chunk.kind, "name": chunk.name, "person_id": chunk.person_id,
                              "marks": {str(f.id): f.mark for f in chunk.facts}, "answer": answer, "model": model,
                              "truncated": truncated}
        _private(path, json.dumps(answers, ensure_ascii=False))       # after every chunk: a paid answer is not lost
        items = None if truncated else cons.parse_answer(answer, chunk, sections)
        if truncated:
            failed[chunk.key] = "обрыв по лимиту токенов"
        elif items is None:
            failed.setdefault(chunk.key, "ответ не разобран")
        results.append((chunk, items or []))
        print(f"{chunk.key}: фактов {len(chunk.facts)}, выход {usage.get('output_tokens', 0)} из {max_output(chunk)}, "
              f"обрыв: {'ДА' if truncated else 'нет'} → карточек {len(items or [])}, {cons.summary(items or [])}"
              + (f", ПРОВАЛЕН: {failed[chunk.key]}" if chunk.key in failed else ""), flush=True)
    find, texts = people_of(user_id), {f.id: f.text for c in found for f in c.facts}

    def names(item, kind: str) -> tuple:
        move, about = find(item, kind, " ".join(texts[i] for i in item.all_ids))
        return (move or {}).get("name", ""), (about or {}).get("name", "")

    _private(os.path.join(out, "before-after.md"), cons.report(results, sections, failed, names))
    return (f"обрывов: {cut}; токены {tokens['input_tokens']}/{tokens['output_tokens']}, "
            f"${price(model, tokens['input_tokens'], tokens['output_tokens']):.4f}; файлы в {out}")


def card_for(key: str, chunk, item, rows: dict, marks: dict, find, sections: dict, batched: bool = False) -> tuple:
    """One item of a chunk → (the card to save | None, why there is none: «nothing_to_do» / «batch»). With `batched`, a fact that
    changes nothing but its section is not a card: the second value is «batch» and the first is its entry
    {id, section_id, mark} (a fact already in that section is «nothing_to_do»)."""
    sources = item.all_ids
    one = rows[sources[0]]
    if item.action == "split":                       # a compound fact: its parts become new facts, one card for all of them
        parts = []
        for part in item.parts:
            move, about = find(part, chunk.kind, part.text)                # may correct the section
            section = sections.get(part.section)
            now, _ = cons.written(part, chunk, sections)
            parts.append({"text": now, "section_id": section.id if section else None, "person": (move or {}).get("id"),
                          "related": (about or {}).get("id"), "to_self": chunk.kind == cons.PERSON and part.section == cons.FEELINGS})
        return {"ids": item.ids, "was": [], "text": "\n".join(p["text"] for p in parts), "category": one.category,
                "section_id": None, "subject": f"{key.split(':')[0]}:{chunk.person_id or chunk.name}", "action": "split",
                "marks": {str(i): marks[str(i)] for i in sources}, "related": None, "person": None, "to_self": False,
                "new_section": "", "name": "", "steps": [], "check": "", "how": "split", "options": [], "parts": parts}, ""
    move, about = find(item, chunk.kind, " ".join(rows[i].fact_text for i in sources))   # may correct the section
    section = sections.get(item.section)
    plain = (len(sources) == 1 and item.action == "keep" and item.text == one.fact_text and section and not move
             and not about and not item.new_section and not item.check
             and not (chunk.kind == cons.PERSON and item.section == cons.FEELINGS))
    if plain and one.review_status == "confirmed" and one.section_id == section.id:
        return None, "nothing_to_do"                  # confirmed, filed, unchanged: no card
    if plain and batched:
        if one.section_id == section.id:
            return None, "nothing_to_do"
        return {"id": one.id, "section_id": section.id, "mark": marks[str(one.id)]}, "batch"
    now, before = cons.written(item, chunk, sections)
    options = ([{"text": v, "ids": w[1]} for v, w in zip(cons.written_choices(item, chunk, sections), item.choices)]
               + [{"text": now, "ids": item.ids}] if item.action == "choose" else [])
    return {"ids": item.ids, "was": [{"fact": v, "ids": w[1]} for v, w in zip(before, item.was)],
            "options": options,
            "text": now, "category": rows[item.ids[-1]].category,
            "section_id": section.id if section else None,
            "subject": f"{key.split(':')[0]}:{move['id'] if move else chunk.person_id or chunk.name}",
            "action": item.action, "marks": {str(i): marks[str(i)] for i in sources},
            "related": (about or {}).get("id"), "person": (move or {}).get("id"),
            "to_self": chunk.kind == cons.PERSON and item.section == cons.FEELINGS,
            "new_section": item.new_section, "name": item.name, "steps": item.steps, "check": item.check,
            "how": item.how}, ""


def cards_of(user_id: str, key: str, chunk, items: list, rows: dict, marks: dict, find, sections: dict, covered: set,
             stats: dict, out: list, batch: list = None) -> None:
    """The items of one chunk → cards appended to `out`. An item whose fact changed since the model saw it, or that is
    already on a card, is skipped with the card that holds it."""
    for item in items:
        if any(i in covered or i not in rows or rows[i].mark != marks[str(i)] for i in item.all_ids):
            stats["changed_since"] += 1
            continue
        card, why = card_for(key, chunk, item, rows, marks, find, sections, batch is not None)
        if why == "batch":
            batch.append(card)
            stats["batch"] = stats.get("batch", 0) + 1
        elif card is None:
            stats[why] += 1
        else:
            out.append(card)


def cards(user_id: str, answers: dict, sections: dict) -> tuple:
    """Saved answers → cards. A fact changed since the run is skipped with the card that holds it."""
    find = people_of(user_id)
    covered = set(cleanup_covered(user_id))
    out, stats = [], {"cards": 0, "changed_since": 0, "nothing_to_do": 0, "truncated": 0}
    for key, saved in answers.items():
        if saved.get("truncated"):                 # a cut answer is never proposed, whatever could be read of it
            stats["truncated"] += 1
            continue
        ids = [int(i) for i in saved["marks"]]
        rows = {r.id: r for r in cons.load_facts(user_id, ids=ids)}
        # a fact that is gone keeps its place as an empty one, so that the card holding it is skipped, not shortened
        chunk = cons.Chunk(key, saved["kind"], saved["name"],
                           [cons._fact(rows[i]) if i in rows else cons.Fact(i, "", "", None, None, None, "")
                            for i in ids], saved["person_id"])
        cards_of(user_id, key, chunk, cons.parse_answer(saved["answer"], chunk, sections) or [], rows, saved["marks"],
                 find, sections, covered, stats, out)
    stats["cards"] = len(out)
    return out, stats


async def _user_id(tg_id: int):
    from core.user_manager import get_user_id
    return await get_user_id(tg_id)


def _person(user_id: str, name: str) -> int:
    from core.repos import pg_people_repo as prepo
    found, offered = prepo.resolve_mention(user_id, name, name)
    people = found or offered
    if len(people) != 1:
        raise SystemExit("ERROR: --person должен указывать на одного человека; найдено: "
                         + (", ".join(str(p["id"]) for p in people) or "никого") + " (можно --person-id)")
    return int(people[0]["id"])


async def run(a) -> int:
    user_id = await _user_id(a.tg_id)
    if not user_id:
        print("ERROR: no user for this telegram id", file=sys.stderr)
        return 2
    sections = pg_memory_taxonomy_repo.sections()
    model = MODELS[a.model]
    if a.apply:
        answers: dict = {}
        for path in a.answers:
            with open(path, encoding="utf-8") as f:
                answers.update(json.load(f))
        if a.close_old:
            print(f"старых карточек закрыто: {repo.close_old(user_id)}")
        made, stats = cards(user_id, answers, sections)
        used = next((v["model"] for v in answers.values()), model)
        repo.save(user_id, made, used)
        print(f"карточек создано: {stats['cards']}; "
              f"пропущено (факт изменился): {stats['changed_since']}; уже на месте: {stats['nothing_to_do']}; "
              f"оборванных кусков: {stats['truncated']}")
        return 0
    person_id = a.person_id or (_person(user_id, a.person) if a.person else 0)
    if a.pilot and not person_id:
        print("ERROR: --pilot needs --person or --person-id", file=sys.stderr)
        return 2
    skip: tuple = ()
    for path in a.skip:
        with open(path, encoding="utf-8") as f:
            skip += tuple(json.load(f))
    found = (same_as(user_id, a.same_as) if a.same_as
             else select(user_id, pilot=a.pilot, person_id=person_id, skip_keys=skip))
    if a.run:
        print(await run_model(found, sections, model, a.out, user_id))
    else:
        print(await estimate(found, sections, model))
        print("\nОЦЕНКА: модель не запускалась, ничего не записано.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tg-id", type=int, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="call the model (paid)")
    mode.add_argument("--apply", action="store_true", help="cards from saved answers, no model")
    ap.add_argument("--out", help="directory for --run")
    ap.add_argument("--answers", nargs="+", default=[], help="answers.json files for --apply")
    ap.add_argument("--skip", nargs="+", default=[], help="answers.json files whose chunks are done")
    ap.add_argument("--close-old", action="store_true")
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--same-as", help="answers.json of an earlier run: take the same facts again")
    ap.add_argument("--person")
    ap.add_argument("--person-id", type=int)
    ap.add_argument("--model", choices=sorted(MODELS), default="5.5")
    a = ap.parse_args(argv)
    if a.run and not a.out:
        ap.error("--run needs --out")
    if a.apply and not a.answers:
        ap.error("--apply needs --answers")
    logging.basicConfig(level=logging.ERROR)
    return asyncio.run(run(a))


if __name__ == "__main__":
    sys.exit(main())
