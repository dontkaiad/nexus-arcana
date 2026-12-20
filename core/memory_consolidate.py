"""core/memory_consolidate.py — gather the facts of one subject and file them in one pass (#424, ADR-0058 §12).

A chunk is one card of a person or a cat, or a topic of the owner. The model returns result facts with their section and
the older values of what changed; code checks that nothing is lost or invented and drops what fails. Facts of a domain
that has its own app (ADR-0059) are never merged here: they are only filed, or proposed to the Atelier. Nothing is written."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core import memory_taxonomy as taxonomy
from core.db import get_engine
from core.memory_cleanup import MARK_SQL
from core.memory_repeats import numbers, stems
from core.memory_subjects import is_system
from core.name_mentions import first_names, words
from core.self_dedup import polarity

SELF, PERSON, CAT = "self", "person", "cat"
MAX_SELF = 60                                 # facts in one chunk of the owner
MAX_CARD = 300                                # a card of a person or a cat goes whole: history needs all of it
DROP_APP, CARE_ITEM, CARE_ROUTINE = "drop.app", "atelier.care_item", "atelier.care_routine"
FEELINGS = "relationships.feelings"
# nothing of these may be dropped by paraphrase: every word of the source stays
_STRICT = {"food.allergies", "health.allergies", "person.food", "cat_health.allergies", "cat_care.forbidden",
           "communication.never"}
_KEPT = 0.5                                   # share of a source's words that must survive elsewhere
_INVENTED = 0.3                               # share of a result's words that may be new (and never more than two free)
_PARTNER = re.compile(r"типаж|партн[её]р|отношени|свидани|влюбл|флирт", re.I)
_EATING = re.compile(r"аллерг|непереносим|\bед[аыуе]\b|\bне\s+(?:ем|ест|пью|пь[её]т)\b", re.I)


@dataclass
class Fact:
    id: int
    text: str
    quote: str
    category: str
    day: Optional[date]
    person_id: Optional[int]
    cat_id: Optional[int]
    mark: str


@dataclass
class Chunk:
    key: str                                  # «person:12», «cat:3», «self:food:1»
    kind: str
    name: str                                 # whose card; «Кай» for the owner
    facts: List[Fact]
    person_id: Optional[int] = None


@dataclass
class Item:
    """One card of the review screen."""
    text: str
    section: str                              # «тема.раздел» or a pseudo code (drop.app, atelier.care_*)
    ids: List[int]
    was: List[Tuple[str, List[int]]] = field(default_factory=list)     # older values, oldest first
    action: str = "keep"                      # keep | drop | appearance | item | routine
    about: str = ""                           # who else it is about (a name)
    new_section: str = ""
    name: str = ""                            # of a thing or a routine of the Atelier
    steps: List[str] = field(default_factory=list)

    @property
    def all_ids(self) -> List[int]:
        return [i for _, ids in self.was for i in ids] + self.ids


def load_facts(user_id: str, *, skip_ids: Sequence[int] = (), ids: Optional[Sequence[int]] = None) -> List[Any]:
    """Current facts (confirmed and pending): no settings or budget rows, no rejected people, nothing already on a card
    (`skip_ids`), no general facts about cats (they are filed)."""
    only = "AND m.id = ANY(CAST(:ids AS bigint[])) " if ids is not None else ""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.key_name, m.person_id, m.cat_id, m.section_id, "
            "m.review_status, "
            "COALESCE(m.source_message_date, m.created_at::date) AS day, p.name AS person, ct.name AS cat, "
            f"COALESCE(p.is_self, false) AS is_self, {MARK_SQL} AS mark FROM memories m "
            "LEFT JOIN people p ON p.id = m.person_id LEFT JOIN cats ct ON ct.id = m.cat_id "
            "LEFT JOIN memory_sections s ON s.id = m.section_id LEFT JOIN memory_topics t ON t.id = s.topic_id "
            "WHERE m.user_id = :u AND NOT m.is_archived AND m.fact_text <> '' AND m.is_current IS NOT FALSE "
            "AND m.review_status IN ('confirmed', 'pending') AND COALESCE(p.status, '') <> 'rejected' "
            "AND COALESCE(t.code, '') <> 'cats_general' AND NOT (m.id = ANY(CAST(:skip AS bigint[]))) "
            f"{only}ORDER BY day NULLS FIRST, m.id"),
            {"u": user_id, "skip": list(skip_ids), **({"ids": list(ids)} if ids is not None else {})}).all()
    return [r for r in rows if not is_system(r.category, r.key_name)]


def _fact(r) -> Fact:
    return Fact(r.id, r.fact_text, r.source_quote or "", r.category, r.day, r.person_id, r.cat_id, r.mark)


def topic_of(value: str, category: str) -> str:
    """Which chunk of the owner a fact goes to: what she eats and her partners are gathered from any old category."""
    if _PARTNER.search(value):
        return "relationships"
    if _EATING.search(value):
        return "food"
    return taxonomy.self_topic(value, category)


def chunks(rows: Sequence[Any]) -> List[Chunk]:
    cards: Dict[Tuple[str, int], Chunk] = {}
    topics: Dict[str, List[Fact]] = {}
    for r in rows:
        if r.cat_id:
            cards.setdefault((CAT, r.cat_id), Chunk(f"cat:{r.cat_id}", CAT, r.cat or "", [])).facts.append(_fact(r))
        elif r.person_id and not r.is_self:
            cards.setdefault((PERSON, r.person_id), Chunk(f"person:{r.person_id}", PERSON, r.person or "", [],
                                                          r.person_id)).facts.append(_fact(r))
        else:
            topics.setdefault(topic_of(r.fact_text, r.category), []).append(_fact(r))
    out = []
    for topic, facts in sorted(topics.items()):
        for n, start in enumerate(range(0, len(facts), MAX_SELF), 1):
            out.append(Chunk(f"self:{topic}:{n}", SELF, "Кай", facts[start:start + MAX_SELF]))
    for card in (cards[k] for k in sorted(cards)):
        parts = [card.facts[i:i + MAX_CARD] for i in range(0, len(card.facts), MAX_CARD)]
        for n, facts in enumerate(parts, 1):
            key = card.key if len(parts) == 1 else f"{card.key}:{n}"
            out.append(Chunk(key, card.kind, card.name, facts, card.person_id))
    return out


def pilot(all_chunks: Sequence[Chunk], person_id: int) -> List[Chunk]:
    """The three chunks of the trial: one person's card, the owner's partners, her food and allergies."""
    def best(topic: str, pattern: re.Pattern) -> List[Chunk]:
        found = [c for c in all_chunks if c.key.startswith(f"self:{topic}:")]
        return [max(found, key=lambda c: sum(bool(pattern.search(f.text)) for f in c.facts))] if found else []

    card = [c for c in all_chunks if c.person_id == person_id]
    return card + best("relationships", _PARTNER) + best("food", _EATING)


# ── the prompt ───────────────────────────────────────────────────────────────

def open_codes(sections: Dict[str, Any], kind: str) -> List[str]:
    out = [code for code, s in sections.items() if s.subject == kind]
    if kind == PERSON and FEELINGS in sections:
        out.append(FEELINGS)
    return out


SYSTEM = """Ты сводишь и раскладываешь по разделам записи памяти Кай. Все записи — об одном субъекте, он назван в начале.

