"""core/repos/pg_memory_import_repo.py — review of imported facts (`source` in `memory_import.SOURCES`, ADR-0053).

A group is a source project or a subject (a person, the owner card included, or a cat). Every query is bound to the owner
and to imported rows: the review screen cannot touch anything else. A fact that stands on a cleanup card (ADR-0054) is
left out of the groups: it is decided on the card."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

from core import cats_gate
from core.db import get_engine
from core.memory_import import SOURCES, Subject, build_key
from core.people import owner_fact
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos.pg_memory_proposals_repo import retire_replaced, revive_replaced

_MINE = "m.user_id = :u AND m.source = ANY(:s) AND NOT m.is_archived"
_NO_PROJECT = "—"
_CHATS = "ChatGPT"          # every chat of the export is a «project» of its own; the screen shows them as one group
_CHAT_PREFIX = "chatgpt:%"
STATUS_OF = {"approve": "confirmed", "reject": "rejected", "reset": "pending"}


def _where(project: Optional[str], person_id: Optional[int], cat_id: Optional[int], params: dict,
           section_id: Optional[int] = None) -> str:
    cond = ""
    if section_id is not None:
        params["section"] = section_id
        cond += " AND m.section_id = :section"
    if project == _CHATS:
        params["chat"] = _CHAT_PREFIX
        cond += " AND EXISTS (SELECT 1 FROM unnest(m.import_sources) AS x WHERE x LIKE :chat)"
    elif project is not None:
        params["project"] = project
        cond += " AND CAST(:project AS text) = ANY(COALESCE(NULLIF(m.import_sources, '{}'), ARRAY['—']))"
    if person_id is not None:
        params["person"] = person_id
        cond += " AND m.person_id = :person"
    if cat_id is not None:
        params["cat"] = cat_id
        cond += " AND m.cat_id = :cat"
    return cond


def groups(user_id: str) -> Dict[str, Any]:
    """Pending counts. A fact of several projects is counted in each, so the project counts may exceed `pending`."""
    params = {"u": user_id, "s": list(SOURCES)}
    pending = f"{_MINE} AND m.review_status = 'pending' AND NOT ({cleanup.ON_A_CARD})"
    cards = cats_gate.cards_sql("ct", user_id, params)
    with get_engine().connect() as c:
        total = c.execute(text(f"SELECT count(*) FROM memories m WHERE {pending}"), params).scalar_one()
        projects = c.execute(text(
            f"SELECT CASE WHEN p LIKE :chat THEN '{_CHATS}' ELSE p END AS project, count(DISTINCT m.id) AS n FROM memories m "
            f"CROSS JOIN LATERAL unnest(COALESCE(NULLIF(m.import_sources, '{{}}'), ARRAY['{_NO_PROJECT}'])) AS p "
            f"WHERE {pending} GROUP BY 1 ORDER BY n DESC, 1"), {**params, "chat": _CHAT_PREFIX}).all()
        subjects = c.execute(text(
            "SELECT m.person_id, m.cat_id, COALESCE(pp.name, ct.name, '') AS name, COALESCE(pp.is_self, false) AS is_self, "
            f"count(*) AS n FROM memories m LEFT JOIN people pp ON pp.id = m.person_id LEFT JOIN {cards} ON ct.id = m.cat_id "
            f"WHERE {pending} GROUP BY 1, 2, 3, 4 ORDER BY is_self DESC, n DESC, name"), params).all()
        # pending facts that already have a section (placed in a batch): by subject → section, «Принять раздел» confirms them
        sections = c.execute(text(
            "SELECT m.person_id, m.cat_id, COALESCE(pp.name, ct.name, '') AS name, COALESCE(pp.is_self, false) AS is_self, "
            "m.section_id, t.name || ' → ' || s.name AS section, array_agg(m.id ORDER BY m.id) AS ids FROM memories m "
            "JOIN memory_sections s ON s.id = m.section_id JOIN memory_topics t ON t.id = s.topic_id "
            f"LEFT JOIN people pp ON pp.id = m.person_id LEFT JOIN {cards} ON ct.id = m.cat_id "
            f"WHERE {pending} GROUP BY 1, 2, 3, 4, 5, 6, t.sort, s.sort ORDER BY is_self DESC, name, t.sort, s.sort"), params).all()
    return {
        "pending": int(total),
        "cards": cleanup.count(user_id),
        "sections": [{"person_id": r.person_id, "cat_id": r.cat_id, "name": r.name, "is_self": bool(r.is_self),
                      "section_id": r.section_id, "section": r.section, "ids": list(r.ids), "pending": len(r.ids)}
                     for r in sections],
        "projects": [{"project": r.project, "pending": int(r.n)} for r in projects],
        "subjects": [{"person_id": r.person_id, "cat_id": r.cat_id, "name": r.name, "is_self": bool(r.is_self),
                      "pending": int(r.n)} for r in subjects],
    }


def facts(user_id: str, *, project: Optional[str] = None, person_id: Optional[int] = None,
          cat_id: Optional[int] = None, section_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Pending facts of a group, in the order of import."""
    params: dict = {"u": user_id, "s": list(SOURCES)}
    cond = _where(project, person_id, cat_id, params, section_id)
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.related_to, m.import_sources, m.source_message_date, "
            "o.id AS similar_id, o.fact_text AS similar_text, "
            "COALESCE(pp.is_self, false) AS is_self FROM memories m LEFT JOIN people pp ON pp.id = m.person_id "
            "LEFT JOIN memories o ON o.id = m.similar_to AND NOT o.is_archived AND o.review_status <> 'rejected' "
            f"WHERE {_MINE} AND m.review_status = 'pending' AND NOT ({cleanup.ON_A_CARD}){cond} ORDER BY m.id"), params).all()
    return [{"id": r.id, "text": r.fact_text, "quote": r.source_quote, "category": r.category,
             "about": "я" if r.is_self else r.related_to, "projects": list(r.import_sources or []),
             "date": r.source_message_date.isoformat() if r.source_message_date else None,
             "similar": {"id": r.similar_id, "text": r.similar_text} if r.similar_id else None} for r in rows]


