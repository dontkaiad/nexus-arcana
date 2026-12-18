"""core/memory_cleanup.py — group pending facts by meaning and propose one summary per group (#392, ADR-0054).

Grouping is code (stored embeddings, complete link, same polarity); the summary is a model call with the role `parse`.
Code checks what the model returns: the category is from the list, the ids are of the group, and a summary with a number
that no source has is replaced by the newest source text. Nothing is written here."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core.db import get_engine
from core.memory_subjects import SELF_CATEGORIES
from core.self_dedup import clusters, polarity

THRESHOLD = 0.83            # cosine of stored embeddings: every member of a group with every other
MAX_GROUP = 8
CONCURRENCY = 4
CATEGORIES: List[str] = ["👥 Люди"] + [c for c in SELF_CATEGORIES if not c.startswith("❓")]

SYSTEM = """Ты собираешь из нескольких записей памяти Кай ОДИН итоговый факт. Все записи отнесены к одному субъекту, он назван в начале.

Правила:
- только то, что есть в записях: ничего не добавляй, не объясняй и не обобщай;
- если записи расходятся, свежая по дате важнее; даты и «с какого времени» не теряй;
- если запись одна и она уже хороша, верни её текст без изменений;
- category — одна из списка: {categories};
- subject_ok: false, если записи на самом деле о другом человеке, а не о названном субъекте; тогда в other напиши, о ком;
- stale: true, если это возраст, «сейчас» или «пока» без даты, планы, срок которых мог пройти, или вряд ли это так сегодня;
- ids: номера записей, вошедших в итог; запись про другое не включай.

Ответ — только JSON без пояснений и markdown:
{{"fact": "...", "category": "...", "subject_ok": true, "other": "", "stale": false, "ids": [1]}}"""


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


@dataclass
class Proposal:
    fact_ids: List[int]
    summary: str
    category: str
    subject_ok: bool
    other_name: str
    stale: bool
    numbers_replaced: bool = False


def pending_facts(user_id: str, sources: Sequence[str], *, skip_ids: Sequence[int] = ()) -> List[Fact]:
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.source_message_date, m.person_id, m.cat_id, "
            "COALESCE(p.name, ct.name, m.related_to, '') AS subject, COALESCE(p.is_self, false) AS is_self "
            "FROM memories m LEFT JOIN people p ON p.id = m.person_id LEFT JOIN cats ct ON ct.id = m.cat_id "
            "WHERE m.user_id = :u AND m.source = ANY(:s) AND m.review_status = 'pending' AND NOT m.is_archived "
            "AND m.fact_text <> '' AND NOT (m.id = ANY(CAST(:skip AS bigint[]))) ORDER BY m.id"),
            {"u": user_id, "s": list(sources), "skip": list(skip_ids)}).all()
    return [Fact(r.id, r.fact_text, r.source_quote or "", r.category, r.source_message_date, r.person_id, r.cat_id,
                 r.subject, r.is_self) for r in rows]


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


def build_groups(user_id: str, sources: Sequence[str], *, threshold: float = THRESHOLD,
                 skip_ids: Sequence[int] = ()) -> List[List[Fact]]:
    facts = pending_facts(user_id, sources, skip_ids=skip_ids)
    return group_facts(facts, similar_pairs(user_id, [f.id for f in facts], threshold), threshold)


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
    replaced = not _numbers(summary) <= known
    category = {_plain(c): c for c in CATEGORIES}.get(_plain(str(data.get("category") or "")), newest.category)
    return Proposal(
        fact_ids=[f.id for f in used], summary=newest.text if replaced else summary, category=category,
        subject_ok=data.get("subject_ok") is not False, other_name=str(data.get("other") or "").strip(),
        stale=data.get("stale") is True, numbers_replaced=replaced)


Ask = Callable[[str, str, Dict[str, int]], Awaitable[str]]          # (system, user, usage_out) → answer


async def propose(groups: Sequence[Sequence[Fact]], ask: Ask, today: date) -> Tuple[List[Optional[Proposal]], Dict[str, int]]:
    """One call per group; the result is in the order of `groups`."""
    usage = {"input_tokens": 0, "output_tokens": 0}
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(group: Sequence[Fact]) -> Optional[Proposal]:
        spent: Dict[str, int] = {}
        system, user = prompt(group, today)
        async with gate:
            try:
                answer = await ask(system, user, spent)
            except Exception:                                   # the wrapper has retried; this group is skipped
                return None
        for key in usage:
            usage[key] += spent.get(key, 0)
        return parse_answer(answer, group)

    return list(await asyncio.gather(*(one(g) for g in groups))), usage
