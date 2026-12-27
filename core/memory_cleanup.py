"""core/memory_cleanup.py — group pending facts by meaning and propose one summary per group (#392, ADR-0054).

Grouping is code (stored embeddings, complete link). Facts close enough (THRESHOLD, same polarity) form a group with one
summary; similar but different groups (RELATED) only share a card. The summary is a model call with the role `parse`, and
code checks it: category from the list, ids of the group, no number that the sources do not have, not much longer than the
longest source (else these are different facts), `stale` only for an undated state. A processed fact is marked with its
state and is not sent again until that state changes. Nothing is written here."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core import cats_gate
from core.db import get_engine
from core.memory_subjects import SELF_CATEGORIES
from core.self_dedup import clusters, polarity

THRESHOLD = 0.83            # cosine of stored embeddings: every member of a group with every other
RELATED = 0.74              # similar but different: shown side by side on one card, never merged
MAX_GROUP = 8
MAX_CARD = 8                # groups on one card
MAX_GROWTH = 1.2            # a summary longer than this × the longest source is not one fact
RELATIONS = "💞 Отношения"
_STATE = re.compile(r"\b(?:сейчас|пока|на данный момент|в настоящее время|нынешн\w*|текущ\w*|в этом (?:году|месяце)|на этой неделе|"
                    r"недавно|скоро|временно|ищет|планирует|собирается|хочет|жд[её]т|в поиске|в процессе)\b|\b\d{1,2}\s*(?:лет|года?)\b", re.I)
_DATED = re.compile(r"\b(?:19|20)\d\d\b|\b\d{1,2}[./]\d{1,2}\b|\b(?:январ|феврал|апрел|июн|июл|август|сентябр|октябр|ноябр|декабр)|"
                    r"\b(?:марта|марте|мая|мае)\b", re.I)
CONCURRENCY = 4
# The state of the memories row `m` as the model sees it: text, category and subject. `m.cleanup_mark` keeps the processed one.
MARK_SQL = ("md5(concat_ws(chr(31), m.fact_text, m.category, COALESCE(m.person_id::text, ''), COALESCE(m.cat_id::text, ''), "
            "CASE WHEN m.person_id IS NULL AND m.cat_id IS NULL THEN m.related_to ELSE '' END))")
CATEGORIES: List[str] = ["👥 Люди"] + [c for c in SELF_CATEGORIES if not c.startswith("❓")]

SYSTEM = """Ты собираешь из нескольких записей памяти Кай ОДИН итоговый факт. Все записи отнесены к одному субъекту, он назван в начале.

Правила:
- только то, что есть в записях: ничего не добавляй, не объясняй и не обобщай;
- итог не длиннее самой длинной из объединяемых записей. Если всё в такую длину не помещается, это РАЗНЫЕ факты: объедини только те, что повторяют друг друга (их номера в ids), остальные не включай;
- если записи расходятся, свежая по дате важнее; даты и «с какого времени» не теряй;
- если запись одна и она уже хороша, верни её текст без изменений;
- category — одна из списка: {categories};
- subject_ok: false, если записи на самом деле о другом человеке, а не о названном субъекте; тогда в other напиши, о ком;
- stale: true ТОЛЬКО для состояния, привязанного к моменту и без даты: «сейчас ищет», «пока живёт у подруги», «27 лет», «собирается переехать». Событие («переехала», «купила», «рассталась»), факт с датой, вкус, привычка, черта характера — это не stale;
- feelings: true, если запись о чувствах самой Кай к субъекту (нравится ей, скучает по нему, злится на него, влюблена), а не о том, какой субъект и что он делает. Тогда в fact назови субъекта по имени. Чувства Кай не объединяй с фактами о самом субъекте;
- ids: номера записей, вошедших в итог; запись про другое не включай.

