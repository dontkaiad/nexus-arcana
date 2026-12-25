"""core/memory_import.py — import of facts exported from another assistant into Memory (#389, ADR-0053).

No LLM. Code finds the subject of each fact (the owner card, a person, a cat); zero or several matches become a question and
the fact is not written. The quote outweighs the model's `about`: a full name or nickname in it settles a bare first name,
and a quote that names somebody else instead becomes a question (core/name_mentions.py). An exact duplicate of a Memory fact is not written; a fact close in meaning is written and reported
as a pair. Every written row is `review_status = 'pending'`, `source = 'import_…'`: bots and search do not use it until
the owner confirms it in the Mini App. The `source` of a row says which import it came from: the prefix of the first entry of
`sources` (`claude:…`, `olya:…`, `chatgpt:…`).

Input: a JSON list of {n, about, category, fact, original, sources: [str], stated_at: "YYYY-MM-DD" | ""}.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core import memory_secrets
from core.cats import cat_fact_key
from core.db import get_engine
from core.memory_routing import _SELF_WORDS
from core.memory_reserved import ordinary_category
from core.people import fact_hash, guess_fact_type, norm_forms, owner_fact, strip_name_prefix
from core.rag import _embed, _vec_literal
from core.repos import pg_people_repo
from core.repos.memories_table import memories
from core import import_filters, memory_repeats, memory_taxonomy, memory_write
from core.repos import pg_fact_sources_repo, pg_memory_repeats_repo
from core.self_dedup import DEFAULT_THRESHOLD, clusters, polarity

SOURCE = "import_claude"
_SOURCE_BY_PREFIX = {"claude": SOURCE, "olya": "import_olya_doc", "chatgpt": "import_chatgpt"}
SOURCES = tuple(_SOURCE_BY_PREFIX.values())          # every `source` the review screen shows
NEAR_THRESHOLD = DEFAULT_THRESHOLD      # the same cosine as the "similar facts" screen (0.90), same polarity only
EMBED_BATCH = 128
_FIELDS = ("n", "about", "category", "fact", "original", "sources", "stated_at")

# A word of kinship is not a name: it is looked up in other names and in family cards that describe themselves with it.
_KIN = {
    "мама": r"мам|мать|матер", "мать": r"мам|мать|матер", "папа": r"пап|отец|отц", "отец": r"пап|отец|отц",
    "бабушка": r"бабушк|бабул", "дедушка": r"дедушк|дедул|\bдед\b", "брат": r"\bбрат", "сестра": r"сестр",
}


def source_of(sources: Sequence[str]) -> str:
    """The `source` of a row by the prefix of its first entry («chatgpt:memory»); no entry or no prefix means the first
    import. An unknown prefix is an error: the row would be filed under the wrong import."""
    prefix, colon, _ = str(sources[0] if sources else "").partition(":")
    return _SOURCE_BY_PREFIX[prefix] if colon else SOURCE


def load_facts(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("facts file: a JSON list is expected")
    seen = set()
    for row in data:
        missing = [k for k in _FIELDS if k not in row]
        if missing:
            raise ValueError(f"facts file: a row lacks {', '.join(missing)}")
        try:
            source_of(row["sources"])
        except KeyError as e:
            raise ValueError(f"facts file: unknown source prefix {e}") from None
        if row["n"] in seen:
            raise ValueError("facts file: `n` is not unique")
        seen.add(row["n"])
    return data


def screen(facts: Sequence[Dict[str, Any]]):
    """(facts that are taken, counter of the dropped by reason): what a chat export never gives to Memory (core/import_filters.py).
    A dropped row is not kept anywhere, not even its `n`."""
    return import_filters.screen(facts, fact=lambda r: r["fact"] or "", quote=lambda r: r["original"] or "")


def collapse(facts: Sequence[Dict[str, Any]],
             embed: Optional[Callable[[List[str]], List[List[float]]]] = None) -> List[Dict[str, Any]]:
    """Facts of one file that say the same about the same subject (cosine ≥ NEAR_THRESHOLD, one polarity) become one: the
    newest text, quote and date, all sources. Nothing is dropped for being old. Raises when embeddings are unavailable."""
    embed = embed or (lambda texts: _embed(texts, input_type="document"))
    rows = list(facts)
    texts = [f"{r['about']}: {r['fact']}" for r in rows]
    vectors = [v for start in range(0, len(texts), EMBED_BATCH) for v in embed(texts[start:start + EMBED_BATCH])]
    if len(vectors) != len(rows):
        raise RuntimeError("embeddings are unavailable: the file was not collapsed")
    units = [[x / (math.sqrt(math.sumprod(v, v)) or 1.0) for x in v] for v in vectors]
    by_about: Dict[str, List[int]] = {}
    for i, r in enumerate(rows):
        by_about.setdefault(normalize(r["about"]), []).append(i)
    edges = [(a, b, cos) for same in by_about.values() for k, a in enumerate(same) for b in same[k + 1:]
             if (cos := math.sumprod(units[a], units[b])) >= NEAR_THRESHOLD]
    merged, gone = {}, set()
    for group in clusters(edges, {i: polarity(r["fact"]) for i, r in enumerate(rows)}, threshold=NEAR_THRESHOLD):
        newest = max(group, key=lambda i: (rows[i]["stated_at"] or "", len(rows[i]["fact"])))
        sources = list(dict.fromkeys(s for i in group for s in rows[i]["sources"]))
        merged[group[0]] = {**rows[newest], "n": rows[group[0]]["n"], "sources": sources}
        gone.update(group[1:])
    return [merged.get(i, r) for i, r in enumerate(rows) if i not in gone]


# ── subjects ─────────────────────────────────────────────────────────────────

@dataclass
class Subject:
    kind: Optional[str] = None              # 'self' | 'person' | 'cat'; None = a question
    id: Optional[int] = None
    name: str = ""
    candidates: List[Dict[str, Any]] = field(default_factory=list)   # {type, id, name, rejected}

    @property
    def person_id(self) -> Optional[int]:
        return self.id if self.kind in ("self", "person") else None

    @property
    def cat_id(self) -> Optional[int]:
        return self.id if self.kind == "cat" else None


def _mention_forms(about: str) -> List[str]:
    """A name of several words is matched as a whole phrase only: word by word it would reach every namesake."""
    forms = norm_forms(about)
    return forms[:1] if len(about.split()) > 1 else forms


def _match(user_id: str, table: str, forms: List[str], *, rejected: bool) -> List[Dict[str, Any]]:
    if not forms:
        return []
    extra = " AND NOT is_self" if table == "people" else ""
    op = "=" if rejected else "<>"
    with get_engine().connect() as c:
        rows = c.execute(text(
            f"SELECT id, name FROM {table} WHERE user_id = :u AND status {op} 'rejected'{extra} "
            "AND aliases_norm && CAST(:f AS text[]) ORDER BY id"), {"u": user_id, "f": forms}).all()
    kind = "person" if table == "people" else "cat"
    return [{"type": kind, "id": r.id, "name": r.name, "rejected": rejected} for r in rows]


def _kin(user_id: str, kin: str, *, rejected: bool) -> List[Dict[str, Any]]:
    """A card that IS that relative: its name or a whole other name is the word, or it is a family card that describes itself
    with it. A word inside a longer name («мама Пончика») does not count."""
    op = "=" if rejected else "<>"
    with get_engine().connect() as c:
        rows = c.execute(text(
            f"SELECT id, name FROM people WHERE user_id = :u AND status {op} 'rejected' AND NOT is_self AND ("
            "EXISTS (SELECT 1 FROM unnest(array_append(aliases, name)) AS nm WHERE replace(lower(trim(nm)), 'ё', 'е') = :w) "
            "OR (relation = 'family' AND lower(COALESCE(about, '')) ~ :rx)) ORDER BY id"),
            {"u": user_id, "w": kin, "rx": _KIN[kin].replace(r"\b", r"\y")}).all()
    return [{"type": "person", "id": r.id, "name": r.name, "rejected": rejected} for r in rows]


def resolve_subject(user_id: str, about: str, quote: str = "") -> Subject:
    word = " ".join((about or "").lower().replace("ё", "е").split())
    if word in _SELF_WORDS:
        me = pg_people_repo.find_self(user_id)
        return Subject("self", me["id"], me["name"]) if me else Subject()
    forms = _mention_forms(about)
    suggested: List[Dict[str, Any]] = []
    if word in _KIN:                                        # never a cat
        live = _kin(user_id, word, rejected=False)
    else:
        found, offered = pg_people_repo.resolve_mention(user_id, about, quote)
        live = [{"type": "person", "id": p["id"], "name": p["name"], "rejected": False} for p in found]
        live += _match(user_id, "cats", forms, rejected=False)
        suggested = [{"type": "person", "id": p["id"], "name": p["name"], "rejected": False} for p in offered]
    if len(live) == 1:
        one = live[0]
        return Subject(one["type"], one["id"], one["name"])
    gone = (_kin(user_id, word, rejected=True) if word in _KIN
            else _match(user_id, "people", forms, rejected=True) + _match(user_id, "cats", forms, rejected=True))
    candidates = live + gone
    if not candidates and len(about.split()) > 1:           # nobody by the whole name: offer the cards sharing a word
        candidates = suggested + _match(user_id, "cats", norm_forms(about)[1:], rejected=False)
    return Subject(candidates=candidates)


# ── duplicates ───────────────────────────────────────────────────────────────

def normalize(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (value or "").lower().replace("ё", "е")).split())


def _same_subject_sql() -> str:
    return ("(m.person_id = CAST(:p AS bigint) OR m.cat_id = CAST(:c AS bigint) "
            "OR (m.person_id IS NULL AND m.cat_id IS NULL))")


def _existing_texts(user_id: str) -> List[Any]:
    """Every live Memory row, the earlier imports and the rejected too: a fact the owner refused does not come back."""
    with get_engine().connect() as c:
        return c.execute(text(
            "SELECT id, fact_text, source_quote, related_to, person_id, cat_id FROM memories "
            "WHERE user_id = :u AND NOT is_archived AND fact_text <> ''"), {"u": user_id}).all()


def find_exact(rows: Sequence[Any], subject: Subject, fact: str, original: str) -> Optional[int]:
    wanted = {normalize(fact), normalize(original)} - {""}
    for r in rows:
        if (r.person_id or r.cat_id) and (r.person_id, r.cat_id) != (subject.person_id, subject.cat_id):
            continue
        names = [n.strip() for n in (r.related_to or "").split(" | ") if n.strip()]
        bare = strip_name_prefix(r.fact_text, names[0], names[1:]) if names else r.fact_text
        if wanted & {normalize(r.fact_text), normalize(bare), normalize(r.source_quote or "")}:
            return int(r.id)
    return None


def find_near(user_id: str, subject: Subject, fact: str, vector: Sequence[float]) -> List[Dict[str, Any]]:
    """The closest facts of the same subject (or of nobody): [{id, cos}], best first, same polarity, cos ≥ 0.80."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, 1 - (m.embedding <=> CAST(:e AS vector)) AS cos FROM memories m "
            "WHERE m.user_id = :u AND NOT m.is_archived AND m.embedding IS NOT NULL "
            f"AND {_same_subject_sql()} ORDER BY m.embedding <=> CAST(:e AS vector) LIMIT 5"),
            {"u": user_id, "e": _vec_literal(vector), "p": subject.person_id, "c": subject.cat_id}).all()
    want = polarity(fact)
    return [{"id": int(r.id), "cos": float(r.cos)} for r in rows if float(r.cos) >= 0.80 and polarity(r.fact_text) == want]


