"""core/repos/pg_memory_repeats_repo.py — statements of facts and clusters of repeats (ADR-0056).

A fact keeps its text until a cluster is accepted. Then the repeated statements are marked `removed_by` and the fact is
composed again from what is left; with nothing left it is hidden under the keeper (`is_archived` + `merged_into`, as the
other duplicates). Undo unmarks and composes back. A fact whose text is not what the statements compose was edited by
somebody else and is never rewritten."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core import cats_gate
from core.db import get_engine
from core.rag import _vec_literal
from core.repos import pg_fact_sources_repo
from core.repos.pg_memory_proposals_repo import retire_replaced

_LIVE = "NOT m.is_archived AND m.fact_text <> '' AND m.review_status IN ('confirmed', 'pending')"
# The state of the row as a run read it: a fact changed since is not touched by `apply_plan`.
MARK = ("md5(concat_ws(chr(31), m.fact_text, m.review_status, COALESCE(m.person_id::text, ''), "
        "COALESCE(m.cat_id::text, ''), m.related_to))")


class Outdated(ValueError):
    """The cluster no longer describes the facts."""


def _subject(subject) -> Tuple[str, Dict[str, Any]]:
    if subject.person_id:
        return "m.person_id = :p", {"p": subject.person_id}
    if subject.cat_id:
        return "m.cat_id = :c", {"c": subject.cat_id}
    return "m.person_id IS NULL AND m.cat_id IS NULL AND lower(m.related_to) = lower(:r)", {"r": subject.related_to or ""}


# ── the check of a new write ─────────────────────────────────────────────────

def _neighbourhood(subject) -> Tuple[str, Dict[str, Any]]:
    """The facts a new write is compared with: current ones of the same subject, of its section or without a section
    (old facts are filed only by the cleanup, ADR-0058 §12, and must still be seen as repeats)."""
    where, params = _subject(subject)
    where += " AND m.is_current"
    if subject.section_id:
        where += (" AND (m.section_id = :s OR m.section_id IS NULL "          # «общее» = nobody knows yet
                  "OR m.section_id IN (SELECT id FROM memory_sections WHERE code = 'general'))")
        params["s"] = subject.section_id
    if subject.related_person_id:
        where += " AND (m.related_person_id = :rp OR m.related_person_id IS NULL)"
        params["rp"] = subject.related_person_id
    if subject.exclude:
        where += " AND NOT (m.id = ANY(CAST(:x AS bigint[])))"
        params["x"] = [int(i) for i in subject.exclude]
    return where, params


def current_in_section(user_id: str, subject, section_id: int, related_person_id: Optional[int]) -> Optional[Any]:
    """The newest current confirmed fact of this subject in this section about the same person (`single_current`)."""
    where, params = _subject(subject)
    with get_engine().connect() as c:
        return c.execute(text(
            f"SELECT m.id, m.fact_text, m.key_name FROM memories m WHERE m.user_id = :u AND {_LIVE} AND {where} "
            f"AND m.is_current AND m.review_status = 'confirmed' AND m.section_id = :s "
            f"AND m.related_person_id IS NOT DISTINCT FROM CAST(:rp AS bigint) ORDER BY m.id DESC LIMIT 1"),
            {"u": user_id, "s": section_id, "rp": related_person_id, **params}).first()


def subject_facts(user_id: str, subject) -> List[Any]:
    where, params = _neighbourhood(subject)
    with get_engine().connect() as c:
        return c.execute(text(f"SELECT m.id, m.fact_text, m.key_name, m.review_status FROM memories m "
                              f"WHERE m.user_id = :u AND {_LIVE} AND {where} ORDER BY m.id"), {"u": user_id, **params}).all()


def nearest(user_id: str, subject, vectors: Sequence[Sequence[float]], limit: int, threshold: float) -> List[List[int]]:
    """For every vector the facts of the subject closest to it, by the whole fact or by one of its statements."""
    where, params = _neighbourhood(subject)
    out = []
    with get_engine().connect() as c:
        for vector in vectors:
            rows = c.execute(text(
                f"SELECT id, max(cos) AS cos FROM ("
                f"SELECT m.id, 1 - (m.embedding <=> CAST(:v AS vector)) AS cos FROM memories m "
                f"WHERE m.user_id = :u AND m.embedding IS NOT NULL AND {_LIVE} AND {where} "
                f"UNION ALL SELECT m.id, 1 - (s.embedding <=> CAST(:v AS vector)) FROM memory_statements s "
                f"JOIN memories m ON m.id = s.fact_id WHERE s.user_id = :u AND s.removed_by IS NULL "
                f"AND s.embedding IS NOT NULL AND {_LIVE} AND {where}) q "
                f"GROUP BY id HAVING max(cos) >= :t ORDER BY cos DESC, id LIMIT :n"),
                {"u": user_id, "v": _vec_literal(vector), "t": threshold, "n": limit, **params}).all()
            out.append([r.id for r in rows])
    return out


def touch(user_id: str, fact_ids: Sequence[int], *, confirm: bool, sources: Sequence[str] = ()) -> int:
    with get_engine().begin() as c:
        return touch_in(c, user_id, fact_ids, confirm=confirm, sources=sources)


def touch_in(c, user_id: str, fact_ids: Sequence[int], *, confirm: bool, sources: Sequence[str] = ()) -> int:
    touched = c.execute(text(
        "UPDATE memories SET mention_count = mention_count + 1, "
        "first_mention_date = COALESCE(first_mention_date, source_message_date, created_at::date), "
        "last_mention_date = GREATEST(COALESCE(last_mention_date, CURRENT_DATE), CURRENT_DATE), "
        "import_sources = CASE WHEN cardinality(CAST(:s AS text[])) = 0 THEN import_sources ELSE "
        "(SELECT array_agg(DISTINCT x) FROM unnest(COALESCE(import_sources, '{}') || CAST(:s AS text[])) x) END, "
        "review_status = CASE WHEN :confirm AND review_status = 'pending' THEN 'confirmed' ELSE review_status END, "
        "updated_at = now() WHERE id = ANY(:i) AND user_id = :u"),
        {"i": list(fact_ids), "u": user_id, "confirm": confirm, "s": list(sources)}).rowcount
    for fid in fact_ids:                       # the mention is a source of its own (#422)
        for project in dict.fromkeys(sources):
            pg_fact_sources_repo.add_in(c, user_id, int(fid), import_batch=project)
    if confirm:
        retire_replaced(c, user_id, list(fact_ids))
    return touched

# ── a run over the whole Memory ──────────────────────────────────────────────

def all_facts(user_id: str) -> List[Any]:
    """Live confirmed and pending facts of every source and subject, with the names of their subjects."""
    params = {"u": user_id}
    cards = cats_gate.cards_sql("k", user_id, params)
    with get_engine().connect() as c:
        return c.execute(text(
            f"SELECT m.id, m.fact_text, m.review_status, m.source, m.category, m.key_name, m.person_id, m.cat_id, "
            f"m.related_to, {MARK} AS mark, p.name AS person_name, COALESCE(p.is_self, false) AS is_self, k.name AS cat_name "
            f"FROM memories m LEFT JOIN people p ON p.id = m.person_id LEFT JOIN {cards} ON k.id = m.cat_id "
            f"WHERE m.user_id = :u AND {_LIVE} ORDER BY m.id"), params).all()


def stored_statements(user_id: str) -> Dict[int, List[Any]]:
    with get_engine().connect() as c:
        rows = c.execute(text("SELECT id, fact_id, pos, text, original, base_text, removed_by FROM memory_statements "
                              "WHERE user_id = :u ORDER BY fact_id, pos"), {"u": user_id}).all()
    out: Dict[int, List[Any]] = {}
    for r in rows:
        out.setdefault(r.fact_id, []).append(r)
    return out


def compose(rows: Sequence[Any], removed: Sequence[int] = (), replaced: Optional[Dict[int, str]] = None) -> Optional[str]:
    """The text of a fact from its statements; untouched statements give the original text back; None — nothing is left."""
    replaced = replaced or {}
    left, changed = [], False
    for r in rows:
        if r.removed_by is not None or r.id in removed:
            changed = True
            continue
        value = replaced.get(r.id, r.text)
        changed = changed or value != r.original
        left.append(value)
    if not left:
        return None
    return "; ".join(left) if changed else rows[0].base_text


def rejected_pairs(user_id: str) -> List[Tuple[Tuple[int, str], Tuple[int, str]]]:
    """Statements the owner said are not repeats of each other: (fact id, text) pairs, never proposed again."""
    with get_engine().connect() as c:
        clusters = c.execute(text("SELECT statement_ids FROM memory_clusters WHERE user_id = :u AND status = 'rejected'"),
                             {"u": user_id}).all()
        ids = sorted({i for r in clusters for i in r.statement_ids})
        rows = c.execute(text("SELECT id, fact_id, text FROM memory_statements WHERE id = ANY(:i)"),
                         {"i": ids}).all() if ids else []
    by_id = {r.id: (r.fact_id, r.text) for r in rows}
    out = []
    for cluster in clusters:
        members = [by_id[i] for i in cluster.statement_ids if i in by_id]
        out.extend((a, b) for x, a in enumerate(members) for b in members[x + 1:])
    return out


def similar_pairs(rows: Sequence[Tuple[int, str, Sequence[float]]], threshold: float) -> List[Tuple[int, int, float]]:
    """Pairs of one subject with cosine ≥ threshold. rows: (number, subject key, vector); a temporary table, rolled back."""
    with get_engine().connect() as c:
        trans = c.begin()
        try:
            c.execute(text("CREATE TEMPORARY TABLE _statement_run (i int, s text, v vector) ON COMMIT DROP"))
            for start in range(0, len(rows), 500):
                c.execute(text("INSERT INTO _statement_run (i, s, v) VALUES (:i, :s, CAST(:v AS vector))"),
                          [{"i": i, "s": s, "v": _vec_literal(v)} for i, s, v in rows[start:start + 500]])
            found = c.execute(text(
                "SELECT a.i AS x, b.i AS y, 1 - (a.v <=> b.v) AS cos FROM _statement_run a JOIN _statement_run b "
                "ON a.s = b.s AND a.i < b.i AND (a.v <=> b.v) <= :d"), {"d": 1 - threshold}).all()
        finally:
            trans.rollback()
    return [(r.x, r.y, float(r.cos)) for r in found]


def apply_plan(user_id: str, plan: Dict[str, Any], vectors: Dict[Tuple[int, int], Sequence[float]]) -> Dict[str, int]:
    """Writes the plan as statements and OPEN clusters, replacing the open clusters of the previous run. No fact changes."""
    with get_engine().begin() as c:
        now = {r.id: r.mark for r in c.execute(text(
            f"SELECT m.id, {MARK} AS mark FROM memories m WHERE m.user_id = :u AND {_LIVE}"), {"u": user_id})}
        facts = {int(i): f for i, f in plan["facts"].items() if now.get(int(i)) == f["mark"]}
        c.execute(text("DELETE FROM memory_clusters WHERE user_id = :u AND status = 'open'"), {"u": user_id})
        stored: Dict[int, List[Any]] = {}
        for r in c.execute(text("SELECT id, fact_id, pos, text FROM memory_statements WHERE user_id = :u AND removed_by IS NULL "
                                "ORDER BY fact_id, pos"), {"u": user_id}):
            stored.setdefault(r.fact_id, []).append(r)
        planned: Dict[int, List[Tuple[int, str]]] = {}
        for fact_id, pos, value in plan["statements"]:
            planned.setdefault(fact_id, []).append((pos, value))
        ids: Dict[Tuple[int, int], int] = {}
        for fact_id, parts in planned.items():
            if fact_id not in facts:
                continue
            old = stored.get(fact_id, [])
            if [(r.pos, r.text) for r in old] == parts:
                ids.update({(fact_id, r.pos): r.id for r in old})
            else:
                c.execute(text("DELETE FROM memory_statements WHERE fact_id = :f"), {"f": fact_id})
                for pos, value in parts:
                    ids[fact_id, pos] = c.execute(text(
                        "INSERT INTO memory_statements (user_id, fact_id, pos, text, original, base_text) "
                        "VALUES (:u, :f, :p, :t, :t, :b) RETURNING id"),
                        {"u": user_id, "f": fact_id, "p": pos, "t": value, "b": facts[fact_id]["text"]}).scalar_one()
            for pos, _ in parts:
                if (fact_id, pos) in vectors:
                    c.execute(text("UPDATE memory_statements SET embedding = CAST(:e AS vector) WHERE id = :i"),
                              {"e": _vec_literal(vectors[fact_id, pos]), "i": ids[fact_id, pos]})
        written = 0
        for g in plan["clusters"]:
            keeper = tuple(g["keeper"])
            members = [tuple(m) for m in g["members"] if tuple(m) in ids]
            if keeper not in ids or not members:
                continue
            c.execute(text(
                "INSERT INTO memory_clusters (user_id, person_id, cat_id, related_to, topic, canonical, keeper_id, statement_ids) "
                "VALUES (:u, :p, :c, :r, :t, :canon, :k, :s)"),
                {"u": user_id, "p": g["person_id"], "c": g["cat_id"], "r": g["related_to"], "t": g["topic"],
                 "canon": g["canonical"], "k": ids[keeper], "s": [ids[keeper]] + [ids[m] for m in members]})
            written += 1
    from core.repos import pg_memory_inbox_repo
    pg_memory_inbox_repo.sync(user_id)                # the cards of the new clusters (#422)
    return {"clusters": written, "facts": len(facts), "skipped_facts": len(plan["facts"]) - len(facts)}


# ── the screen: list, accept, reject, undo ───────────────────────────────────

_FACT_COLS = ("id, fact_text, review_status, is_archived, merged_into, category, related_to, person_id, mention_count, "
              "first_mention_date, last_mention_date")


def _on_cleanup_cards(c, user_id: str) -> set:
    """Facts of a live cleanup proposal: that card decides about them first (ADR-0054)."""
    return {r[0] for r in c.execute(text(
        "SELECT unnest(fact_ids) FROM memory_cleanup_groups WHERE user_id = :u AND status = 'open'"), {"u": user_id})}


def _load(c, user_id: str, statement_ids: Sequence[int], *, lock: bool):
    """The facts of the statements and ALL statements of those facts."""
    tail = " FOR UPDATE" if lock else ""
    fact_ids = [r[0] for r in c.execute(text("SELECT DISTINCT fact_id FROM memory_statements WHERE id = ANY(:i)"),
                                        {"i": list(statement_ids)})]
    facts = {r.id: r for r in c.execute(text(
        f"SELECT {_FACT_COLS} FROM memories WHERE id = ANY(:f) AND user_id = :u ORDER BY id{tail}"),
        {"f": fact_ids, "u": user_id})}
    rows: Dict[int, List[Any]] = {}
    for r in c.execute(text("SELECT id, fact_id, pos, text, original, base_text, removed_by FROM memory_statements "
                            f"WHERE fact_id = ANY(:f) ORDER BY fact_id, pos{tail}"), {"f": fact_ids}):
        rows.setdefault(r.fact_id, []).append(r)
    return facts, rows


def _usable(fact, rows, busy: set) -> bool:
    return (fact is not None and not fact.is_archived and fact.review_status in ("confirmed", "pending")
            and fact.id not in busy and fact.fact_text == compose(rows))


@dataclass
class Changes:
    keeper: int                                  # fact id that keeps the thought
    keeper_text: str
    removed: List[int]                           # statement ids to remove
    facts: List[Dict[str, Any]]                  # {fact_id, before, after (None: hidden), status, keeper}


def _changes(cluster, facts, rows, busy: set) -> Optional[Changes]:
    by_id = {r.id: r for group in rows.values() for r in group}
    keeper = by_id.get(cluster.keeper_id)
    if keeper is None or keeper.removed_by is not None or not _usable(facts.get(keeper.fact_id), rows[keeper.fact_id], busy):
        return None
    members = [by_id[i] for i in cluster.statement_ids if i != cluster.keeper_id and i in by_id]
    members = [m for m in members if m.removed_by is None and _usable(facts.get(m.fact_id), rows[m.fact_id], busy)]
    if not members:
        return None
    removed = [m.id for m in members]
    out = []
    for fact_id in dict.fromkeys([keeper.fact_id] + [m.fact_id for m in members]):
        after = compose(rows[fact_id], removed, {keeper.id: cluster.canonical})
        out.append({"fact_id": fact_id, "before": facts[fact_id].fact_text, "after": after,
                    "status": facts[fact_id].review_status, "keeper": fact_id == keeper.fact_id})
    return Changes(keeper.fact_id, cluster.canonical, removed, out)


def live(user_id: str) -> List[Dict[str, Any]]:
    """Open clusters that can still be applied, each with what accepting would change."""
    with get_engine().connect() as c:
        return live_in(c, user_id)


def stale_ids(c, user_id: str) -> List[int]:
    """Open clusters that cannot be applied any more: their facts are archived, merged (#424) or changed since the run."""
    open_ids = [int(r.id) for r in c.execute(text("SELECT id FROM memory_clusters WHERE user_id = :u AND status = 'open' ORDER BY id"),
                                             {"u": user_id})]
    alive = {int(g["id"]) for g in live_in(c, user_id)}
    return [i for i in open_ids if i not in alive]


def live_in(c, user_id: str) -> List[Dict[str, Any]]:
    """`live` on a connection of the caller."""
    params = {"u": user_id}
    cards = cats_gate.cards_sql("k", user_id, params, conn=c)
    clusters = c.execute(text(
        "SELECT g.*, p.name AS person_name, COALESCE(p.is_self, false) AS is_self, k.name AS cat_name "
        f"FROM memory_clusters g LEFT JOIN people p ON p.id = g.person_id LEFT JOIN {cards} ON k.id = g.cat_id "
        "WHERE g.user_id = :u AND g.status = 'open' ORDER BY g.id"), params).all()
    if not clusters:
        return []
    busy = _on_cleanup_cards(c, user_id)
    facts, rows = _load(c, user_id, [i for g in clusters for i in g.statement_ids], lock=False)
    out = []
    for g in clusters:
        found = _changes(g, facts, rows, busy)
        if found is None:
            continue
        about = "Я" if g.is_self else (g.person_name or g.cat_name or g.related_to or "без субъекта")
        out.append({"id": g.id, "about": about, "is_self": g.is_self, "topic": g.topic, "canonical": g.canonical,
                    "count": len(found.facts), "changes": found.facts})
    return out


def count_open(user_id: str) -> int:
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memory_clusters WHERE user_id = :u AND status = 'open'"),
                         {"u": user_id}).scalar_one()