Ответ — только JSON без пояснений и markdown:
{{"fact": "...", "category": "...", "subject_ok": true, "other": "", "feelings": false, "stale": false, "ids": [1]}}"""


@dataclass
class Fact:
    id: int
    text: str
    quote: str
    category: str
    day: Optional[date]
    person_id: Optional[int]
    cat_id: Optional[int]
    subject: str
    is_self: bool
    mark: str = ""                      # MARK_SQL of the row as it was read
    done: bool = False                  # processed earlier and not changed since


@dataclass
class Proposal:
    fact_ids: List[int]
    summary: str
    category: str
    subject_ok: bool
    other_name: str
    stale: bool
    replaced: bool = False              # the model's summary was not usable and the newest source text stands instead
    to_self: bool = False               # the owner's feelings: accepting moves it to the owner card
    card_id: int = 0


def pending_facts(user_id: str, sources: Sequence[str], *, skip_ids: Sequence[int] = (),
                  new_only: bool = False) -> List[Fact]:
    """`new_only` leaves out the facts processed earlier in their present state."""
    params = {"u": user_id, "s": list(sources), "skip": list(skip_ids)}
    cards = cats_gate.cards_sql("ct", user_id, params)
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.source_message_date, m.person_id, m.cat_id, "
            "COALESCE(p.name, ct.name, m.related_to, '') AS subject, COALESCE(p.is_self, false) AS is_self, "
            f"{MARK_SQL} AS mark, COALESCE(m.cleanup_mark = {MARK_SQL}, false) AS done "
            f"FROM memories m LEFT JOIN people p ON p.id = m.person_id LEFT JOIN {cards} ON ct.id = m.cat_id "
            "WHERE m.user_id = :u AND m.source = ANY(:s) AND m.review_status = 'pending' AND NOT m.is_archived "
            "AND m.fact_text <> '' AND NOT (m.id = ANY(CAST(:skip AS bigint[]))) ORDER BY m.id"),
            params).all()
    return [Fact(r.id, r.fact_text, r.source_quote or "", r.category, r.source_message_date, r.person_id, r.cat_id,
                 r.subject, r.is_self, r.mark, r.done) for r in rows if not (new_only and r.done)]


def similar_pairs(user_id: str, ids: Sequence[int], threshold: float) -> List[Tuple[int, int, float]]:
    """Pairs of the same subject among `ids` with cosine ≥ threshold, by the stored embeddings."""
    if not ids:
        return []
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT a.id AS x, b.id AS y, 1 - (a.embedding <=> b.embedding) AS cos FROM memories a JOIN memories b "
            "ON a.id < b.id AND a.person_id IS NOT DISTINCT FROM b.person_id AND a.cat_id IS NOT DISTINCT FROM b.cat_id "
            "AND (a.person_id IS NOT NULL OR a.cat_id IS NOT NULL OR a.related_to = b.related_to) "
            "WHERE a.user_id = :u AND b.user_id = :u AND a.id = ANY(:i) AND b.id = ANY(:i) "
            "AND a.embedding IS NOT NULL AND b.embedding IS NOT NULL AND 1 - (a.embedding <=> b.embedding) >= :t"),
            {"u": user_id, "i": list(ids), "t": threshold}).all()
    return [(r.x, r.y, float(r.cos)) for r in rows]


def group_facts(facts: Sequence[Fact], pairs: Sequence[Tuple[int, int, float]], threshold: float = THRESHOLD) -> List[List[Fact]]:
    """Every fact lands in exactly one group; a fact without a close one is a group of its own."""
    by_id = {f.id: f for f in facts}
    linked = clusters(pairs, {f.id: polarity(f.text) for f in facts}, threshold=threshold)
    groups = [[by_id[i] for i in g[start:start + MAX_GROUP]] for g in linked for start in range(0, len(g), MAX_GROUP)]
    taken = {f.id for g in groups for f in g}
    return groups + [[f] for f in facts if f.id not in taken]


def card_groups(groups: Sequence[Sequence[Fact]], pairs: Sequence[Tuple[int, int, float]],
                related: float = RELATED) -> List[List[List[Fact]]]:
    """Cards of similar groups (complete link over the closest pair of facts of two groups); every group on exactly one."""
    unit = {f.id: i for i, g in enumerate(groups) for f in g}
    best: Dict[Tuple[int, int], float] = {}
    for a, b, cos in pairs:
        x, y = sorted((unit[a], unit[b]))
        if x != y:
            best[(x, y)] = max(cos, best.get((x, y), 0.0))
    linked = clusters([(x, y, c) for (x, y), c in best.items()], {i: "" for i in range(len(groups))}, threshold=related)
    cards = [c[start:start + MAX_CARD] for c in linked for start in range(0, len(c), MAX_CARD)]
    taken = {i for c in cards for i in c}
    return [[list(groups[i]) for i in c] for c in cards + [[i] for i in range(len(groups)) if i not in taken]]


def build_cards(user_id: str, sources: Sequence[str], *, threshold: float = THRESHOLD, related: float = RELATED,
                skip_ids: Sequence[int] = (), new_only: bool = False) -> List[List[List[Fact]]]:
    facts = pending_facts(user_id, sources, skip_ids=skip_ids, new_only=new_only)
    pairs = similar_pairs(user_id, [f.id for f in facts], min(related, threshold))
    return card_groups(group_facts(facts, pairs, threshold), pairs, related)


def prompt(group: Sequence[Fact], today: date) -> Tuple[str, str]:
    head = group[0]
    subject = "сама Кай, владелица памяти" if head.is_self else head.subject
    lines = [f"Субъект: {subject}. Сегодня {today.isoformat()}.", ""]
    for f in sorted(group, key=lambda f: (f.day or date.min, f.id)):
        quote = f" | цитата: «{f.quote}»" if f.quote and f.quote != f.text else ""
        lines.append(f"{f.id} | {f.day.isoformat() if f.day else 'без даты'} | {f.text}{quote}")
    return SYSTEM.format(categories=", ".join(CATEGORIES)), "\n".join(lines)


def _plain(name: str) -> str:
    return re.sub(r"[^\w]+", "", name or "", flags=re.U).lower()


def _numbers(value: str) -> set:
    return set(re.findall(r"\d+", value or ""))


def parse_answer(answer: str, group: Sequence[Fact]) -> Optional[Proposal]:
    """None = the answer is unusable and the group stays without a proposal."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
        summary = str(data.get("fact") or "").strip()
        ids = {int(i) for i in (data.get("ids") or [])}
    except (ValueError, TypeError, AttributeError):
        return None
    if not summary:
        return None
    used = [f for f in group if f.id in ids] or list(group)
    newest = max(used, key=lambda f: (f.day or date.min, f.id))
    known = set().union(*(_numbers(f"{f.text} {f.quote} {f.day.isoformat() if f.day else ''}") for f in used))
    replaced = not _numbers(summary) <= known or len(summary) > MAX_GROWTH * max(len(f.text) for f in used)
    if replaced:
        summary = newest.text
    category = {_plain(c): c for c in CATEGORIES}.get(_plain(str(data.get("category") or "")), newest.category)
    subject_ok, other = data.get("subject_ok") is not False, str(data.get("other") or "").strip()
    head = used[0]
    to_self = data.get("feelings") is True and not head.is_self and head.cat_id is None
    if to_self:
        subject_ok, other, category = False, "я", RELATIONS
        summary = _naming(summary, head.subject)
    return Proposal(
        fact_ids=[f.id for f in used], summary=summary, category=category, subject_ok=subject_ok, other_name=other,
        stale=data.get("stale") is True and bool(_STATE.search(summary)) and not _DATED.search(summary),
        replaced=replaced, to_self=to_self)