# ── plan and write ───────────────────────────────────────────────────────────

def build_key(subject: Subject, fact: str) -> str:
    if subject.kind == "cat":
        return cat_fact_key(subject.cat_id, guess_fact_type(fact), fact)
    return f"person_{subject.person_id}_{guess_fact_type(fact)}_{fact_hash(fact)}"


@dataclass
class Plan:
    write: List[Dict[str, Any]] = field(default_factory=list)       # {row, subject, key, vector}
    questions: List[Dict[str, Any]] = field(default_factory=list)   # {n, about, candidates}
    exact: List[Dict[str, int]] = field(default_factory=list)       # {n, id}
    near: List[Dict[str, Any]] = field(default_factory=list)        # {n, id, cos}
    already: List[int] = field(default_factory=list)                # n: a row with this key exists
    near_checked: bool = True
    moved: List[Tuple[str, str]] = field(default_factory=list)      # (reserved category, ordinary one) of rows to write
    closest: List[float] = field(default_factory=list)              # best cosine of each fact, to judge the threshold
    repeats: List[Dict[str, Any]] = field(default_factory=list)     # {n, id, sources}: the same thought is in Memory
    dropped: Counter = field(default_factory=Counter)               # facts the filter refused, by reason: numbers only (#489)


def build_plan(user_id: str, facts: Sequence[Dict[str, Any]],
               embed: Optional[Callable[[List[str]], List[List[float]]]] = None,
               judge: Optional[memory_repeats.Ask] = None) -> Plan:
    """`judge` (the model) turns on the check of ADR-0056: a row that says what Memory already says is not written.
    Every row gets a section by code; nothing of an import changes a confirmed fact by itself (ADR-0058 §9)."""
    embed = embed or (lambda texts: _embed(texts, input_type="document"))
    plan = Plan()
    facts, plan.dropped = screen(facts)               # first of all: a refused fact reaches no lookup, question, embedding or row
    existing = _existing_texts(user_id)
    with get_engine().connect() as c:
        keys = {r[0] for r in c.execute(text(
            "SELECT key_name FROM memories WHERE user_id = :u AND (NOT is_archived OR merged_into IS NOT NULL)"),
            {"u": user_id})}
    subjects: Dict[Tuple[str, str], Subject] = {}
    fresh: List[Dict[str, Any]] = []
    sections = None
    for row in facts:
        about, fact = row["about"], (row["fact"] or "").strip()
        quote = row["original"] or ""
        if (about, quote) not in subjects:
            subjects[about, quote] = resolve_subject(user_id, about, quote)
        subject = subjects[about, quote]
        if not subject.kind or not fact:
            plan.questions.append({"n": row["n"], "about": about, "candidates": subject.candidates})
            continue
        key = build_key(subject, fact)
        if key in keys:                                   # first: a re-run of a file reports its own rows as written
            plan.already.append(row["n"])
            continue
        duplicate = find_exact(existing, subject, fact, row["original"])
        if duplicate:
            plan.exact.append({"n": row["n"], "id": duplicate})
            continue
        keys.add(key)
        category = ordinary_category(row["category"])
        if category != row["category"]:
            plan.moved.append((row["category"], category))
            row = {**row, "category": category}
        sections = sections if sections is not None else memory_write.load_sections()
        code = memory_taxonomy.choose(subject.kind, fact, memory_taxonomy.open_to(sections, subject.kind), category=category)
        fresh.append({"row": row, "subject": subject, "key": key, "vector": None,
                      "section_id": sections[code].id if code else None})

    if judge and fresh:
        fresh = _without_repeats(user_id, fresh, plan, embed, judge)

    for start in range(0, len(fresh), EMBED_BATCH):
        chunk = fresh[start:start + EMBED_BATCH]
        texts = [owner_fact(x["row"]["fact"].strip(), x["subject"].name, x["subject"].person_id) for x in chunk]
        vectors = embed(texts)
        if len(vectors) != len(chunk):
            plan.near_checked = False
            continue
        for item, vector in zip(chunk, vectors):
            item["vector"] = vector
            found = find_near(user_id, item["subject"], item["row"]["fact"], vector)
            if found:
                plan.closest.append(found[0]["cos"])
                if found[0]["cos"] >= NEAR_THRESHOLD:
                    plan.near.append({"n": item["row"]["n"], "id": found[0]["id"], "cos": round(found[0]["cos"], 3)})
    plan.write = fresh
    return plan


