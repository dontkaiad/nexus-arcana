"""core/memory_consolidate.py — gather the facts of one subject and file them in one pass (#424, ADR-0058 §12).

A chunk is one card of a person or a cat (a big one is split by theme), or a topic of the owner. The model only groups
record numbers, names the section and says whether a value changed. Code builds every text from the sources: history by
date, the covering record, a list, the model's wording if it passes the word check, else the records joined by «;». The
period of a feeling or a status is written by code. Facts of a domain that has its own app (ADR-0059) are never merged
here: they are only filed, or proposed to the Atelier. Nothing is written."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core import memory_taxonomy as taxonomy
from core import memory_words, obraz_memory
from core.db import get_engine
from core.memory_cleanup import MARK_SQL
from core.memory_dates import text_date
from core.memory_subjects import is_system

SELF, PERSON, CAT = "self", "person", "cat"
MAX_CHUNK = 60                                # facts in one chunk: bigger ones lose facts and merge too much
DROP_APP, CARE_ITEM, CARE_ROUTINE = "drop.app", "atelier.care_item", "atelier.care_routine"
FEELINGS = "relationships.feelings"
DIRECT_SOURCES = ("auto", "manual", "mcp")          # the owner's own words; the rest is an import or a cleanup result
CATS, OWNER_NAMES = "cats_general.general", ("Кай",)
_MONTHS = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
# what cats eat and use is about the cats, whatever chunk it came in
_CAT_FOOD = re.compile(r"\bкорм(а|у|ом|е|ы|ов)?\b|кошач|\bлоток\b|\bлотк|наполнител", re.I)
_VENUE = re.compile(r"\bкафе\b|ресторан|кофейн|\bбар(е|ы|ов)?\b|пицц|суши|доставк|магазин|маркетплейс|бренд", re.I)
# a fact of the owner that is about a relative: it belongs on the relative's card
_HIMSELF = (
    re.compile(r"^\s*(?:мо(?:его|ю|ей)\s+)?(?:отца|папу|маму|мать)\s+зовут\s+([А-ЯЁ][а-яё]+)", re.I),
    re.compile(r"^\s*(?:мо(?:й|я)\s+)?(отец|папа|мама|мать)\s*[—–-]\s", re.I),
)
# «не ест лук»: records of one group with one predicate are a list
_PREDICATE = re.compile(
    r"^((?:не\s+)?(?:очень\s+)?(?:ест|пьет|пьёт|любит|обожает|переносит|носит|смотрит|слушает|читает|играет\s+в)|"
    r"(?:не\s+)?нравится|аллергия\s+на|непереносимость)\s*:?\s+(.+?)[.;\s]*$", re.I)
# themes of a big card, so that the values of one thing meet in one chunk
_THEMES = (
    ("отношения", re.compile(r"отношен|встреч|расст|верну|вместе|\bмуж|\bжен[аыу]|бывш|партн|свидан|чувств|"
                             r"скуча|любл|люблю|хочет|хочу", re.I)),
    ("работа", re.compile(r"работ|уч[её]б|учит|професс|компани|проект|деньг|зарплат|начальник", re.I)),
    ("еда", re.compile(r"аллерг|\bед[аыуе]\b|\bест\b|\bпь[её]т|кофе|алкогол|вкус|готовит", re.I)),
    ("здоровье", re.compile(r"здоров|боли|болеет|врач|диагноз|\bсон\b|\bспит", re.I)),
    ("интересы", re.compile(r"любит|нравит|игра|слушает|смотрит|увлека|чита", re.I)),
)
_WHOLE = {"отношения"}                        # themes never cut: a change of status must be seen in one piece
_PARTNER = re.compile(r"типаж|партн[её]р|отношени|свидани|влюбл|флирт", re.I)
_EATING = re.compile(r"аллерг|непереносим|\bед[аыуе]\b|\bне\s+(?:ем|ест|пью|пь[её]т)\b", re.I)


@dataclass
class Fact:
    id: int
    text: str
    category: str
    day: Optional[date]                        # None — nobody knows when it was said
    person_id: Optional[int]
    cat_id: Optional[int]
    mark: str
    direct: bool = False                       # the owner's own words (the bot, her «запомни», typed), not an import


@dataclass
class Chunk:
    key: str                                  # «person:12:1», «cat:3», «self:food:1»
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
    action: str = "keep"                      # keep | drop | appearance | item | routine | split | arcana | choose
    about: str = ""                           # who else it is about (a name)
    whose: str = ""                           # a fact of the owner's chunk that belongs on this person's card
    how: str = "one"                          # one | cover | list | model | joined | history
    why: str = ""                             # why the model's wording was not taken
    new_section: str = ""
    name: str = ""                            # of a thing or a routine of the Atelier
    steps: List[str] = field(default_factory=list)
    check: str = ""                           # why the owner must look at it (a held placement); the card says so
    parts: List["Item"] = field(default_factory=list)      # action «split»: the new facts a compound fact is cut into
    # action «choose»: the owner says which is current. `choices` are the other candidates, this item is the last one, `was`
    # holds the values that are certainly older
    choices: List[Tuple[str, List[int]]] = field(default_factory=list)

    @property
    def all_ids(self) -> List[int]:
        return [i for _, ids in self.was for i in ids] + [i for _, ids in self.choices for i in ids] + self.ids


def load_facts(user_id: str, *, skip_ids: Sequence[int] = (), ids: Optional[Sequence[int]] = None) -> List[Any]:
    """Current facts (confirmed and pending): no settings or budget rows, no rejected people, nothing already on a card
    (`skip_ids`), no general facts about cats (they are filed)."""
    only = "AND m.id = ANY(CAST(:ids AS bigint[])) " if ids is not None else ""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.category, m.key_name, m.person_id, m.cat_id, m.section_id, m.review_status, "
            # the date of the message it came from; the date the row was written is never a date of the fact
            # the owner's own words are dated by the day she said them; an import by its own date only, never by the import day
            "CASE WHEN m.source IN ('auto', 'manual', 'mcp') THEN COALESCE(m.source_message_date, m.created_at::date) "
            "ELSE m.source_message_date END AS day, m.source, p.name AS person, ct.name AS cat, "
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
    """`day`: the date written in the text, else the date of the source message, else none."""
    return Fact(r.id, r.fact_text, r.category, text_date(r.fact_text) or r.day, r.person_id, r.cat_id, r.mark,
                getattr(r, "source", "") in DIRECT_SOURCES)


def topic_of(value: str, category: str) -> str:
    """Which chunk of the owner a fact goes to: what she eats and her partners are gathered from any old category."""
    if _CAT_FOOD.search(value):
        return "cats"
    if _PARTNER.search(value):
        return "relationships"
    if _EATING.search(value):
        return "food"
    return taxonomy.self_topic(value, category)


def _theme(value: str) -> str:
    return next((name for name, pattern in _THEMES if pattern.search(value)), "прочее")


def split_card(facts: Sequence[Fact]) -> List[List[Fact]]:
    """A card in parts of up to MAX_CHUNK: whole themes are packed together, a bigger theme is cut by date — except the
    ones in `_WHOLE`, which make a bigger part of their own."""
    if len(facts) <= MAX_CHUNK:
        return [list(facts)]
    themes: Dict[str, List[Fact]] = {}
    for f in facts:
        themes.setdefault(_theme(f.text), []).append(f)
    parts: List[List[Fact]] = [[]]
    for name in [n for n, _ in _THEMES] + ["прочее"]:
        group = themes.get(name, [])
        if parts[-1] and len(parts[-1]) + len(group) > MAX_CHUNK:
            parts.append([])
        step = max(len(group), 1) if name in _WHOLE else MAX_CHUNK
        for start in range(0, len(group), step):
            if start:
                parts.append([])
            parts[-1] += group[start:start + step]
    return [p for p in parts if p]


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
        for n, start in enumerate(range(0, len(facts), MAX_CHUNK), 1):
            out.append(Chunk(f"self:{topic}:{n}", SELF, "Кай", facts[start:start + MAX_CHUNK]))
    for card in (cards[k] for k in sorted(cards)):
        parts = split_card(card.facts)
        for n, facts in enumerate(parts, 1):
            key = card.key if len(parts) == 1 else f"{card.key}:{n}"
            out.append(Chunk(key, card.kind, card.name, facts, card.person_id))
    return out


def pilot(all_chunks: Sequence[Chunk], person_id: int) -> List[Chunk]:
    """The trial: one person's card, the owner's partners, her food and allergies."""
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
    if kind == SELF:                               # a fact in the owner's chunk may be about a person himself
        out += [code for code, s in sections.items() if s.subject == PERSON]
    return out


SYSTEM = """Ты группируешь записи памяти Кай и называешь раздел каждой группы. Все записи — об одном субъекте, он назван в начале.
Тексты записей ты НЕ переписываешь: итог собирает программа из самих записей.