Сведение:
- одна мысль разными словами → один факт; подробности того же самого дописаны в него;
- разные события, разные люди, разные предметы НЕ склеивай: лучше два факта, чем один с потерей;
- значение менялось со временем (статус отношений, возраст, работа, где и с кем живёт) → в fact текущее (по датам), прежние значения — в was по порядку от старого, каждое со своими ids;
- список одного рода («не ест: …») — один факт, все пункты на месте;
- числа, даты, имена и названия из записей сохраняй все; ничего не добавляй и не обобщай;
- каждый номер записи — ровно в одном месте: в ids или в was.

Раздел (section) — один код из списка:
{sections}
- аллергия на еду → food.allergies, аллергия не на еду → health.allergies;
- чувства Кай к человеку (нравится, скучает, злится) → relationships.feelings, назови человека в тексте и в about;
- подходящего раздела нет → «<тема>.general», а в new_section предложи название раздела;
- описание приложения или проекта Кай как документация («X — это CRM…») → drop.app;
- средство для ухода за телом, лицом, волосами → atelier.care_item, в name короткое название средства;
- рутина ухода → atelier.care_routine, в name название рутины, в steps шаги.

Ответ — только JSON без пояснений и markdown:
{{"facts": [{{"fact": "...", "section": "...", "ids": [1], "was": [{{"fact": "...", "ids": [2]}}], "about": "", "new_section": "", "name": "", "steps": []}}]}}"""


def prompt(chunk: Chunk, sections: Dict[str, Any], today: date) -> Tuple[str, str]:
    lines = []
    for code in open_codes(sections, chunk.kind):
        s = sections[code]
        lines.append(f"  {code} — {s.topic_name} → {s.name}")
    subject = {SELF: "сама Кай, владелица памяти", PERSON: f"человек «{chunk.name}»", CAT: f"кот «{chunk.name}»"}[chunk.kind]
    user = [f"Субъект: {subject}. Сегодня {today.isoformat()}.", ""]
    for f in chunk.facts:
        quote = f" | цитата: «{f.quote}»" if f.quote and f.quote != f.text else ""
        user.append(f"{f.id} | {f.day.isoformat() if f.day else 'без даты'} | {f.text}{quote}")
    return SYSTEM.format(sections="\n".join(lines)), "\n".join(user)


# ── the answer and its check ─────────────────────────────────────────────────

def _list(value) -> list:
    return value if isinstance(value, list) else []


def _ids(value, free: set) -> List[int]:
    out = []
    for i in _list(value):
        if isinstance(i, int) and i in free:
            free.discard(i)
            out.append(i)
    return out


def _per_source(entry: Item, facts: Dict[int, Fact], action: str) -> List[Item]:
    return [Item(facts[i].text, entry.section, [i], action=action, new_section=entry.new_section) for i in entry.all_ids]


def parse_answer(answer: str, chunk: Chunk, sections: Dict[str, Any]) -> Optional[List[Item]]:
    """None — not an answer at all. A record is used once; a section that is not open becomes «общее» of its topic."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
        entries = data["facts"]
        assert isinstance(entries, list)
    except (ValueError, TypeError, KeyError, AssertionError):
        return None
    facts = {f.id: f for f in chunk.facts}
    free, allowed = set(facts), set(open_codes(sections, chunk.kind))
    out: List[Item] = []
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        was = [(str(w.get("fact") or "").strip(), _ids(w.get("ids"), free)) for w in _list(raw.get("was"))
               if isinstance(w, dict)]
        entry = Item(str(raw.get("fact") or "").strip(), str(raw.get("section") or "").strip().lower(),
                     _ids(raw.get("ids"), free), [(t, i) for t, i in was if t and i],
                     about=str(raw.get("about") or "").strip(), new_section=str(raw.get("new_section") or "").strip(),
                     name=str(raw.get("name") or "").strip(), steps=[str(s).strip() for s in _list(raw.get("steps")) if s])
        if not entry.ids or not entry.text:
            continue
        if chunk.kind == SELF and entry.section == DROP_APP:
            out += _per_source(entry, facts, "drop")
            continue
        if chunk.kind == SELF and entry.section in (CARE_ITEM, CARE_ROUTINE):
            entry.action = "item" if entry.section == CARE_ITEM else "routine"
            entry.ids, entry.was = entry.all_ids, []
            entry.text = "\n".join(facts[i].text for i in entry.ids)        # the whole text goes along
            entry.name = entry.name or facts[entry.ids[0]].text[:80]
            out.append(entry)
            continue
        if entry.section not in allowed:
            general = f"{entry.section.split('.', 1)[0]}.general"
            entry.section = general if general in allowed else ""
        section = sections.get(entry.section)
        if section is None:
            continue                                       # no section it could go to: the facts stay as they are
        if section.domain == "atelier":
            out += _per_source(entry, facts, "appearance")
        elif section.domain != "core":
            out += _per_source(entry, facts, "keep")       # a domain with its own app: filed, never merged
        else:
            out.append(entry)
    return out


