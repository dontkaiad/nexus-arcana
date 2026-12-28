"""The journal of the actions of the practice (table practice_writes, ADR-0083): what a write made or changed, so that
«Вернуть» can take it back. The owner is part of every query.

An added row is kept as {"row": …}; a change as {"was": …, "now": …} of the changed columns only. Taking back is refused
when the row no longer holds what was written: somebody has edited it since.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from sqlalchemy import text as sql

from core.db import get_engine
from core.owner import require_owner

UNDO_DAYS = 7
UNDONE, ALREADY_UNDONE, NOT_FOUND, EXPIRED, CHANGED = "undone", "already_undone", "not_found", "expired", "changed"
_TABLES = frozenset({"works", "arcana_inventory", "nexus_lists", "clients", "sessions", "rituals"})


def _t(table: str) -> str:
    if table not in _TABLES:                                    # the name goes into SQL
        raise ValueError(table)
    return table


def _c(column: str) -> str:
    if not column.isidentifier():
        raise ValueError(column)
    return column


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


# ── inside a transaction of the caller ───────────────────────────────────────

def lock(conn, user_id: str, what: str) -> None:
    """Two presses at once must not make two rows."""
    conn.execute(sql("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": what + ":" + user_id})


def row(conn, table: str, row_id: int, user_id: str, *, for_update: bool = False) -> Optional[Dict[str, Any]]:
    q = "SELECT to_jsonb(t) FROM %s t WHERE t.id = :i AND t.user_id = :u" % _t(table)
    return conn.execute(sql(q + (" FOR UPDATE" if for_update else "")), {"i": row_id, "u": user_id}).scalar()


def twin(conn, table: str, row_id: int, columns: Iterable[str], extra: str = "") -> Optional[int]:
    """Another row of the same owner with the same values in `columns` as the just inserted one."""
    cols = [_c(c) for c in columns]
    q = ("SELECT o.id FROM {t} o, {t} n WHERE n.id = :i AND o.id <> n.id AND o.user_id = n.user_id "
         "AND ROW({o}) IS NOT DISTINCT FROM ROW({n}) {extra} ORDER BY o.id LIMIT 1").format(
             t=_t(table), o=", ".join("o." + c for c in cols), n=", ".join("n." + c for c in cols), extra=extra)
    return conn.execute(sql(q), {"i": row_id}).scalar()


def note(conn, user_id: str, kind: str, row_id: int, after: Dict[str, Any]) -> int:
    return int(conn.execute(sql(
        "INSERT INTO practice_writes (user_id, kind, row_id, after) VALUES (:u, :k, :r, CAST(:a AS jsonb)) RETURNING id"),
        {"u": require_owner(user_id), "k": kind, "r": row_id, "a": _json(after)}).scalar_one())


def changed_in(conn, user_id: str, kind: str, table: str, row_id: int, before: Dict[str, Any], columns: Iterable[str],
               extra: Optional[Dict[str, Any]] = None, guard: Iterable[str] = ()) -> int:
    """`changed` inside the caller's transaction."""
    now = row(conn, table, row_id, require_owner(user_id))
    if now is None:
        return 0
    moved = [c for c in columns if before.get(c) != now.get(c)]
    if not moved and not extra:
        return 0
    after = {"was": {c: before.get(c) for c in moved}, "now": {c: now.get(c) for c in (*moved, *guard)}, **(extra or {})}
    return note(conn, user_id, kind, row_id, after)


def added(conn, user_id: str, kind: str, table: str, row_id: int) -> int:
    return note(conn, user_id, kind, row_id, {"row": row(conn, table, row_id, user_id)})


# ── whole operations ─────────────────────────────────────────────────────────

