"""core/repos/pg_memory_cleanup_repo.py — stored proposals of the memory cleanup and the owner's decisions (ADR-0054).

A proposal is live only while all its sources are still pending: a fact the owner handled one by one drops the card. Every
query is bound to the owner. A decision keeps the previous state of the rows, so it can be undone."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core.db import get_engine
from core.memory_cleanup import MARK_SQL
from core.memory_import import Subject, build_key
from core.people import owner_fact
from core.rag import _vec_literal
from core.repos import pg_fact_sources_repo, pg_memory_proposals_repo
from core.repos import pg_memory_consolidate_repo as consolidate

RESULT_SOURCE = "memory_cleanup"
# A summary card holds pending facts; a consolidation card also confirmed ones, unchanged since the model saw them.
_UNCHANGED = MARK_SQL.replace("m.", "x.") + " = g.payload->'marks'->>(x.id::text)"
_SOURCE = ("CASE WHEN g.kind = 'consolidate' THEN x.review_status IN ('confirmed', 'pending') AND x.is_current IS NOT FALSE "
           f"AND {_UNCHANGED} ELSE x.review_status = 'pending' END")
_LIVE = ("g.user_id = :u AND g.status = 'open' AND cardinality(g.fact_ids) = (SELECT count(*) FROM memories x "
         f"WHERE x.id = ANY(g.fact_ids) AND x.user_id = :u AND NOT x.is_archived AND {_SOURCE})")
# The facts of the memories row `m` that stand on a card: the review screen shows the card instead of them.
ON_A_CARD = f"m.id IN (SELECT unnest(g.fact_ids) FROM memory_cleanup_groups g WHERE {_LIVE})"


class Outdated(ValueError):
    """The sources have changed since the proposal was made (or it is already decided)."""


def covered_ids(user_id: str) -> List[int]:
    """Facts that already have a live proposal: the next run leaves them alone."""
    with get_engine().connect() as c:
        return [r[0] for r in c.execute(text(f"SELECT unnest(g.fact_ids) FROM memory_cleanup_groups g WHERE {_LIVE}"),
                                        {"u": user_id})]


def count(user_id: str) -> int:
    with get_engine().connect() as c:
        return c.execute(text(f"SELECT count(DISTINCT COALESCE(g.card_id, -g.id)) FROM memory_cleanup_groups g WHERE {_LIVE}"),
                         {"u": user_id}).scalar_one()


def save(user_id: str, proposals: Sequence[Any], model: str, *, seen: Optional[Dict[int, str]] = None) -> int:
    """Stores the proposals and marks every processed fact (`seen`: id → its state when it was read) in one transaction."""
    with get_engine().begin() as c:
        for fact_id, mark in (seen or {}).items():
            c.execute(text("UPDATE memories SET cleanup_mark = :m WHERE id = :i AND user_id = :u"),
                      {"m": mark, "i": fact_id, "u": user_id})
        for p in proposals:
            c.execute(text("DELETE FROM memory_cleanup_groups WHERE user_id = :u AND status = 'open' AND fact_ids && CAST(:i AS bigint[])"),
                      {"u": user_id, "i": p.fact_ids})
            c.execute(text(
                "INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category, subject_ok, other_name, stale, model, "
                "card_id, to_self) VALUES (:u, :i, :s, :c, :ok, :o, :st, :m, :card, :self)"),
                {"u": user_id, "i": p.fact_ids, "s": p.summary, "c": p.category, "ok": p.subject_ok,
                 "o": p.other_name or None, "st": p.stale, "m": model, "card": p.card_id or None, "self": p.to_self})
    from core.repos import pg_memory_inbox_repo
    pg_memory_inbox_repo.sync(user_id)                # the cards of the new proposals (#422)
    return len(proposals)


def live(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        groups = c.execute(text(
            "SELECT g.*, s.name AS section_name, t.name AS topic_name FROM memory_cleanup_groups g "
            "LEFT JOIN memory_sections s ON s.id = g.section_id LEFT JOIN memory_topics t ON t.id = s.topic_id "
            f"WHERE {_LIVE} ORDER BY g.card_id, g.id"), {"u": user_id}).all()
        ids = [i for g in groups for i in g.fact_ids]
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.import_sources, m.source_message_date, m.person_id, "
            "m.cat_id, m.related_to, COALESCE(p.is_self, false) AS is_self FROM memories m "
            "LEFT JOIN people p ON p.id = m.person_id WHERE m.id = ANY(:i) AND m.user_id = :u"),
            {"i": ids, "u": user_id}).all() if ids else []
        named = [i for g in groups for i in ((g.payload or {}).get("person"), (g.payload or {}).get("related"),
                                             *[p.get("person") for p in (g.payload or {}).get("parts", [])]) if i]
        wanted = [p["section_id"] for g in groups for p in (g.payload or {}).get("parts", []) if p.get("section_id")]
        sections = {i: f"{t} → {n}" for i, t, n in c.execute(text(
            "SELECT s.id, t.name, s.name FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
            "WHERE s.id = ANY(:i)"), {"i": wanted}).all()} if wanted else {}
        names = dict(c.execute(text("SELECT id, name FROM people WHERE id = ANY(:i) AND user_id = :u"),
                               {"i": named, "u": user_id}).all()) if named else {}
    facts = {r.id: r for r in rows}
    out = []
    for g in groups:
        head = facts[g.fact_ids[0]]
        data = g.payload or {}
        out.append({
            "kind": g.kind, "action": data.get("action", "keep"), "was": [w["fact"] for w in data.get("was", [])],
            "section": f"{g.topic_name} → {g.section_name}" if g.section_name else "",
            "new_section": data.get("new_section", ""), "check": data.get("check", ""), "options": [o["text"] for o in data.get("options", [])], "name": data.get("name", ""),
            "move_to": names.get(data.get("person"), ""), "related": names.get(data.get("related"), ""),
            "parts": [{"text": p["text"], "section": sections.get(p.get("section_id"), ""),
                       "to_self": bool(p.get("to_self")), "move_to": names.get(p.get("person"), ""),
                       "removed": bool(p.get("removed")), "moved": "before" in p}
                      for p in data.get("parts", [])],
            "id": g.id, "card": g.card_id or -g.id, "to_self": g.to_self, "summary": g.summary, "category": g.category, "subject_ok": g.subject_ok,
            "other": g.other_name or "", "stale": g.stale, "person_id": head.person_id, "cat_id": head.cat_id,
            "about": "я" if head.is_self else head.related_to,
            "sources": [{"id": i, "text": facts[i].fact_text, "quote": facts[i].source_quote, "category": facts[i].category,
                         "projects": list(facts[i].import_sources or []),
                         "date": facts[i].source_message_date.isoformat() if facts[i].source_message_date else None}
                        for i in g.fact_ids],
        })
    return out


def _open_group(c, user_id: str, group_id: int):
    """The group and its source rows, locked; raises when the card no longer describes the rows."""
    g = c.execute(text("SELECT * FROM memory_cleanup_groups WHERE id = :g AND user_id = :u FOR UPDATE"),
                  {"g": group_id, "u": user_id}).first()
    if g is None:
        raise LookupError("not_found")
    state = ("x.review_status = 'pending'" if g.kind != consolidate.KIND else
             "x.review_status IN ('confirmed', 'pending') AND x.is_current IS NOT FALSE")
    rows = c.execute(text(
        f"SELECT x.*, {MARK_SQL.replace('m.', 'x.')} AS mark FROM memories x WHERE x.id = ANY(:i) AND x.user_id = :u "
        f"AND NOT x.is_archived AND {state} ORDER BY x.id FOR UPDATE"), {"i": list(g.fact_ids), "u": user_id}).all()
    if g.kind == consolidate.KIND:
        rows = [r for r in rows if r.mark == g.payload["marks"].get(str(r.id))]
    if g.status != "open" or len(rows) != len(g.fact_ids):
        raise Outdated("outdated")
    return g, rows


def _snapshot(rows, retired: Sequence[int] = ()) -> str:
    """`retired`: facts sent to history by accepting, kept with the first row so that undo brings them back."""
    return json.dumps([{"id": r.id, "person_id": r.person_id, "cat_id": r.cat_id, "related_to": r.related_to,
                        "subject_id": r.subject_id, **({"retired": list(retired)} if n == 0 and retired else {})}
                       for n, r in enumerate(rows)])


def _close(c, group_id: int, status: str, result_id: Optional[int], rows, *, retired: Sequence[int] = ()) -> None:
    """`rows`: the sources as they were, for undo; None when the decision changed no fact."""
    c.execute(text("UPDATE memory_cleanup_groups SET status = :s, result_id = :r, undo_state = CAST(:b AS jsonb), "
                   "decided_at = now() WHERE id = :g"), {"s": status, "r": result_id, "b": None if rows is None else _snapshot(rows, retired), "g": group_id})


def reject(user_id: str, group_id: int) -> List[int]:
    """Rejects the proposal only: its facts stay as they were and return to the per-fact lists. They count as processed,
    so a later run does not propose the same again."""
    with get_engine().begin() as c:
        _, rows = _open_group(c, user_id, group_id)
        ids = [r.id for r in rows]
        c.execute(text(f"UPDATE memories m SET cleanup_mark = {MARK_SQL} WHERE m.id = ANY(:i)"), {"i": ids})
        _close(c, group_id, "rejected", None, None)
    return ids


def edit_part(user_id: str, group_id: int, index: int, action: str, person_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Removes, moves or restores one part of an open «split» card; → the card's parts as `live` shows them."""
    with get_engine().begin() as c:
        consolidate.edit_part(c, user_id, group_id, index, action, person_id)
    return next(g["parts"] for g in live(user_id) if g["id"] == group_id)