def _names(value: str, ignore: set) -> set:
    """First names, latin words and capitalised words inside a sentence, cut like stems."""
    found = set()
    for sentence in re.split(r"[.!?\n]+", value or ""):
        for n, word in enumerate(re.findall(r"\w+", sentence)):       # case kept: a capital may mean a name
            known = first_names(word)
            if known:
                found.add("~" + sorted(known)[0])
            elif re.search(r"[A-Za-z]", word) or (n and word[:1].isupper()):
                found.add(word.lower().replace("ё", "е")[:4])
    return found - ignore


def _fault(value: str, section: str, sources: Sequence[Fact], ignore: set) -> str:
    """Why one result text cannot stand for its sources; empty — it can."""
    said = " ".join(f"{f.text} {f.quote} {f.day.isoformat() if f.day else ''}" for f in sources)
    if not numbers(value) <= numbers(said):
        return "число, которого нет в записях"
    if not _names(value, ignore) <= _names(said, ignore) | {w for w in stems(said)}:
        return "имя, которого нет в записях"
    new = stems(value) - stems(said) - {w[:4] for w in ignore}
    if len(new) > max(2, int(_INVENTED * len(stems(value)))):
        return "слишком много нового"
    negated = [polarity(f.text) == "neg" for f in sources]
    if (polarity(value) == "neg" and not any(negated)) or (polarity(value) != "neg" and all(negated)):
        return "пропало или появилось отрицание"
    return ""