def accept(user_id: str, cluster_id: int) -> Dict[str, Any]:
    """The canonical statement stays in the keeper, the repeats leave the other facts. Statuses do not change.

    → {changed: n, reindex: [{id, fact, related_to, category, person_id}]} — the caller embeds those after the commit."""
    with get_engine().begin() as c:
        g = c.execute(text("SELECT * FROM memory_clusters WHERE id = :g AND user_id = :u FOR UPDATE"),
                      {"g": cluster_id, "u": user_id}).first()
        if g is None:
            raise LookupError("not_found")
        if g.status != "open":
            raise Outdated("outdated")
        facts, rows = _load(c, user_id, g.statement_ids, lock=True)
        found = _changes(g, facts, rows, _on_cleanup_cards(c, user_id))
        if found is None:
            raise Outdated("outdated")
        keeper_row = next(r for r in rows[found.keeper] if r.id == g.keeper_id)
        keeper = facts[found.keeper]
        applied = {"keeper_text": keeper_row.text, "removed": found.removed,
                   "facts": [f["fact_id"] for f in found.facts], "mentions": len(found.removed)}
        c.execute(text("UPDATE memory_statements SET text = :t WHERE id = :i"), {"t": found.keeper_text, "i": g.keeper_id})
        c.execute(text("UPDATE memory_statements SET removed_by = :g WHERE id = ANY(:i)"), {"g": g.id, "i": found.removed})
        reindex = []
        for change in found.facts:
            fact = facts[change["fact_id"]]
            if change["after"] is None:
                c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k, updated_at = now() WHERE id = :i"),
                          {"k": found.keeper, "i": fact.id})
            elif change["after"] != fact.fact_text:
                c.execute(text("UPDATE memories SET fact_text = :t, embedding = NULL, updated_at = now() WHERE id = :i"),
                          {"t": change["after"], "i": fact.id})
                reindex.append({"id": fact.id, "fact": change["after"], "related_to": fact.related_to or "",
                                "category": fact.category, "person_id": fact.person_id})
        c.execute(text("UPDATE memories SET mention_count = mention_count + :n, updated_at = now() WHERE id = :i"),
                  {"n": len(found.removed), "i": keeper.id})
        c.execute(text("UPDATE memory_clusters SET status = 'accepted', applied = CAST(:a AS jsonb), decided_at = now() "
                       "WHERE id = :g"), {"a": json.dumps(applied, ensure_ascii=False), "g": g.id})
    return {"changed": len(found.facts), "reindex": reindex}


