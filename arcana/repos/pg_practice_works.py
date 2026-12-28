"""Which work a saved reading or ritual closed or made (practice_writes, kinds `session_work` and `ritual_work`), so
that «Вернуть» of the record can take that back too."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text as sql

from arcana.repos import pg_practice_journal as journal

_KINDS = {"sessions": "session_work", "rituals": "ritual_work"}


def note_in(conn, table: str, record_id: int, work_id: int, user_id: str, done_write: int = 0) -> None:
    """`done_write`: the journal id of the «done» that closed an open work; 0: the work was made for the record."""
    after = {"work": work_id, "created": not done_write}
    if done_write:
        work = journal.row(conn, "works", work_id, user_id) or {}
        after.update(done=done_write, at=work.get("updated_at"))
    journal.note(conn, user_id, _KINDS[table], record_id, after)


def closed_in(conn, table: str, record_id: int, user_id: str) -> Optional[int]:
    """The «done» to take back once the record is removed: it closed the record's work, no live record holds that work,
    and nobody has touched the work since."""
    return conn.execute(sql(
        "SELECT CAST(p.after->>'done' AS bigint) FROM {t} r "
        "JOIN practice_writes p ON p.user_id = r.user_id AND p.kind = :k "
        "                      AND p.after->>'work' = CAST(r.work_id AS text) "
        "JOIN works w ON w.id = r.work_id AND w.user_id = r.user_id "
        "WHERE r.id = :i AND r.user_id = :u AND p.after->>'done' IS NOT NULL "
        "AND to_jsonb(w)->>'updated_at' IS NOT DISTINCT FROM p.after->>'at' "
        "AND NOT EXISTS (SELECT 1 FROM {t} o WHERE o.user_id = r.user_id AND o.work_id = r.work_id AND NOT o.archived) "
        "ORDER BY p.id DESC LIMIT 1".format(t=journal._t(table))),
        {"i": record_id, "u": user_id, "k": _KINDS[table]}).scalar()
