"""core/repos/pg_fact_sources_repo.py — sources of facts (`fact_sources`, ADR-0058 section 5, #422).

One fact, many sources: a repeat of a fact adds a source instead of rewriting the quote. Every function takes the connection of the
caller's transaction (`*_in`) or opens its own. A handler never calls this. Texts of quotes are never logged."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

from core.db import get_engine

_FIELDS = ("platform", "chat_id", "message_date", "quote", "quote_author", "import_batch")


def _clean(**src: Any) -> Dict[str, Any]:
    out = {k: src.get(k) for k in _FIELDS}
    out["quote"] = (out["quote"] or "").strip() or None
    out["quote_author"] = (out["quote_author"] or "").strip() or None
    out["platform"] = (out["platform"] or "").strip() or None
    out["import_batch"] = (out["import_batch"] or "").strip() or None
    return out


def add_in(c, user_id: str, fact_id: int, **src: Any) -> Optional[int]:
    """One more source of the fact. Nothing to say (no field set) or the same source already there → None."""
    row = _clean(**src)
    if not any(v is not None for v in row.values()):
        return None
    same = c.execute(text(
        "SELECT id FROM fact_sources WHERE fact_id = :f AND quote IS NOT DISTINCT FROM :quote "
        "AND chat_id IS NOT DISTINCT FROM :chat_id AND message_date IS NOT DISTINCT FROM :message_date "
        "AND import_batch IS NOT DISTINCT FROM :import_batch LIMIT 1"),
        {"f": fact_id, "quote": row["quote"], "chat_id": row["chat_id"], "message_date": row["message_date"],
         "import_batch": row["import_batch"]}).first()
    if same:
        return None
    return int(c.execute(text(
        "INSERT INTO fact_sources (fact_id, user_id, platform, chat_id, message_date, quote, quote_author, import_batch) "
        "VALUES (:f, :u, :platform, :chat_id, :message_date, :quote, :quote_author, :import_batch) RETURNING id"),
        {"f": fact_id, "u": user_id, **row}).scalar_one())


def delete_in(c, fact_id: int) -> int:
    """Every source row of one fact (the erase of a fact: the quote must go with its text). → rows deleted."""
    return int(c.execute(text("DELETE FROM fact_sources WHERE fact_id = :f"), {"f": fact_id}).rowcount or 0)


def add(user_id: str, fact_id: int, **src: Any) -> Optional[int]:
    with get_engine().begin() as c:
        return add_in(c, user_id, fact_id, **src)


def add_from_columns_in(c, user_id: str, fact_id: int, *, quote: Optional[str], provenance: Optional[dict],
                        batch: Optional[str] = None) -> Optional[int]:
    """The source a write path knows: the quote and the `provenance` dict of the old columns (`source_chat_id`, …)."""
    p = provenance or {}
    return add_in(c, user_id, fact_id, platform=p.get("source_platform"), chat_id=p.get("source_chat_id"),
                  message_date=p.get("source_message_date"), quote=quote, quote_author=p.get("quote_author"),
                  import_batch=batch)


def add_import_in(c, user_id: str, fact_id: int, *, quote: Optional[str], message_date: Optional[date],
                  projects: Sequence[str]) -> int:
    """An imported fact: the quote and the day go with the first project, every other project is a source of its own. → rows added."""
    projects = list(dict.fromkeys(projects or []))
    n = 1 if add_in(c, user_id, fact_id, quote=quote, message_date=message_date,
                    import_batch=projects[0] if projects else None) is not None else 0
    return n + sum(1 for p in projects[1:] if add_in(c, user_id, fact_id, import_batch=p) is not None)


def copy_in(c, user_id: str, from_ids: Sequence[int], to_id: int) -> int:
    """The sources of the facts a new fact is made of (a summary, a merge) become sources of the new one. → rows added."""
    if not from_ids:
        return 0
    rows = c.execute(text(
        "SELECT platform, chat_id, message_date, quote, quote_author, import_batch FROM fact_sources "
        "WHERE fact_id = ANY(:i) AND user_id = :u ORDER BY id"), {"i": [int(i) for i in from_ids], "u": user_id}).all()
    return sum(1 for r in rows if add_in(c, user_id, to_id, **r._mapping) is not None)


def of(user_id: str, fact_id: int) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT id, platform, chat_id, message_date, quote, quote_author, import_batch FROM fact_sources "
            "WHERE fact_id = :f AND user_id = :u ORDER BY message_date NULLS LAST, id"), {"f": fact_id, "u": user_id}).all()
    return [dict(r._mapping) for r in rows]


def stats(user_id: str, fact_ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """Mentions and the first / last day for every fact that has sources: {fact_id: {count, first, last}}. A fact without a source
    is not in the answer (the old columns still say 1 mention)."""
    if not fact_ids:
        return {}
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT fact_id, count(*) AS n, min(message_date) AS first, max(message_date) AS last FROM fact_sources "
            "WHERE fact_id = ANY(:i) AND user_id = :u GROUP BY fact_id"), {"i": [int(i) for i in fact_ids], "u": user_id}).all()
    return {int(r.fact_id): {"count": int(r.n), "first": r.first, "last": r.last} for r in rows}


def projects_of(user_id: str, fact_ids: Sequence[int]) -> Dict[int, List[str]]:
    """The import batches (source projects) of facts: {fact_id: [batch, …]} in the order they were added."""
    if not fact_ids:
        return {}
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT fact_id, import_batch FROM fact_sources WHERE fact_id = ANY(:i) AND user_id = :u "
            "AND import_batch IS NOT NULL ORDER BY id"), {"i": [int(i) for i in fact_ids], "u": user_id}).all()
    out: Dict[int, List[str]] = {}
    for r in rows:
        if r.import_batch not in out.setdefault(int(r.fact_id), []):
            out[int(r.fact_id)].append(r.import_batch)
    return out


def day(value: Optional[date]) -> Optional[str]:
    return value.isoformat() if value else None