def _without_repeats(user_id: str, fresh: List[Dict[str, Any]], plan: Plan, embed, judge) -> List[Dict[str, Any]]:
    async def seen():
        gate = asyncio.Semaphore(4)

        async def one(item):
            async with gate:
                subject = item["subject"]
                return await memory_write.decide(
                    user_id, item["row"]["fact"].strip(), kind=subject.kind, person_id=subject.person_id,
                    cat_id=subject.cat_id, category=item["row"]["category"], trusted=False, status="pending",
                    embed=embed, ask=judge)
        return await asyncio.gather(*(one(item) for item in fresh))

    left = []
    for item, verdict in zip(fresh, asyncio.run(seen())):
        if verdict.outcome == "same":
            plan.repeats.append({"n": item["row"]["n"], "id": verdict.old_ids[0],
                                 "sources": list(item["row"]["sources"] or [])})
            continue
        item.update(similar=verdict.similar_to, replaces=verdict.replaces, section_id=verdict.section_id)
        left.append(item)
    return left


def _stated(value: str) -> Optional[date]:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def apply_plan(user_id: str, plan: Plan) -> int:
    """All rows in one transaction. Refuses a plan whose near-duplicates were not checked."""
    if not plan.near_checked:
        raise RuntimeError("near duplicates were not checked (embeddings unavailable): nothing written")
    with get_engine().begin() as c:
        for item in plan.write:
            row, subject = item["row"], item["subject"]
            if memory_secrets.find(row["fact"]) or memory_secrets.find(row["original"]):
                continue                      # a secret of an old chat stays in the chat (#554)
            new_id = c.execute(memories.insert().values(
                fact_text=row["fact"].strip(), key_name=item["key"], category=row["category"], scope="global",
                source=source_of(row["sources"]), related_to=subject.name, is_current=True, is_archived=False, user_id=user_id,
                person_id=subject.person_id, cat_id=subject.cat_id, cat_block="unsorted" if subject.cat_id else None,
                review_status="pending", source_quote=(row["original"] or "").strip() or None,
                source_message_date=_stated(row["stated_at"]), import_sources=list(row["sources"] or []),
                similar_to=item.get("similar"), section_id=item.get("section_id"), replaces_id=item.get("replaces"), valid_from=date.today() if item.get("replaces") else None,
            ).returning(memories.c.id)).scalar_one()
            if item.get("replaces"):
                from core.repos.pg_memory_proposals_repo import inherit_lock
                inherit_lock(c, user_id, [new_id], fresh=True)          # a wording that replaces a locked fact is locked (#423)
            if item["vector"] is not None:
                c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                          {"e": _vec_literal(item["vector"]), "i": new_id})
            pg_fact_sources_repo.add_import_in(c, user_id, new_id, quote=(row["original"] or "").strip() or None,
                                               message_date=_stated(row["stated_at"]), projects=list(row["sources"] or []))
        for repeat in plan.repeats:                       # one more mention of the old fact, with the new project
            pg_memory_repeats_repo.touch_in(c, user_id, [repeat["id"]], confirm=False, sources=repeat["sources"])
    from core.repos import pg_memory_inbox_repo
    pg_memory_inbox_repo.sync(user_id)                # the cards of the new facts (#422)
    return len(plan.write)