def _lost(fact: Fact, kept: str, strict: bool, ignore: set) -> str:
    if not numbers(fact.text) <= numbers(kept):
        return "потеряно число или дата"
    if not _names(fact.text, ignore) <= _names(kept, ignore) | stems(kept):
        return "потеряно имя"
    words_ = stems(fact.text) - {w[:4] for w in ignore}
    missing = words_ - stems(kept)
    if missing and (strict or len(missing) > (1 - _KEPT) * len(words_)):
        return "потеряны слова"
    return ""


def check(items: Sequence[Item], chunk: Chunk) -> Tuple[List[Item], List[Tuple[Item, str]]]:
    """→ (usable, [(rejected, why)]). The facts of a rejected item stay as they are."""
    facts = {f.id: f for f in chunk.facts}
    ignore = set()                                 # the subject's own name may come and go: a card's facts often omit it
    for word in words(chunk.name):
        known = first_names(word)
        ignore |= {word.lower().replace("ё", "е")[:4]} | ({"~" + sorted(known)[0]} if known else set())
    good, bad = [], []
    for item in items:
        if item.action != "keep":
            good.append(item)                      # the text is the source text
            continue
        why = ""
        for value, ids in [*item.was, (item.text, item.ids)]:
            sources = [facts[i] for i in ids]
            why = why or _fault(value, item.section, sources, ignore)
            for f in sources:
                why = why or _lost(f, value, item.section in _STRICT, ignore)
        if why:
            bad.append((item, why))
        else:
            good.append(item)
    return good, bad


# ── the report for the owner (private: facts and names) ─────────────────────

def report(results: Sequence[Tuple[Chunk, List[Item], List[Tuple[Item, str]]]], sections: Dict[str, Any],
           failed: Optional[Dict[str, str]] = None) -> str:
    """`failed`: chunks with no usable answer (cut off, not parsed) and why; nothing of them is proposed."""
    failed = failed or {}
    out = ["# Было → стало", "", f"Кусков: {len(results)}, провалено: {len(failed)}"]
    for chunk, good, bad in results:
        if chunk.key in failed:
            out += ["", f"## {chunk.key} — {chunk.name}: ПРОВАЛЕН ({failed[chunk.key]}), {len(chunk.facts)} фактов "
                        "остаются как есть"]
            continue
        facts = {f.id: f for f in chunk.facts}
        covered = {i for item in [*good, *(b for b, _ in bad)] for i in item.all_ids}
        out += ["", f"## {chunk.key} — {chunk.name}: {len(chunk.facts)} фактов → {len(good)} карточек"]
        for item in sorted(good, key=lambda i: i.section):
            s = sections.get(item.section)
            title = f"{s.topic_name} → {s.name}" if s else {
                DROP_APP: "отклонить: описание приложения", CARE_ITEM: "Ателье: вещь ухода",
                CARE_ROUTINE: "Ателье: рутина"}.get(item.section, item.section)
            if item.action == "appearance":
                title += " · в профиль стиля"
            head = item.name if item.action in ("item", "routine") else item.text
            out += ["", f"**{title}**", f"стало: {head}"]
            out += [f"раньше: {value}" for value, _ in item.was]
            if item.new_section:
                out.append(f"предлагает новый раздел: {item.new_section}")
            out += [f"  - было #{i} ({facts[i].day}): {facts[i].text}" for i in item.all_ids]
        if bad:
            out += ["", f"### Не прошли проверку кодом: {len(bad)} (факты останутся как есть)"]
            for item, why in bad:
                out += ["", f"{why}: {item.text}"] + [f"  - было #{i}: {facts[i].text}" for i in item.all_ids]
        left = [f for f in chunk.facts if f.id not in covered]
        if left:
            out += ["", f"### Модель не упомянула: {len(left)}"] + [f"  - #{f.id}: {f.text}" for f in left]
    return "\n".join(out) + "\n"