Группы:
- одна группа = одна и та же мысль разными словами или однородные пункты одного раздела («не ест», «любит», «аллергия на»);
- changed: true — это одно и то же, но значение менялось со временем (статус и отношение к человеку, чувства, работа, где и
  с кем живёт). Клади в такую группу и старые, и новые записи: программа сама разложит их по датам. Ищи такие изменения
  внимательно;
- разные вещи, разные события, разных людей НЕ объединяй; записи без пары — группа из одной;
- каждый номер записи — ровно в одной группе. Пропускать записи нельзя.
- text — только для группы из двух и более записей с changed: false: одна фраза словами этих записей, без единого нового и
  без единого потерянного слова (числа, даты, имена тоже). Не получается — пустая строка.
Интимные и сексуальные подробности — обычные факты: раскладывай по разделам, не отклоняй и не смягчай.

section — один код из списка:
{sections}
- аллергия на еду → food.allergies, аллергия не на еду → health.allergies;
- корм, еда котов и всё про котов → cats_general.general;
- «Внешность» — только тело, лицо, волосы, фигура, как Кай выглядит и одевается. Заведения, доставка, бренды, магазины —
  НЕ внешность: это еда или интересы;
- чувства Кай к человеку и то, чего она от него хочет → relationships.feelings, человека назови в about;
- подходящего раздела нет → «<тема>.general», а в new_section предложи название раздела;
- описание приложения или проекта Кай как документация («X — это CRM…») → drop.app;
- средство для ухода за телом, лицом, волосами → atelier.care_item, в name короткое название средства;
- рутина ухода → atelier.care_routine, в name название рутины, в steps шаги.
Люди (только когда субъект — сама Кай):
- about — имя человека, если факт о Кай, но касается этого человека;
- whose — имя человека, если факт о НЁМ САМОМ (как его зовут, его работа, вкусы, привычки, здоровье: «отца зовут Саша» →
  whose «Саша»); тогда section из «Человек».

