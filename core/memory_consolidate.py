"""core/memory_consolidate.py — gather the facts of one subject and file them in one pass (#424, ADR-0058 §12).

A chunk is one card of a person or a cat (a big one is split by theme), or a topic of the owner. The model only rewords
and joins: code checks that no meaningful word is added or lost and drops what fails; the period of a state is written by
code from the dates of the sources. Facts of a domain
that has its own app (ADR-0059) are never merged here: they are only filed, or proposed to the Atelier. Nothing is written."""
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
from core.memory_subjects import is_system

SELF, PERSON, CAT = "self", "person", "cat"
MAX_CHUNK = 60                                # facts in one chunk: bigger ones lose facts and merge too much
DROP_APP, CARE_ITEM, CARE_ROUTINE = "drop.app", "atelier.care_item", "atelier.care_routine"
FEELINGS = "relationships.feelings"
CATS, OWNER_NAMES = "cats_general.general", ("Кай",)
_DATED = {FEELINGS, "about.insights", "adhd.blockers", "adhd.attention", "health.conditions", "health.sleep"}
_MONTHS = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
# what cats eat and use is about the cats, whatever chunk it came in
_CAT_FOOD = re.compile(r"\bкорм(а|у|ом|е|ы|ов)?\b|кошач|\bлоток\b|\bлотк|наполнител", re.I)
_VENUE = re.compile(r"\bкафе\b|ресторан|кофейн|\bбар(е|ы|ов)?\b|пицц|суши|доставк|магазин|маркетплейс|бренд", re.I)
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
    action: str = "keep"                      # keep | drop | appearance | item | routine
    about: str = ""                           # who else it is about (a name)
    whose: str = ""                           # a fact of the owner's chunk that belongs on this person's card
    state: bool = False                       # a state, feeling or opinion: it gets the period of its sources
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
            "SELECT m.id, m.fact_text, m.category, m.key_name, m.person_id, m.cat_id, m.section_id, m.review_status, "
            # an imported fact without a date of its own must not get the date of the import
            "CASE WHEN m.source LIKE 'import%' THEN m.source_message_date "
            "ELSE COALESCE(m.source_message_date, m.created_at::date) END AS day, p.name AS person, ct.name AS cat, "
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
    return Fact(r.id, r.fact_text, r.category, r.day, r.person_id, r.cat_id, r.mark)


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


SYSTEM = """Ты объединяешь и раскладываешь по разделам записи памяти Кай. Все записи — об одном субъекте, он назван в начале.

Ты ТОЛЬКО переформулируешь и объединяешь. Это главное правило:
- пиши словами из записей: нельзя добавить ни одного значимого слова и нельзя ни одного потерять;
- никаких уточнений, усилений, синонимов и выводов: «ест» — не «любит», «не тянет» — не «не пьёт», «может пропустить» — не
  «пропустит»; не объясняй, почему, и не додумывай, чего человек хочет;
- подробности в скобках, названия, числа и имена сохраняй все;
- не уверен, что можно объединить без потери, — оставь записи отдельными фактами.

Объединение:
- одна мысль, повторённая разными записями, → один факт;
- однородные пункты одного раздела («не ест», «любит», «аллергия на») → ОДИН факт-список: «не ест: а, б, в»;
- разные события, разные люди, разные периоды жизни НЕ склеивай;
- состояние, чувство или мнение изменилось со временем → в fact то, что верно по самой поздней дате, прежнее — в was по
  порядку от старого, каждое со своими ids. Не сливай разные периоды в «сейчас»;
- даты и периоды («на май 2026») НЕ пиши: их допишет программа;
- каждый номер записи — ровно в одном месте: в ids или в was. Пропускать записи нельзя.
Интимные и сексуальные подробности — обычные факты: раскладывай по разделам, не отклоняй и не смягчай.

Поля:
- state: true, если это состояние, чувство или мнение, которое может измениться;
- section — один код из списка:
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
- whose — имя человека, если факт о НЁМ САМОМ (его работа, вкусы, привычки, здоровье); тогда section из «Человек».

Ответ — только JSON без пояснений и markdown:
{{"facts": [{{"fact": "...", "section": "...", "ids": [1], "was": [{{"fact": "...", "ids": [2]}}], "state": false, "about": "", "whose": "", "new_section": "", "name": "", "steps": []}}]}}"""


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
                     about=str(raw.get("about") or "").strip(), whose=str(raw.get("whose") or "").strip(),
                     state=raw.get("state") is True, new_section=str(raw.get("new_section") or "").strip(),
                     name=str(raw.get("name") or "").strip(), steps=[str(s).strip() for s in _list(raw.get("steps")) if s])
        if not entry.ids or not entry.text:
            continue
        if chunk.kind == SELF and CATS in sections and any(_CAT_FOOD.search(facts[i].text) for i in entry.all_ids):
            entry.section = CATS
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
        if section is not None and section.domain == "atelier" and not _looks(entry, facts):
            entry.section = "interests.general"              # a venue or a brand is not how she looks
            section = sections.get(entry.section)
        if section is None:
            continue                                       # no section it could go to: the facts stay as they are
        if chunk.kind == SELF and section.subject == PERSON and not entry.whose:
            entry.section, section = "relationships.general", sections.get("relationships.general")
            if section is None:
                continue
        if section.domain == "atelier":
            out += _per_source(entry, facts, "appearance")
        elif section.domain != "core":
            out += _per_source(entry, facts, "keep")       # a domain with its own app: filed, never merged
        else:
            out.append(entry)
    return out