def review(user_id: str, action: str, *, ids: Optional[Sequence[int]] = None, project: Optional[str] = None,
           person_id: Optional[int] = None, cat_id: Optional[int] = None) -> List[int]:
    """approve / reject touch pending rows only; reset returns the given ids to pending (undo). Returns the changed ids.
    Without `ids` and without a group nothing is changed."""
    status = STATUS_OF[action]
    params: dict = {"u": user_id, "s": list(SOURCES), "st": status}
    cond = _where(project, person_id, cat_id, params)
    if ids is not None:
        params["ids"] = list(ids)
        cond += " AND m.id = ANY(:ids)"
    if not cond or (action == "reset" and ids is None):
        return []
    cond += " AND m.review_status <> 'pending'" if action == "reset" else " AND m.review_status = 'pending'"
    if ids is None:
        cond += f" AND NOT ({cleanup.ON_A_CARD})"      # a whole group never decides what is waiting on a card
    with get_engine().begin() as c:
        was_confirmed: List[int] = []
        if action == "reset":                       # taking an approval back: what it sent to history comes back (#422, 4a)
            was_confirmed = [int(r.id) for r in c.execute(text(
                f"SELECT m.id FROM memories m WHERE {_MINE}{cond} AND m.review_status = 'confirmed' FOR UPDATE"), params)]
        rows = c.execute(text(
            f"UPDATE memories m SET review_status = :st, updated_at = now() WHERE {_MINE}{cond} RETURNING m.id"),
            params).all()
        if status == "confirmed":
            retire_replaced(c, user_id, [int(r.id) for r in rows])
        for fact_id in was_confirmed:
            revive_replaced(c, user_id, fact_id)
    return sorted(int(r.id) for r in rows)


def bound_facts(user_id: str) -> List[Any]:
    """Pending imported facts that stand on somebody else's card: id, person_id, fact_text, source_quote."""
    with get_engine().connect() as c:
        return c.execute(text(
            "SELECT m.id, m.person_id, m.fact_text, m.source_quote FROM memories m JOIN people p ON p.id = m.person_id "
            f"WHERE {_MINE} AND m.review_status = 'pending' AND NOT p.is_self ORDER BY m.id"),
            {"u": user_id, "s": list(SOURCES)}).all()


def rebind(user_id: str, fact_id: int, person_id: int) -> Optional[str]:
    """Moves a pending fact to another card; it stays pending. → the text to embed (the name is part of it), None when
    nothing moved: not a pending import, no such card, or that card already has the same fact."""
    with get_engine().begin() as c:
        row = c.execute(text(
            f"SELECT m.id, m.fact_text FROM memories m WHERE m.id = :i AND {_MINE} AND m.review_status = 'pending' "
            "FOR UPDATE"), {"i": fact_id, "u": user_id, "s": list(SOURCES)}).first()
        card = c.execute(text("SELECT id, name FROM people WHERE id = :p AND user_id = :u AND status <> 'rejected'"),
                         {"p": person_id, "u": user_id}).first()
        if row is None or card is None:
            return None
        key = build_key(Subject("person", card.id, card.name), row.fact_text)
        if c.execute(text("SELECT 1 FROM memories WHERE user_id = :u AND key_name = :k AND NOT is_archived AND id <> :i"),
                     {"u": user_id, "k": key, "i": fact_id}).first():
            return None
        c.execute(text("UPDATE memories SET person_id = :p, related_to = :n, key_name = :k, embedding = NULL, "
                       "updated_at = now() WHERE id = :i"), {"p": card.id, "n": card.name, "k": key, "i": fact_id})
        c.execute(text("UPDATE memories SET person_id = :p WHERE merged_into = :i"), {"p": card.id, "i": fact_id})
    return owner_fact(row.fact_text, card.name, card.id)
