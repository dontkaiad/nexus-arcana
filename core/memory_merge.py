"""core/memory_merge.py — steps 2 and 3 of the consolidation (#424, ADR-0058 §12), after every fact has its section.

Step 2, inside one section of one subject: the model only says which facts repeat each other or are items of one list;
the text of a group is built by code (`memory_consolidate.compose`: one fact covers the rest → a list → the model's wording
if it passes the word check → the sources joined). In a section that holds one current value (`single_current`: who he is,
where he lives, work) the same call first sorts the facts: a status of this section, a correction of a status («не был
родственником»), an event (goes to «наша история») or something else (goes to its own section). Step 3, no model: the history is
built from the statuses only, ordered by the date written in the text or the date of the source message; the latest is
current, the rest go to «раньше»; a correction is written after the status it corrects and never replaces it. Facts of a
practice client (debts, payments) are never merged: they are cards «в Arcana». Nothing is written to Memory here."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import memory_consolidate as cons
from core import memory_place_guide as guide

HISTORY = "person.history"                    # where the events of a person go
PSEUDO_CODES = (cons.DROP_APP, cons.CARE_ITEM, cons.CARE_ROUTINE)
BATCH = 40                                    # facts in one model call, over all its blocks

SYSTEM = """Ты находишь в записях памяти Кай повторы и пункты одного списка. Все записи — об одном субъекте, он назван в начале.
Записи разбиты на блоки: в блоке записи одного раздела памяти. Тексты записей ты НЕ переписываешь: итог собирает программа.

Группа — это:
- повтор: одна и та же мысль разными словами («любит груши» и «груши — её любимое»);
- список: однородные пункты одного списка в одном блоке («не ест лук», «не ест грибы», «аллергия на орехи, мёд»).
Разные вещи, разные события, разных людей НЕ объединяй. «ест» и «любит», «не тянет» и «не пьёт» — не одно и то же.
Сомневаешься — не объединяй. Запись без пары в группы не попадает. Номер записи — не больше чем в одной группе, группа
не выходит за пределы блока.
text — только для группы-повтора: одна фраза словами этих записей, без единого нового и без единого потерянного слова
(числа, даты, имена тоже). Для списка и когда не получается — пустая строка.
Интимные и сексуальные подробности — обычные факты, не смягчай.

Ответ — только JSON без пояснений и markdown:
{"groups": [{"ids": [1, 2], "text": ""}]}"""


STATUS_SYSTEM = """Ты разбираешь записи памяти Кай одного раздела, где хранится ОДНО текущее значение («кто это», «где живёт»,
«работа»). Субъект назван в начале, раздел и дата каждой записи тоже. Для каждой записи скажи, что это (kind):
- status — значение ИМЕННО этого раздела: кем человек был или есть для Кай, где он жил или живёт, где работал или работает.
  Старое значение тоже status: какое из них текущее, программа решит по датам.
- correction — поправка или отрицание к статусу: «не был родственником», «не бывший коллега», «на самом деле не …». Это не новое значение,
  а уточнение; в of — номер записи-статуса, к которой она относится (если ясно).
- event — событие с датой: встреча, приглашение, поездка, ссора, подарок, разговор, история отношений. Событие — не статус.
- other — всё остальное: собственность, деньги, планы, характер, чувства, привычки. В section — код раздела из списка ниже,
  куда запись относится; ни один не подходит — «общее» этого субъекта.
Несколько одновременно верных вещей — это не смена статуса. «Живёт в Сочи», «есть квартира в Пскове», «недвижимость в
Туле»: в разделе «где живёт» статус — только место, где человек живёт; квартира, деньги на жильё, недвижимость — other.
Сомневаешься между status и event — event. Тексты записей не переписывай.
Определение раздела дано под названием блока: всё, что в него не входит (планы, сделки, прочее про жильё,
чужие события), — не status. Повадки и характер животных — other, раздел cats_general.general.
Повторы: записи-статусы, которые говорят одно и то же, дай группой в groups (ids — не меньше двух номеров, text — пустая строка).
Каждая запись блока должна быть в facts ровно один раз.