def reject_facts(user_id: str, group_id: int) -> List[int]:
    """Rejects the source facts themselves, the same as in the per-fact lists."""
    with get_engine().begin() as c:
        g, rows = _open_group(c, user_id, group_id)
        ids = [r.id for r in rows]
        if g.kind == consolidate.KIND:
            consolidate.reject_facts(c, user_id, g, rows)
            return ids
        c.execute(text("UPDATE memories SET review_status = 'rejected', updated_at = now() WHERE id = ANY(:i)"), {"i": ids})
        _close(c, group_id, "facts_rejected", None, rows)
    return ids


def accept(user_id: str, group_id: int, *, summary: Optional[str] = None,
           person_id: Optional[int] = None, choice: Optional[int] = None) -> Tuple[int, Optional[str]]:
    """The summary becomes a confirmed fact and the sources are hidden under it (`merged_into`). A group of one whose text
    and category do not change is confirmed in place. `person_id` moves the group to another card.

    Returns the fact id and the text to embed for a new fact (None when no fact was made): the caller embeds it outside
    the transaction and stores it with `set_vector`."""
    with get_engine().begin() as c:
        g, rows = _open_group(c, user_id, group_id)
        if g.kind == consolidate.KIND:
            return consolidate.accept(c, user_id, g, rows, summary=summary, person_id=person_id, choice=choice)
        final = (summary if summary is not None else g.summary).strip()
        if not final:
            raise ValueError("empty_text")
        pid, cat_id, name = rows[0].person_id, rows[0].cat_id, rows[0].related_to
        if person_id is None and g.to_self:
            person_id = c.execute(text("SELECT id FROM people WHERE user_id = :u AND is_self"), {"u": user_id}).scalar()
        if person_id is not None:
            card = c.execute(text("SELECT id, name FROM people WHERE id = :p AND user_id = :u AND status <> 'rejected'"),
                             {"p": person_id, "u": user_id}).first()
            if card is None:
                raise LookupError("no_such_person")
            pid, cat_id, name = card.id, None, card.name
        ids = [r.id for r in rows]
        replaced = [r.replaces_id for r in rows if r.replaces_id and r.replaces_id not in ids]
        to_embed = None
        if len(rows) == 1 and final == rows[0].fact_text and g.category == rows[0].category:
            c.execute(text("UPDATE memories SET review_status = 'confirmed', person_id = :p, cat_id = :c, related_to = :n, "
                           "updated_at = now() WHERE id = :i"), {"p": pid, "c": cat_id, "n": name, "i": ids[0]})
            result = ids[0]
        else:
            newest = max(rows, key=lambda r: (r.source_message_date or date.min, r.id))
            subject = Subject("cat", cat_id, name) if cat_id else Subject("person", pid, name)
            days = [r.source_message_date for r in rows if r.source_message_date]
            projects = list(dict.fromkeys(p for r in rows for p in (r.import_sources or [])))
            result = c.execute(text(
                "INSERT INTO memories (fact_text, key_name, category, scope, source, related_to, is_current, is_archived, "
                "user_id, person_id, cat_id, cat_block, review_status, source_quote, source_message_date, import_sources, "
                "mention_count, subject_id, locked, quote_author, source_platform, source_chat_id) VALUES (:f, :k, :cat_name, 'global', :src, :n, true, false, :u, :p, :c, :block, "
                "'confirmed', :q, :d, :proj, :mentions, :subj, :lk, :author, :platform, :chat) RETURNING id"),
                {"f": final, "k": build_key(subject, final), "cat_name": g.category, "src": RESULT_SOURCE, "n": name,
                 "u": user_id, "p": pid, "c": cat_id, "block": "unsorted" if cat_id else None, "q": newest.source_quote,
                 "d": max(days) if days else None, "proj": projects or None,
                 "mentions": sum(r.mention_count or 1 for r in rows),
                 "subj": rows[0].subject_id,
                 "lk": any(r.locked for r in rows),
                 # the author goes with the quote: without it nobody can tell whose «я» the quote is
                 "author": newest.quote_author, "platform": newest.source_platform, "chat": newest.source_chat_id}).scalar_one()      # the owner's lock on any source stays on the summary (#423)      # a person or a cat on the row wins (trigger)
            to_embed = owner_fact(final, name, pid)
            pg_fact_sources_repo.copy_in(c, user_id, ids, result)                  # the summary has every source of its facts (#422)
            c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k, person_id = :p, cat_id = :c, "
                           "related_to = :n, updated_at = now() WHERE id = ANY(:i)"),
                      {"k": result, "p": pid, "c": cat_id, "n": name, "i": ids})
        retired = c.execute(text(
            "UPDATE memories SET is_current = false, valid_to = CURRENT_DATE, updated_at = now() WHERE id = ANY(:i) "
            "AND user_id = :u AND is_current RETURNING id"), {"i": replaced, "u": user_id}).scalars().all() if replaced else []
        if retired and result != ids[0]:
            c.execute(text("UPDATE memories SET replaces_id = :o WHERE id = :i"), {"o": retired[0], "i": result})
            pg_memory_proposals_repo.inherit_lock(c, user_id, [result], fresh=True)         # replacing a locked fact: locked too (#423)
        _close(c, group_id, "accepted", result, rows, retired=retired)
    return int(result), to_embed


