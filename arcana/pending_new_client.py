"""Records held while the owner answers «Завести клиента?» (ADR-0083). SQLite in the data volume, and no expiry:
a held record is lost only when she says so."""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from contextlib import closing
from typing import Any, Dict, Optional

from core.data_paths import data_db_path as _data_db_path

DB_PATH = _data_db_path("pending_new_client.db")
_BUSY_SEC = 600          # a press that never finished (a restart) frees the record after this


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS held (slug TEXT PRIMARY KEY, uid INTEGER NOT NULL, "
                "value TEXT NOT NULL, ts REAL NOT NULL, busy REAL NOT NULL DEFAULT 0)")
    return con


def hold(uid: int, value: Dict[str, Any]) -> str:
    slug = secrets.token_hex(8)
    with closing(_con()) as con, con:
        con.execute("INSERT INTO held (slug, uid, value, ts) VALUES (?,?,?,?)",
                    (slug, int(uid), json.dumps(value, ensure_ascii=False), time.time()))
    return slug


def claim(slug: str, uid: int) -> Optional[Dict[str, Any]]:
    """The held record, taken for one press: a second press meanwhile gets None."""
    now = time.time()
    with closing(_con()) as con, con:
        taken = con.execute("UPDATE held SET busy=? WHERE slug=? AND uid=? AND busy<?",
                            (now, slug, int(uid), now - _BUSY_SEC)).rowcount
        if not taken:
            return None
        row = con.execute("SELECT value FROM held WHERE slug=?", (slug,)).fetchone()
    return json.loads(row[0]) if row else None


def release(slug: str) -> None:
    with closing(_con()) as con, con:
        con.execute("UPDATE held SET busy=0 WHERE slug=?", (slug,))


def drop(slug: str) -> None:
    with closing(_con()) as con, con:
        con.execute("DELETE FROM held WHERE slug=?", (slug,))