Ответ — только JSON без пояснений и markdown:
{"facts": [{"id": 1, "kind": "status"}, {"id": 2, "kind": "correction", "of": 1}, {"id": 3, "kind": "event"},
           {"id": 4, "kind": "other", "section": "person.general"}], "groups": [{"ids": [1, 5], "text": ""}]}"""

KINDS = ("status", "correction", "event", "other")
# a correction of a status, not a new one: «не был родственником», «не бывший коллега», «не являлся …»
_NEGATION = re.compile(r"(?<![а-яё])не\s+(?:был[аио]?|являл\w+|является|бывш\w+|муж\w*|жена|жён\w+|супруг\w*)(?![а-яё])", re.I)
# the data of a practice client: a debt, a payment for a work, «клиентка практики» — never merged in the core
_PAY = r"(?:долг\w*|задолж\w*|должн\w+|предоплат\w*|оплат\w*|заплат\w*|оплач\w*|бартер\w*)"
_WORK = r"(?:клиент\w*|расклад\w*|ритуал\w*|сеанс\w*|консультаци\w*|приворот\w*|отворот\w*)"
_CLIENT = re.compile(rf"клиентк\w*(?:\s+\w+){{0,2}}\s+практик\w*|{_PAY}[^.;]{{0,80}}{_WORK}|{_WORK}[^.;]{{0,80}}{_PAY}", re.I)


@dataclass
class Block:
    key: Tuple[str, str]                       # (section, whom it is about)
    entries: List[cons.Item]                   # one fact each: what may still be merged
    single: bool = False                       # a section with one current value: its facts are sorted first


# ── routing: which facts may be merged at all ────────────────────────────────

def plan(chunk: cons.Chunk, placed: Dict[str, dict], sections: Dict[str, Any]) -> Tuple[List[cons.Item], List[Block], List[int]]:
    """→ (items that are final, the blocks to merge, the facts left as they are because they have no section or are held)."""
    facts = {f.id: f for f in chunk.facts}
    allowed = set(cons.open_codes(sections, chunk.kind))
    done: List[cons.Item] = []
    blocks: Dict[Tuple[str, str], Block] = {}
    left: List[int] = []
    for fact in chunk.facts:
        value = placed.get(str(fact.id))
        if _CLIENT.search(fact.text) and not str((value or {}).get("section") or "").startswith(("drop.", "atelier.")):
            code = str((value or {}).get("section") or "")
            done.append(cons.Item(fact.text, code if code in allowed else "", [fact.id], action="arcana", how="one"))
            continue                                  # a practice client's data: a card «в Arcana», never merged here
        if not value:
            left.append(fact.id)
            continue
        if value.get("parts"):                          # a cut fact: its parts become new facts on «go apply»
            cut = _cut(chunk, fact, value, facts, allowed, sections)
            if cut is not None:
                done.append(cut)
                continue
        if value.get("check") or not value.get("section"):
            held = _held(chunk, fact, value, facts, allowed, sections)
            if held is None:
                left.append(fact.id)
            else:
                done.append(held)
            continue
        whose, elsewhere = cons.leaving(chunk, fact, sections)
        final, entry = cons.route(chunk, facts, sections, allowed, [fact.id], value, elsewhere or value["section"],
                                  whose or str(value.get("whose") or ""))
        done.extend(final)
        if entry is None:
            if not final:
                left.append(fact.id)
            continue
        entry.text, entry.how = fact.text, "one"
        key = (entry.section, entry.about or entry.whose)
        section = sections.get(entry.section)
        blocks.setdefault(key, Block(key, [], bool(section and section.single_current))).entries.append(entry)
    return done, list(blocks.values()), left


def _held(chunk: cons.Chunk, fact: cons.Fact, value: dict, facts: Dict[int, cons.Fact], allowed: set,
          sections: Dict[str, Any]) -> Optional[cons.Item]:
    """A fact held for check that still has a section of the reference: a card that says why it needs a look. One with no
    usable section stays out of the cards (the report lists it)."""
    code = str(value.get("section") or "")
    if not value.get("check") or code not in allowed:
        return None
    done, entry = cons.route(chunk, facts, sections, allowed, [fact.id], value, code, str(value.get("whose") or ""))
    if done or entry is None:
        return None
    entry.text, entry.how, entry.check = fact.text, "one", str(value["check"])
    return entry


def _cut(chunk: cons.Chunk, fact: cons.Fact, value: dict, facts: Dict[int, cons.Fact], allowed: set,
         sections: Dict[str, Any]) -> Optional[cons.Item]:
    """The «split» item of a cut fact, or None: a part with no section, one held for check, or one that goes to an app
    of its own (the Atelier, the cats) is not applied, and the fact stays whole under its own placement."""
    parts: List[cons.Item] = []
    for raw in value["parts"]:
        code = str(raw.get("section") or "")
        if not code or raw.get("check"):
            return None
        done, entry = cons.route(chunk, facts, sections, allowed, [fact.id], raw, code, str(raw.get("whose") or ""))
        if done or entry is None:
            return None
        entry.text, entry.how = str(raw["text"]).strip(), "one"
        parts.append(entry)
    return cons.Item("\n".join(p.text for p in parts), "", [fact.id], action="split", parts=parts)


def _pack(blocks: Sequence[Block], size: int, least: int, answered: set) -> List[List[Block]]:
    out: List[List[Block]] = []
    current, count = [], 0
    for block in blocks:
        if len(block.entries) < least or block.key in answered:
            continue
        parts = [Block(block.key, block.entries[i:i + size], block.single) for i in range(0, len(block.entries), size)]
        for part in parts:
            if count + len(part.entries) > size:
                out.append(current)
                current, count = [], 0
            current.append(part)
            count += len(part.entries)
    return out + ([current] if current else [])


def packs(blocks: Sequence[Block], size: int = BATCH, answered: frozenset = frozenset()) -> List[List[Block]]:
    """The calls: blocks of at least two facts (repeats) and, apart, every block of a section with one current value (its facts
    are sorted, even a lone one), packed into calls of at most `size` facts; a bigger block is cut in the order of its facts.
    `answered` — block keys that already have an answer of the right kind: they are not asked again."""
    return (_pack([b for b in blocks if not b.single], size, 2, set(answered))
            + _pack([b for b in blocks if b.single], size, 1, set(answered)))


def mode_of(call: Sequence[Block]) -> str:
    return "status" if call and call[0].single else "groups"


def answered(blocks: Sequence[Block], calls: Sequence[dict], redo_single: bool = False) -> frozenset:
    """Keys of the blocks a saved call has already answered: a single-value section only by a call that sorted its facts.
    `redo_single`: the sorting is asked again (the rules changed), whatever was saved."""
    done = {tuple(k) for c in calls if not c.get("truncated") and c.get("answer") and c.get("mode", "groups") == "groups"
            for k in c["blocks"]}
    sorted_ = {tuple(k) for c in calls if not c.get("truncated") and c.get("answer") and c.get("mode") == "status"
               for k in c["blocks"]}
    return frozenset(b.key for b in blocks
                     if ((b.key in sorted_ and not redo_single) if b.single else b.key in (done | sorted_)))


def call_blocks(blocks: Sequence[Block], saved: dict) -> List[Block]:
    """The blocks a saved call was about, as they were asked (`ids` of the call, or the whole block for an old answer)."""
    ids = set(saved.get("ids") or [])
    out = []
    for key in saved["blocks"]:
        key = tuple(key)
        for block in blocks:
            if block.key == key:
                entries = [e for e in block.entries if not ids or e.ids[0] in ids]
                if entries:
                    out.append(Block(key, entries, block.single))
                    break
    return out


# ── the model ────────────────────────────────────────────────────────────────

def prompt(chunk: cons.Chunk, call: Sequence[Block], sections: Dict[str, Any], today: date) -> Tuple[str, str]:
    subject = {cons.SELF: "сама Кай, владелица памяти", cons.PERSON: f"человек «{chunk.name}»",
               cons.CAT: f"кот «{chunk.name}»"}[chunk.kind]
    facts = {f.id: f for f in chunk.facts}
    single = mode_of(call) == "status"
    lines = [f"Субъект: {subject}. Сегодня {today.isoformat()}."]
    for n, block in enumerate(call, 1):
        section = sections[block.key[0]]
        about = f" (о ком: {block.key[1]})" if block.key[1] else ""
        lines += ["", f"Блок {n}: {section.topic_name} → {section.name}{about}"]
        if single:
            lines.append(guide.line(block.key[0], "", "").strip())            # what this section holds, and what it does not
        if single:
            lines += [f"{e.ids[0]} | {facts[e.ids[0]].day.isoformat() if facts[e.ids[0]].day else 'без даты'} | {e.text}"
                      for e in block.entries]
        else:
            lines += [f"{e.ids[0]} | {e.text}" for e in block.entries]
    if single:
        here = {b.key[0] for b in call}
        lines += ["", "Разделы для kind=other (код — где лежит, пример):"]
        lines += [guide.line(code, sections[code].topic_name, sections[code].name) for code in cons.open_codes(sections, chunk.kind)
                  if code not in here and code not in PSEUDO_CODES and not sections[code].single_current]
        return STATUS_SYSTEM, "\n".join(lines)
    return SYSTEM, "\n".join(lines)


def _json(answer: str):
    try:
        return json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
    except (ValueError, TypeError):
        return None


def parse_groups(answer: str, call: Sequence[Block]) -> Optional[List[Tuple[int, List[int], str]]]:
    """None — not an answer. → [(block, ids, the model's wording)]: a fact once, a group inside one block, two facts or more."""
    data = _json(answer)
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return None
    where = {e.ids[0]: n for n, b in enumerate(call) for e in b.entries}
    used: set = set()
    out = []
    for raw in groups:
        if not isinstance(raw, dict):
            continue
        ids = []
        for i in raw.get("ids") or []:
            if isinstance(i, int) and i in where and i not in used and i not in ids:
                ids.append(i)
        if len(ids) < 2 or len({where[i] for i in ids}) != 1:      # a group of one, or across blocks: not a group
            continue
        used.update(ids)
        out.append((where[ids[0]], ids, str(raw.get("text") or "").strip()))
    return out


def parse_kinds(answer: str, call: Sequence[Block], allowed: set) -> Optional[Dict[int, Tuple[str, str, int]]]:
    """None — not an answer. → {fact id: (kind, section for «other», the status a correction is about)}. A fact the model did
    not sort, or sorted twice, is left out (it stays as it is); a section that is not in the reference is no section."""
    data = _json(answer)
    facts = data.get("facts") if isinstance(data, dict) else None
    if not isinstance(facts, list):
        return None
    here = {e.ids[0]: b.key[0] for b in call for e in b.entries}
    out: Dict[int, Tuple[str, str, int]] = {}
    seen: set = set()
    for raw in facts:
        i = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(i, int) or i not in here or i in seen:
            continue
        seen.add(i)
        kind = str(raw.get("kind") or "")
        if kind not in KINDS:
            continue
        code = str(raw.get("section") or "") if kind == "other" else ""
        code = code if code in allowed and code != here[i] and code not in PSEUDO_CODES else ""
        of = raw.get("of") if isinstance(raw.get("of"), int) else 0
        out[i] = (kind, code, of)
    return out


# ── the cards: texts by code, history by date ────────────────────────────────

def build(chunk: cons.Chunk, done: Sequence[cons.Item], blocks: Sequence[Block], found: Dict[Tuple[str, str], list],
          sections: Dict[str, Any], kinds: Optional[Dict[int, Tuple[str, str, int]]] = None) -> List[cons.Item]:
    """`found[block key]` — [(ids, wording)] from the model; `kinds` — how it sorted the facts of the single-value sections.
    The history is built from the statuses only; a fact the model did not sort is never put into a history."""
    facts = {f.id: f for f in chunk.facts}
    kinds = kinds or {}
    items = list(done)
    for block in blocks:
        by_id = {e.ids[0]: e for e in block.entries}
        taken: set = set()
        made: List[cons.Item] = []
        for ids, wording in found.get(block.key, []):
            if block.single and any(kinds.get(i, ("",))[0] != "status" for i in ids):
                continue                                 # only statuses repeat each other
            if taken & set(ids):
                continue                                 # a fact is in one group only, whatever calls the groups came from
            first = by_id[ids[0]]
            item = cons.Item("", first.section, list(ids), about=first.about, whose=first.whose,
                             new_section=next((by_id[i].new_section for i in ids if by_id[i].new_section), ""))
            names = (chunk.name, item.whose, *cons.OWNER_NAMES)
            item.text, item.how, item.why = cons.compose([facts[i] for i in ids], wording, names)
            made.append(item)
            taken.update(ids)
        rest = [e for e in block.entries if e.ids[0] not in taken]
        if not block.single:
            items += history(made + rest, facts, sections)
            continue
        items += _single(chunk, block, made, rest, facts, kinds, sections)
    return items


def _is_correction(fact: cons.Fact, kind: str) -> bool:
    """A correction is what the model calls so, or a record that is only a denial: the negation stands right after the subject
    («Марк не был родственником»). A record that states a status and denies something later in the sentence is a status."""
    if kind == "correction":
        return True
    hit = _NEGATION.search(fact.text) if kind == "status" else None
    return bool(hit) and len(fact.text[:hit.start()].split()) <= 3


def _general(section_code: str, sections: Dict[str, Any], allowed: set) -> str:
    """«общее» of the topic of a section: where a fact goes that is not the value of a single-value section."""
    code = section_code.split(".", 1)[0] + ".general"
    return code if code in sections and code in allowed and code != section_code else ""


def _single(chunk: cons.Chunk, block: Block, grouped: List[cons.Item], rest: List[cons.Item], facts: Dict[int, cons.Fact],
            kinds: Dict[int, Tuple[str, str, int]], sections: Dict[str, Any]) -> List[cons.Item]:
    """One section with one current value. Events and other facts leave it (to «наша история», the section the model names,
    else «общее» of the topic); a correction joins its status; the statuses make the history and exactly one of them is
    current — or, when the dates cannot tell, a question for the owner. A fact the model did not sort, or one with nowhere to
    go, is a check card of its own: it never stands in the section as a second «now»."""
    section_code = block.key[0]
    out: List[cons.Item] = []
    statuses = list(grouped)
    corrections: List[cons.Item] = []
    allowed = set(cons.open_codes(sections, chunk.kind))
    for e in rest:
        kind, code, _ = kinds.get(e.ids[0], ("", "", 0))
        fact = facts[e.ids[0]]
        if kind in ("event", "other"):
            code = (HISTORY if kind == "event" and chunk.kind == cons.PERSON and HISTORY in sections else code) \
                or _general(section_code, sections, allowed)
            moved = _moved(chunk, e, code, facts, sections, allowed)
            if moved is None:
                e.check = "не значение раздела, а куда его убрать — не нашла"
                moved = e
            out.append(moved)
        elif kind in ("status", "correction"):
            (corrections if _is_correction(fact, kind) else statuses).append(e)
        else:
            e.check = "модель не разобрала, значение это раздела или нет"
            out.append(e)
    for e in corrections:
        if not statuses:                                  # a correction with nothing to correct is a fact like any other
            e.check = "поправка без статуса, к которому её дописать"
            out.append(e)
            continue
        wanted = kinds.get(e.ids[0], ("", "", 0))[2]
        target = next((s for s in statuses if wanted in s.ids), None) or _nearest(statuses, e, facts)
        # the correction is written after the status; never `compose`: a record that covers the other would replace it
        target.ids = target.ids + e.ids
        target.text = f"{target.text.rstrip('.; ')}; {e.text.strip().rstrip('.; ')}"
        target.how = "joined"
    return out + history(statuses, facts, sections)


def _nearest(statuses: List[cons.Item], correction: cons.Item, facts: Dict[int, cons.Fact]) -> cons.Item:
    """The status a correction is about when the model did not say: the latest one dated not after it, else the latest."""
    day = facts[correction.ids[0]].day
    ordered = sorted(statuses, key=lambda s: _when(s, facts))
    before = [s for s in ordered if day and _when(s, facts)[0][0] <= day]
    return (before or ordered)[-1]


def _moved(chunk: cons.Chunk, entry: cons.Item, code: str, facts: Dict[int, cons.Fact], sections: Dict[str, Any],
           allowed: set) -> Optional[cons.Item]:
    """The fact goes to another section of the same subject, alone and with its own text. None: there is no usable section."""
    if not code or code not in allowed or code == entry.section:
        return None
    done, moved = cons.route(chunk, facts, sections, allowed, entry.ids, {}, code, entry.whose)
    if moved is None:                               # a section of a domain with its own app is filed as it is, never merged
        return done[0] if len(done) == 1 and done[0].action == "keep" and done[0].section else None
    moved.text, moved.how = entry.text, "one"
    return moved


def _rank(item: cons.Item, facts: Dict[int, cons.Fact]) -> Tuple[date, bool]:
    """How recent a value is: its date (written in the text, else of the source message; none → the oldest), and at the same
    date the owner's own words beat an import."""
    days = [facts[i].day for i in item.ids if facts[i].day]
    return (max(days) if days else date.min, any(facts[i].direct for i in item.ids))


def _when(item: cons.Item, facts: Dict[int, cons.Fact]):
    return _rank(item, facts), max(item.ids)


def history(items: List[cons.Item], facts: Dict[int, cons.Fact], sections: Dict[str, Any]) -> List[cons.Item]:
    """Step 3. Exactly one current value per section: the latest by date, the older values go to its history, oldest first.
    The owner's own words (dated by the day she said them) win at the same date. Nothing is guessed: when the latest cannot be
    told from another candidate — a value with no date (only an import has none) or a second one of the same date and the
    same kind of source — the card is a question «что сейчас?» with those candidates as options."""
    section = sections.get(items[0].section) if items else None
    if section is None or not section.single_current or len(items) < 2:
        return items
    dated_ = sorted((i for i in items if any(facts[n].day for n in i.ids)), key=lambda item: _when(item, facts))
    undated = [i for i in items if i not in dated_]
    top = [i for i in dated_ if _rank(i, facts) == _rank(dated_[-1], facts)] if dated_ else []
    older = [i for i in dated_ if i not in top]
    candidates = undated + top
    current = candidates[-1]
    current.was = [(old.text, list(old.ids)) for old in older]
    if len(candidates) == 1:
        current.how = "history"
        return [current]
    current.choices = [(c.text, list(c.ids)) for c in candidates[:-1]]
    current.action, current.how = "choose", "choose"
    current.why = ("у значения нет даты (импорт) или дата та же" if undated else "дата та же, источник тот же") + ": что сейчас, решаешь ты"
    return [current]