def set_vector(user_id: str, fact_id: int, vector: Sequence[float]) -> None:
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i AND user_id = :u"),
                  {"e": _vec_literal(vector), "i": fact_id, "u": user_id})


def undo(user_id: str, group_id: int) -> List[int]:
    """Back to pending, as before the decision; the summary fact made by accepting is removed. A rejected proposal is
    only reopened: it changed no fact, and whatever the owner did with them since then stays."""
    with get_engine().begin() as c:
        g = c.execute(text("SELECT * FROM memory_cleanup_groups WHERE id = :g AND user_id = :u FOR UPDATE"),
                      {"g": group_id, "u": user_id}).first()
        if g is None:
            raise LookupError("not_found")
        if g.status == "open" or (g.status != "rejected" and not g.undo_state):
            raise Outdated("outdated")
        if g.kind == consolidate.KIND:
            if g.undo_state:
                consolidate.undo(c, user_id, g)
            else:
                c.execute(text("UPDATE memory_cleanup_groups SET status = 'open', decided_at = NULL WHERE id = :g"),
                          {"g": group_id})
            return list(g.fact_ids)
        for r in g.undo_state or []:
            if r.get("retired"):
                c.execute(text("UPDATE memories SET is_current = true, valid_to = NULL WHERE id = ANY(:i) AND user_id = :u"),
                          {"i": r["retired"], "u": user_id})
            c.execute(text(
                "UPDATE memories SET review_status = 'pending', is_archived = false, merged_into = NULL, person_id = :p, "
                "cat_id = :c, related_to = :n, updated_at = now() WHERE id = :i AND user_id = :u"),
                {"p": r["person_id"], "c": r["cat_id"], "n": r["related_to"], "i": r["id"], "u": user_id})
            # a subject with neither a person nor a cat: the trigger of the update above cleared it
            if r["person_id"] is None and r["cat_id"] is None and r.get("subject_id"):
                c.execute(text("UPDATE memories SET subject_id = :s WHERE id = :i AND user_id = :u"),
                          {"s": r["subject_id"], "i": r["id"], "u": user_id})
        if g.result_id and g.result_id not in g.fact_ids:
            c.execute(text("DELETE FROM memories WHERE id = :i AND user_id = :u AND source = :s"),
                      {"i": g.result_id, "u": user_id, "s": RESULT_SOURCE})
        c.execute(text("UPDATE memory_cleanup_groups SET status = 'open', result_id = NULL, undo_state = NULL, "
                       "decided_at = NULL WHERE id = :g"), {"g": group_id})
    return list(g.fact_ids)
