"""Which work a saved reading or ritual closed or made (practice_writes, kinds `session_work` and `ritual_work`), so
that «Вернуть» of the record can take that back too."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text as sql

from arcana.repos import pg_practice_journal as journal

_KINDS = {"sessions": "session_work", "rituals": "ritual_work"}


def note_in(conn, table: str, record_ids: list, work_id: int, user_id: str, done_write: int = 0) -> None:
    """`done_write`: the journal id of the «done» that closed an open work; 0: the work was made for the records."""
    ids = [int(i) for i in record_ids]
    after = {"work": work_id, "created": not done_write}
    if done_write:
        state = journal.row(conn, "works", work_id, user_id) or {}
        state.pop("updated_at", None)
        after.update(done=done_write, records=ids, state=state)
    journal.note(conn, user_id, _KINDS[table], ids[0], after)


def closed_in(conn, table: str, record_id: int, user_id: str) -> Optional[int]:
    """The «done» to take back once the record is removed: the one of its own send, when no record of that send is left and
    the work reads as that «done» left it. Records of earlier cycles of a repeating work do not hold it."""
    return conn.execute(sql(
        "SELECT CAST(p.after->>'done' AS bigint) FROM practice_writes p "
        "JOIN works w ON w.user_id = p.user_id AND w.id = CAST(p.after->>'work' AS bigint) "
        "WHERE p.user_id = :u AND p.kind = :k AND p.after->'records' @> to_jsonb(CAST(:i AS bigint)) "
        "AND to_jsonb(w) - 'updated_at' = p.after->'state' "
        "AND NOT EXISTS (SELECT 1 FROM {t} o WHERE o.user_id = p.user_id AND NOT o.archived "
        "                AND p.after->'records' @> to_jsonb(CAST(o.id AS bigint)))".format(t=journal._t(table))),
        {"i": record_id, "u": user_id, "k": _KINDS[table]}).scalar()