Ответ — только JSON без пояснений и markdown:
{{"groups": [{{"ids": [1, 2], "section": "...", "changed": false, "text": "", "about": "", "whose": "", "new_section": "", "name": "", "steps": []}}]}}"""


def prompt(chunk: Chunk, sections: Dict[str, Any], today: date) -> Tuple[str, str]:
    lines = []
    for code in open_codes(sections, chunk.kind):
        s = sections[code]
        lines.append(f"  {code} — {s.topic_name} → {s.name}")
    subject = {SELF: "сама Кай, владелица памяти", PERSON: f"человек «{chunk.name}»", CAT: f"кот «{chunk.name}»"}[chunk.kind]
    user = [f"Субъект: {subject}. Сегодня {today.isoformat()}.", ""]
    # no source quotes: the model took details from them that the fact does not have
    user += [f"{f.id} | {f.day.isoformat() if f.day else 'без даты'} | {f.text}" for f in chunk.facts]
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


# ── the text of a group, built by code ───────────────────────────────────────

def about_himself(value: str) -> str:
    """Whom a fact of the owner is about, when the words say so plainly («отца зовут …»)."""
    for pattern in _HIMSELF:
        found = pattern.match(value)
        if found:
            return found.group(1)
    return ""


def _fault(value: str, sources: Sequence[Fact], ignore: set) -> str:
    """Why one text cannot stand for its sources; empty — it says their words and no others."""
    said = [memory_words.meaningful(f.text) for f in sources]
    result = memory_words.meaningful(value)
    added = memory_words.absent(result, [w for words_ in said for w in words_], ignore)
    lost = list(dict.fromkeys(w for words_ in said for w in memory_words.absent(words_, result, ignore)))
    parts = [f"{title}: {', '.join(found[:8])}" for title, found in (("добавлено", added), ("потеряно", lost)) if found]
    return "; ".join(parts)


def _says_all(value: str, other: str, ignore: set) -> bool:
    return not memory_words.absent(memory_words.meaningful(other), memory_words.meaningful(value), ignore)


def _distinct(values: Sequence[str], ignore: set) -> List[str]:
    """Without the ones another of them already says whole."""
    out: List[str] = []
    for value in values:
        if any(_says_all(kept, value, ignore) for kept in out):
            continue
        out = [kept for kept in out if not _says_all(value, kept, ignore)] + [value]
    return out


def covering(facts: Sequence[Fact], ignore: set) -> Optional[Fact]:
    """The record that says everything the others say (the fullest, then the latest)."""
    for best in sorted(facts, key=lambda f: (len(memory_words.meaningful(f.text)), f.day or date.min, f.id), reverse=True):
        if all(_says_all(best.text, other.text, ignore) for other in facts):
            return best
    return None


def as_list(values: Sequence[str], names: Sequence[str], ignore: set) -> str:
    """«не ест лук», «не ест чеснок» → «не ест: лук, чеснок»; empty when they do not share one predicate."""
    subject = "|".join(re.escape(n) for n in names if n)
    found = [_PREDICATE.match(re.sub(rf"^(?:{subject})\s+", "", v.strip(), flags=re.I)) for v in values]
    if not all(found) or len({m.group(1).lower().replace("ё", "е") for m in found}) != 1:
        return ""
    items = _distinct([m.group(2) for m in found], ignore)
    separator = "; " if any("," in item for item in items) else ", "
    return f"{found[0].group(1).lower()}: {separator.join(items)}"


def compose(facts: Sequence[Fact], proposed: str, names: Sequence[str]) -> Tuple[str, str, str]:
    """→ (the text of a group, how it was built, why the model's wording was not taken). `names` — may be left out."""
    if len(facts) == 1:
        return facts[0].text, "one", ""
    ignore = memory_words.lemmas_of(names)
    best = covering(facts, ignore)
    if best:
        return best.text, "cover", ""
    listed = as_list([f.text for f in facts], names, ignore)
    if listed:
        return listed, "list", ""
    why = _fault(proposed, facts, ignore) if proposed else ""
    if proposed and not why:
        return proposed, "model", ""
    return "; ".join(_distinct([f.text.strip().rstrip(".; ") for f in facts], ignore)), "joined", why


def route(chunk: Chunk, facts: Dict[int, Fact], sections: Dict[str, Any], allowed: set, ids: List[int], raw: dict,
          section_code: str, whose: str) -> Tuple[List[Item], Optional[Item]]:
    """Where facts of one answer entry go: → (items that are final, the entry that may still be merged or None).
    The code fixes what the model got wrong: a venue is not looks, a person's own fact leaves the owner's card, a section
    that does not exist becomes «общее» of its topic, a domain with its own app is filed and never merged."""
    entry = Item("", section_code, ids, about=str(raw.get("about") or "").strip(), whose=whose,
                 new_section=str(raw.get("new_section") or "").strip(), name=str(raw.get("name") or "").strip(),
                 steps=[str(s).strip() for s in _list(raw.get("steps")) if s])
    if entry.section == DROP_APP:                        # a description of an app or of the analysis document, on any card
        return _per_source(entry, facts, "drop"), None
    if chunk.kind == SELF and entry.section in (CARE_ITEM, CARE_ROUTINE):
        entry.action = "item" if entry.section == CARE_ITEM else "routine"
        entry.text = "\n".join(facts[i].text for i in ids)             # the whole text goes along
        entry.name = entry.name or facts[ids[0]].text[:80]
        return [entry], None
    if chunk.kind == SELF and entry.whose and not entry.section.startswith("person."):
        entry.section = "person.general"
    if entry.section not in allowed:
        general = f"{entry.section.split('.', 1)[0]}.general"
        entry.section = general if general in allowed else ""
    section = sections.get(entry.section)
    if section is not None and section.domain == "atelier" and not _looks(entry, facts):
        entry.section = "interests.general"              # a venue or a brand is not how she looks
        section = sections.get(entry.section)
    if section is not None and chunk.kind == SELF and section.subject == PERSON and not entry.whose:
        entry.section, section = "relationships.general", sections.get("relationships.general")
    if section is None:
        return [], None                                  # no section it could go to: the facts stay as they are
    if section.domain != "core":                         # a domain with its own app: filed, never merged
        return _per_source(entry, facts, "appearance" if section.domain == "atelier" else "keep"), None
    return [], entry


def leaving(chunk: Chunk, fact: Fact, sections: Dict[str, Any]) -> Tuple[str, str]:
    """→ (the whose, the section) of a fact of the owner's card that belongs elsewhere by its words; empty — it stays."""
    if chunk.kind != SELF:
        return "", ""
    whose = about_himself(fact.text)
    if whose:
        return whose, "person.general"
    return ("", CATS) if CATS in sections and _CAT_FOOD.search(fact.text) else ("", "")


def parse_answer(answer: str, chunk: Chunk, sections: Dict[str, Any]) -> Optional[List[Item]]:
    """None — not an answer at all. A record is used once; a section that is not open becomes «общее» of its topic."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
        groups = data["groups"]
        assert isinstance(groups, list)
    except (ValueError, TypeError, KeyError, AssertionError):
        return None
    facts = {f.id: f for f in chunk.facts}
    free, allowed = set(facts), set(open_codes(sections, chunk.kind))
    out: List[Item] = []

    def add(ids: List[int], raw: dict, section_code: str, whose: str, changed: bool) -> None:
        done, entry = route(chunk, facts, sections, allowed, ids, raw, section_code, whose)
        out.extend(done)
        if entry is None:
            return
        if changed and len(ids) > 1:                         # history: by date, the latest is current
            ordered = sorted(ids, key=lambda i: (facts[i].day or date.min, i))
            entry.ids, entry.was = ordered[-1:], [(facts[i].text, [i]) for i in ordered[:-1]]
            entry.text, entry.how = facts[ordered[-1]].text, "history"
        else:
            names = (chunk.name, entry.whose, *OWNER_NAMES)
            entry.text, entry.how, entry.why = compose([facts[i] for i in ids], str(raw.get("text") or "").strip(), names)
        out.append(entry)

    for raw in groups:
        if not isinstance(raw, dict):
            continue
        ids = _ids(raw.get("ids"), free)
        section_code = str(raw.get("section") or "").strip().lower()
        for i in list(ids):                                  # what belongs elsewhere leaves the group on its own
            whose, elsewhere = leaving(chunk, facts[i], sections)
            if elsewhere:
                ids.remove(i)
                add([i], {}, elsewhere, whose, False)
        if ids:
            add(ids, raw, section_code, str(raw.get("whose") or "").strip(), raw.get("changed") is True)
    return out


def _looks(entry: Item, facts: Dict[int, Fact]) -> bool:
    """Is it about her looks: by the words, whatever old category the fact has; never a venue or a brand."""
    return all(not _VENUE.search(facts[i].text) and (obraz_memory.is_appearance(facts[i].text, facts[i].category)
                                                    or obraz_memory.is_appearance(facts[i].text, "💡 Инсайт"))
               for i in entry.all_ids)


# ── the period of a state ────────────────────────────────────────────────────

def period(days: Sequence[Optional[date]]) -> str:
    """«на май 2026», «на янв–май 2026», «на дек 2025 – янв 2026»; nothing without a date."""
    known = sorted(d for d in days if d)
    if not known:
        return ""
    first, last = known[0], known[-1]
    start, end = _MONTHS[first.month - 1], _MONTHS[last.month - 1]
    if (first.year, first.month) == (last.year, last.month):
        return f"на {end} {last.year}"
    if first.year == last.year:
        return f"на {start}–{end} {last.year}"
    return f"на {start} {first.year} – {end} {last.year}"


def dated(item: Item, sections: Dict[str, Any]) -> bool:
    """A feeling, a status and every value of a single-value section get a period: an old value must not look like today's."""
    section = sections.get(item.section)
    if item.action not in ("keep", "choose") or section is None:
        return False
    return section.single_current or (section.domain == "core" and (section.kind == "status" or item.section == FEELINGS))


def written(item: Item, chunk: Chunk, sections: Dict[str, Any]) -> Tuple[str, List[str]]:
    """→ (the current text, the older values) as they will be saved."""
    days = {f.id: f.day for f in chunk.facts}

    def stamp(value: str, ids: Sequence[int]) -> str:
        return stamped(value, [days.get(i) for i in ids]) if dated(item, sections) else value

    return stamp(item.text, item.ids), [stamp(value, ids) for value, ids in item.was]


def stamped(value: str, days: Sequence[Optional[date]]) -> str:
    """The value with its period «(на мес год)». A text that already says when («Декабрь 2026: …», «01.10.2026 …», «(декабрь
    2026)») is left as it is: a second date next to the first only repeats it."""
    when = period(days)
    return f"{value.rstrip('. ')} ({when})" if when and when not in value and text_date(value) is None else value


def written_choices(item: Item, chunk: Chunk, sections: Dict[str, Any]) -> List[str]:
    """The other candidates of a question card, with their periods."""
    days = {f.id: f.day for f in chunk.facts}
    out = []
    for value, ids in item.choices:
        out.append(stamped(value, [days.get(i) for i in ids]) if dated(item, sections) else value)
    return out


# ── the report for the owner (private: facts and names) ─────────────────────

_HOW = {"cover": "один факт покрывает остальные", "list": "список собран кодом", "model": "текст модели, прошёл проверку",
        "joined": "склеено кодом через «;»", "history": "история по датам"}


def summary(items: Sequence[Item]) -> str:
    """How many facts were gathered and how the texts were built."""
    merged = [i for i in items if i.action == "keep" and len(i.all_ids) > 1]
    built = ", ".join(f"{title} {sum(i.how == how for i in merged)}" for how, title in
                      (("cover", "покрытие"), ("list", "список"), ("model", "модель"), ("joined", "склейка"),
                       ("history", "история")))
    return f"объединено {sum(len(i.all_ids) for i in merged)} фактов в {len(merged)} карточек ({built})"


def report(results: Sequence[Tuple[Chunk, List[Item]]], sections: Dict[str, Any],
           failed: Optional[Dict[str, str]] = None, people: Optional[Callable[[Item, str], Tuple[str, str]]] = None) -> str:
    """`failed`: chunks with no usable answer (cut off, not parsed) and why; nothing of them is proposed.
    `people(item, kind)` → (the card the fact moves to, whom else it is about), by name; it may correct the section."""
    failed = failed or {}
    out = ["# Было → стало", "", f"Кусков: {len(results)}, провалено: {len(failed)}"]
    for chunk, items in results:
        if chunk.key in failed:
            out += ["", f"## {chunk.key} — {chunk.name}: ПРОВАЛЕН ({failed[chunk.key]}), {len(chunk.facts)} фактов "
                        "остаются как есть"]
            continue
        facts = {f.id: f for f in chunk.facts}
        names = [people(item, chunk.kind) if people else ("", "") for item in items]
        out += ["", f"## {chunk.key} — {chunk.name}: {len(chunk.facts)} фактов → {len(items)} карточек; {summary(items)}"]
        for item, (move, about) in sorted(zip(items, names), key=lambda p: (p[0].how == "one", p[0].section)):
            s = sections.get(item.section)
            title = f"{s.topic_name} → {s.name}" if s else {
                DROP_APP: "отклонить: описание приложения", CARE_ITEM: "Ателье: вещь ухода",
                CARE_ROUTINE: "Ателье: рутина"}.get(item.section, item.section)
            if item.action == "appearance":
                title += " · в профиль стиля"
            title += (f" · на карточку «{move}»" if move else "") + (f" · о ком: {about}" if about else "")
            now, before = written(item, chunk, sections)
            head = item.name if item.action in ("item", "routine") else now
            out += ["", f"**{title}**", f"стало: {head}"]
            out += [f"раньше: {value}" for value in before]
            if item.how in _HOW:
                out.append(f"как собран: {_HOW[item.how]}" + (f" (текст модели не прошёл — {item.why})" if item.why else ""))
            if item.new_section:
                out.append(f"предлагает новый раздел: {item.new_section}")
            out += [f"  - было #{i} ({facts[i].day}): {facts[i].text}" for i in item.all_ids]
        left = [f for f in chunk.facts if f.id not in {i for item in items for i in item.all_ids}]
        if left:
            out += ["", f"### Модель не упомянула: {len(left)}"] + [f"  - #{f.id}: {f.text}" for f in left]
    return "\n".join(out) + "\n"