def _snapshot(table: str, row_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    if not str(row_id).isdigit() or not user_id:
        return None
    with get_engine().connect() as conn:
        return row(conn, table, int(row_id), user_id)


def _changed(user_id: str, kind: str, table: str, row_id: str, before: Dict[str, Any], columns: Iterable[str],
             extra: Optional[Dict[str, Any]], guard: Iterable[str] = ()) -> int:
    with get_engine().begin() as conn:
        return changed_in(conn, user_id, kind, table, int(row_id), before, columns, extra, guard)


def _claim(conn, write_id: int, user_id: str, kind: str):
    """(refusal, row_id, after); the journal row is held until the end of the transaction."""
    found = conn.execute(sql(
        "SELECT row_id, after, undone_at IS NOT NULL AS undone, created_at < now() - make_interval(days => :d) AS old "
        "FROM practice_writes WHERE id = :i AND user_id = :u AND kind = :k FOR UPDATE"),
        {"i": write_id, "u": user_id, "k": kind, "d": UNDO_DAYS}).fetchone()
    if found is None:
        return NOT_FOUND, 0, {}
    if found.undone:
        return ALREADY_UNDONE, found.row_id, found.after
    if found.old:
        return EXPIRED, found.row_id, {}
    return "", found.row_id, found.after


def _close(conn, write_id: int, user_id: str) -> None:
    conn.execute(sql("UPDATE practice_writes SET undone_at = now() WHERE id = :i AND user_id = :u"),
                 {"i": write_id, "u": user_id})


def _undo_change(write_id: int, user_id: str, kind: str, table: str) -> Tuple[str, int, Dict[str, Any]]:
    with get_engine().begin() as conn:
        refusal, row_id, after = _claim(conn, write_id, require_owner(user_id), kind)
        if refusal:
            return refusal, row_id, after
        same = conn.execute(sql(
            "SELECT to_jsonb(t) @> CAST(:n AS jsonb) FROM %s t WHERE t.id = :i AND t.user_id = :u FOR UPDATE" % _t(table)),
            {"n": _json(after.get("now") or {}), "i": row_id, "u": user_id}).scalar()
        if not same:                                                        # edited since, or gone
            return CHANGED, row_id, after
        was = after.get("was") or {}
        if was:
            pairs = ", ".join("{0} = r.{0}".format(_c(c)) for c in was)
            conn.execute(sql("UPDATE {t} SET {p} FROM jsonb_populate_record(NULL::{t}, CAST(:w AS jsonb)) r "
                             "WHERE {t}.id = :i".format(t=_t(table), p=pairs)), {"w": _json(was), "i": row_id})
        _close(conn, write_id, user_id)
    return UNDONE, row_id, after


def _undo_add(write_id: int, user_id: str, kind: str, table: str, remove: Callable[[Any, int, str], None],
              ignore: Iterable[str]) -> Tuple[str, int, Dict[str, Any]]:
    with get_engine().begin() as conn:
        refusal, row_id, after = _claim(conn, write_id, require_owner(user_id), kind)
        if refusal:
            return refusal, row_id, after
        current = row(conn, table, row_id, user_id, for_update=True)
        if current is not None:
            written = after.get("row") or {}
            skip = set(ignore)
            if any(current.get(k) != v for k, v in written.items() if k not in skip):
                return CHANGED, row_id, after
            remove(conn, row_id, user_id)
        _close(conn, write_id, user_id)
    return UNDONE, row_id, after


def _kind_of(write_id: int, user_id: str) -> str:
    if not user_id:
        return ""
    with get_engine().connect() as conn:
        return conn.execute(sql("SELECT kind FROM practice_writes WHERE id = :i AND user_id = :u"),
                            {"i": write_id, "u": user_id}).scalar() or ""


async def kind_of(write_id: int, user_id: str) -> str:
    """Which action wrote it; "" for somebody else's or none."""
    return await asyncio.to_thread(_kind_of, write_id, user_id)


async def snapshot(table: str, row_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """The owner's row as it is, for `changed` after the write; None: not there or not theirs."""
    return await asyncio.to_thread(_snapshot, table, row_id, user_id)


async def changed(user_id: str, kind: str, table: str, row_id: str, before: Dict[str, Any], columns: Iterable[str],
                  extra: Optional[Dict[str, Any]] = None, guard: Iterable[str] = ()) -> int:
    """Journal what differs from `before`. 0: nothing did. «Вернуть» is refused when a changed or a `guard` column
    no longer holds what it held after the write."""
    return await asyncio.to_thread(_changed, user_id, kind, table, row_id, before, tuple(columns), extra, tuple(guard))


async def undo_change(write_id: int, user_id: str, kind: str, table: str) -> Tuple[str, int, Dict[str, Any]]:
    return await asyncio.to_thread(_undo_change, write_id, user_id, kind, table)


async def undo_add(write_id: int, user_id: str, kind: str, table: str, remove: Callable[[Any, int, str], None],
                   ignore: Iterable[str] = ()) -> Tuple[str, int, Dict[str, Any]]:
    return await asyncio.to_thread(_undo_add, write_id, user_id, kind, table, remove, tuple(ignore))