def reject(user_id: str, cluster_id: int) -> Dict[str, Any]:
    """«Это разное»: the facts stay, the same statements are not proposed together again."""
    with get_engine().begin() as c:
        done = c.execute(text("UPDATE memory_clusters SET status = 'rejected', decided_at = now() "
                              "WHERE id = :g AND user_id = :u AND status = 'open'"), {"g": cluster_id, "u": user_id}).rowcount
    if not done:
        raise Outdated("outdated")
    return {"changed": 0, "reindex": []}


def undo(user_id: str, cluster_id: int) -> Dict[str, Any]:
    """Back to an open proposal. The removed statements return to their facts; a fact edited since keeps its new text."""
    with get_engine().begin() as c:
        g = c.execute(text("SELECT * FROM memory_clusters WHERE id = :g AND user_id = :u FOR UPDATE"),
                      {"g": cluster_id, "u": user_id}).first()
        if g is None:
            raise LookupError("not_found")
        if g.status == "open":
            raise Outdated("outdated")
        reindex: List[Dict[str, Any]] = []
        if g.status == "accepted":
            applied = g.applied or {}
            facts, rows = _load(c, user_id, g.statement_ids, lock=True)
            ours = [i for i, f in facts.items() if i in applied.get("facts", [])]
            untouched = {}
            for fact_id in ours:
                fact, now = facts[fact_id], compose(rows[fact_id])
                hidden = now is None and fact.is_archived and fact.merged_into is not None
                untouched[fact_id] = hidden or (not fact.is_archived and fact.fact_text == now)
            c.execute(text("UPDATE memory_statements SET removed_by = NULL WHERE removed_by = :g"), {"g": g.id})
            c.execute(text("UPDATE memory_statements SET text = :t WHERE id = :i"),
                      {"t": applied.get("keeper_text"), "i": g.keeper_id})
            _, rows = _load(c, user_id, g.statement_ids, lock=False)
            for fact_id in ours:
                if not untouched[fact_id]:
                    continue
                fact, value = facts[fact_id], compose(rows[fact_id])
                c.execute(text("UPDATE memories SET fact_text = :t, is_archived = false, merged_into = NULL, updated_at = now() "
                               "WHERE id = :i"), {"t": value, "i": fact_id})
                if value != fact.fact_text:
                    c.execute(text("UPDATE memories SET embedding = NULL WHERE id = :i"), {"i": fact_id})
                    reindex.append({"id": fact_id, "fact": value, "related_to": fact.related_to or "",
                                    "category": fact.category, "person_id": fact.person_id})
            keeper = next((r.fact_id for group in rows.values() for r in group if r.id == g.keeper_id), None)
            if keeper is not None:
                c.execute(text("UPDATE memories SET mention_count = GREATEST(mention_count - :n, 1) WHERE id = :i"),
                          {"n": applied.get("mentions", 0), "i": keeper})
        c.execute(text("UPDATE memory_clusters SET status = 'open', applied = NULL, decided_at = NULL WHERE id = :g"),
                  {"g": g.id})
    return {"changed": len(reindex), "reindex": reindex}
