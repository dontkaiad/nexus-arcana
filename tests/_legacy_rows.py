"""tests/_legacy_rows.py — writes a row the guard refuses (#421, step 4): a test of the READ side needs a live row with a reserved
key or category, to prove that the agents and the Mini App still do not show it. The guard trigger is switched off for one
transaction, the statement runs, the trigger is switched on again before the commit. Only tests use this."""
from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import text


@contextmanager
def guard_off(conn):
    conn.execute(text("ALTER TABLE memories DISABLE TRIGGER memories_reserved_guard"))
    try:
        yield conn
    finally:
        conn.execute(text("ALTER TABLE memories ENABLE TRIGGER memories_reserved_guard"))
