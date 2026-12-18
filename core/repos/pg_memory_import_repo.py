"""core/repos/pg_memory_import_repo.py — review of imported facts (`source` in `memory_import.SOURCES`, ADR-0053).

A group is a source project or a subject (a person, the owner card included, or a cat). Every query is bound to the owner
and to imported rows: the review screen cannot touch anything else. A fact that stands on a cleanup card (ADR-0054) is
left out of the groups: it is decided on the card."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

from core.db import get_engine
from core.memory_import import SOURCES
from core.repos import pg_memory_cleanup_repo as cleanup

_MINE = "m.user_id = :u AND m.source = ANY(:s) AND NOT m.is_archived"
_NO_PROJECT = "—"
_CHATS = "ChatGPT"          # every chat of the export is a «project» of its own; the screen shows them as one group
_CHAT_PREFIX = "chatgpt:%"
STATUS_OF = {"approve": "confirmed", "reject": "rejected", "reset": "pending"}


def _where(project: Optional[str], person_id: Optional[int], cat_id: Optional[int], params: dict) -> str:
    cond = ""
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
    with get_engine().connect() as c:
        total = c.execute(text(f"SELECT count(*) FROM memories m WHERE {pending}"), params).scalar_one()
        projects = c.execute(text(
            f"SELECT CASE WHEN p LIKE :chat THEN '{_CHATS}' ELSE p END AS project, count(DISTINCT m.id) AS n FROM memories m "
            f"CROSS JOIN LATERAL unnest(COALESCE(NULLIF(m.import_sources, '{{}}'), ARRAY['{_NO_PROJECT}'])) AS p "
            f"WHERE {pending} GROUP BY 1 ORDER BY n DESC, 1"), {**params, "chat": _CHAT_PREFIX}).all()
        subjects = c.execute(text(
            "SELECT m.person_id, m.cat_id, COALESCE(pp.name, ct.name, '') AS name, COALESCE(pp.is_self, false) AS is_self, "
            "count(*) AS n FROM memories m LEFT JOIN people pp ON pp.id = m.person_id LEFT JOIN cats ct ON ct.id = m.cat_id "
            f"WHERE {pending} GROUP BY 1, 2, 3, 4 ORDER BY is_self DESC, n DESC, name"), params).all()
    return {
        "pending": int(total),
        "cards": cleanup.count(user_id),
        "projects": [{"project": r.project, "pending": int(r.n)} for r in projects],
        "subjects": [{"person_id": r.person_id, "cat_id": r.cat_id, "name": r.name, "is_self": bool(r.is_self),
                      "pending": int(r.n)} for r in subjects],
    }


def facts(user_id: str, *, project: Optional[str] = None, person_id: Optional[int] = None,
          cat_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Pending facts of a group, in the order of import."""
    params: dict = {"u": user_id, "s": list(SOURCES)}
    cond = _where(project, person_id, cat_id, params)
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.source_quote, m.category, m.related_to, m.import_sources, m.source_message_date, "
            "COALESCE(pp.is_self, false) AS is_self FROM memories m LEFT JOIN people pp ON pp.id = m.person_id "
            f"WHERE {_MINE} AND m.review_status = 'pending' AND NOT ({cleanup.ON_A_CARD}){cond} ORDER BY m.id"), params).all()
    return [{"id": r.id, "text": r.fact_text, "quote": r.source_quote, "category": r.category,
             "about": "я" if r.is_self else r.related_to, "projects": list(r.import_sources or []),
             "date": r.source_message_date.isoformat() if r.source_message_date else None} for r in rows]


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
        rows = c.execute(text(
            f"UPDATE memories m SET review_status = :st, updated_at = now() WHERE {_MINE}{cond} RETURNING m.id"),
            params).all()
    return sorted(int(r.id) for r in rows)