def _naming(summary: str, name: str) -> str:
    """A fact moved to the owner card must still say about whom: a person's facts are stored without the name."""
    first = (name.split() or [""])[0]
    stem = first[:max(3, len(first) - 1)].lower()
    return summary if not stem or stem in summary.lower() else f"{name}: {summary}"


def needs_decision(p: Proposal) -> bool:
    """Is there anything to decide: several facts become one, another subject, the owner's feelings, or an old state.
    Otherwise the fact stays as it is, in the per-fact lists, and gets no proposal."""
    return len(p.fact_ids) > 1 or not p.subject_ok or p.to_self or p.stale


Ask = Callable[[str, str, Dict[str, int]], Awaitable[str]]          # (system, user, usage_out) → answer


async def propose(cards: Sequence[Sequence[Sequence[Fact]]], ask: Ask,
                  today: date) -> Tuple[List[Proposal], Dict[str, int]]:
    """Proposals of all cards, in card order. A fact the model left out of its group, or every fact of a group whose
    summary did not pass the checks, gets a proposal of its own on the same card. The counters: tokens, `failed` (calls
    without a usable answer), `split` (groups taken apart), of them `too_long` (the summary did not pass the length or
    number check)."""
    stats = {"input_tokens": 0, "output_tokens": 0, "failed": 0, "split": 0, "too_long": 0}
    gate = asyncio.Semaphore(CONCURRENCY)

    async def call(group: Sequence[Fact]) -> Optional[Proposal]:
        spent: Dict[str, int] = {}
        system, user = prompt(group, today)
        async with gate:
            try:
                answer = await ask(system, user, spent)
            except Exception:                                   # the wrapper has retried; this group is skipped
                answer = ""
        for key in ("input_tokens", "output_tokens"):
            stats[key] += spent.get(key, 0)
        got = parse_answer(answer, group)
        stats["failed"] += got is None
        return got

    async def unit(group: Sequence[Fact], card_id: int) -> List[Proposal]:
        got = await call(group)
        if got is None:
            return []
        rest = [f for f in group if f.id not in got.fact_ids]
        if got.replaced and len(got.fact_ids) > 1:              # one text cannot stand for several facts
            rest, got = list(group), None
            stats["too_long"] += 1
        if rest:
            stats["split"] += 1
        singles = [p for p in await asyncio.gather(*(call([f]) for f in rest)) if p]
        out = ([got] if got else []) + singles
        for p in out:
            p.card_id = card_id
        return out

    done = await asyncio.gather(*(unit(g, min(f.id for gg in card for f in gg)) for card in cards for g in card))
    return [p for part in done for p in part], stats