def _looks(entry: Item, facts: Dict[int, Fact]) -> bool:
    """Is it about her looks: by the words, whatever old category the fact has; never a venue or a brand."""
    return all(not _VENUE.search(facts[i].text) and (obraz_memory.is_appearance(facts[i].text, facts[i].category)
                                                    or obraz_memory.is_appearance(facts[i].text, "💡 Инсайт"))
               for i in entry.all_ids)


def _fault(value: str, sources: Sequence[Fact], ignore: set) -> str:
    """Why one result text cannot stand for its sources; empty — it says their words and no others."""
    said = [memory_words.meaningful(f.text) for f in sources]
    result = memory_words.meaningful(value)
    added = memory_words.absent(result, [w for words_ in said for w in words_], ignore)
    lost = list(dict.fromkeys(w for words_ in said for w in memory_words.absent(words_, result, ignore)))
    parts = [f"{title}: {', '.join(found[:8])}" for title, found in (("добавлено", added), ("потеряно", lost)) if found]
    return "; ".join(parts)


def check(items: Sequence[Item], chunk: Chunk) -> Tuple[List[Item], List[Tuple[Item, str]]]:
    """→ (usable, [(rejected, why)]). The facts of a rejected item stay as they are."""
    facts = {f.id: f for f in chunk.facts}
    good, bad = [], []
    for item in items:
        if item.action != "keep":
            good.append(item)                      # the text is the source text
            continue
        # names that may come and go: the subject of the card, the owner, whose card the fact moves to
        ignore = memory_words.lemmas_of((chunk.name, item.whose, *OWNER_NAMES))
        why = ""
        for value, ids in [*item.was, (item.text, item.ids)]:
            why = why or _fault(value, [facts[i] for i in ids], ignore)
        if why:
            bad.append((item, why))
        else:
            good.append(item)
    return good, bad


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
    section = sections.get(item.section)
    return item.action == "keep" and section is not None and section.domain == "core" and (
        item.state or section.kind == "status" or item.section in _DATED)


def written(item: Item, chunk: Chunk, sections: Dict[str, Any]) -> Tuple[str, List[str]]:
    """→ (the current text, the older values) as they will be saved: states carry the period of their sources."""
    days = {f.id: f.day for f in chunk.facts}

    def stamp(value: str, ids: Sequence[int]) -> str:
        when = period([days.get(i) for i in ids]) if dated(item, sections) else ""
        return f"{value.rstrip('. ')} ({when})" if when and when not in value else value

    return stamp(item.text, item.ids), [stamp(value, ids) for value, ids in item.was]


# ── the report for the owner (private: facts and names) ─────────────────────

def report(results: Sequence[Tuple[Chunk, List[Item], List[Tuple[Item, str]]]], sections: Dict[str, Any],
           failed: Optional[Dict[str, str]] = None, people: Optional[Callable[[Item, str], Tuple[str, str]]] = None) -> str:
    """`failed`: chunks with no usable answer (cut off, not parsed) and why; nothing of them is proposed.
    `people(item, kind)` → (the card the fact moves to, whom else it is about), by name."""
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
            now, before = written(item, chunk, sections)
            move, about = people(item, chunk.kind) if people else ("", "")
            title += (f" · на карточку «{move}»" if move else "") + (f" · о ком: {about}" if about else "")
            head = item.name if item.action in ("item", "routine") else now
            out += ["", f"**{title}**", f"стало: {head}"]
            out += [f"раньше: {value}" for value in before]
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
