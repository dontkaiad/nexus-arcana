"""core/desk_push.py — notifications of the owner's browser on the computer (web push, ADR-0082).

Who is subscribed, the key the server signs with, and the sending itself. When to ring and when to fall back to Telegram is
decided by `core/follow_up.py`. State is SQLite in `data/` (the web app and the Nexus bot are one process). The key pair is
made here on the first use, so there is nothing to put into `.env`; losing the file only means that the page subscribes again.
A payload is encrypted for the browser: the push service sees neither the title nor the time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from typing import List, Optional
from urllib.parse import urlsplit

from core.data_paths import data_db_path

logger = logging.getLogger("core.desk_push")

DB_PATH = data_db_path("desk_push.db")
TTL_SEC = 60                     # a Mac that wakes up later must not ring for what Telegram has already said
MAX_BROWSERS = 5
_CONTACT = "mailto:noreply@heylark.dev"
# The address comes from a browser, the server then posts to it: only the push services of real browsers are taken.
_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com")
_HOST_ENDS = (".push.apple.com", ".notify.windows.com")


def _query(sql: str, args: tuple = ()) -> list:
    con = sqlite3.connect(DB_PATH, timeout=5)
    try:
        with con:
            con.execute("CREATE TABLE IF NOT EXISTS browser (endpoint TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                        "p256dh TEXT NOT NULL, auth TEXT NOT NULL, ts REAL)")
            con.execute("CREATE TABLE IF NOT EXISTS vapid (id INTEGER PRIMARY KEY CHECK (id = 1), pem TEXT NOT NULL)")
            return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _vapid():
    from py_vapid import Vapid
    rows = _query("SELECT pem FROM vapid")
    if not rows:
        made = Vapid()
        made.generate_keys()
        _query("INSERT OR IGNORE INTO vapid (id, pem) VALUES (1, ?)", (made.private_pem().decode(),))
        rows = _query("SELECT pem FROM vapid")
    return Vapid.from_pem(rows[0][0].encode())


def public_key() -> str:
    """The key the page gives to the browser when it subscribes."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from py_vapid.utils import b64urlencode
    raw = _vapid().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    out = b64urlencode(raw)
    return out.decode() if isinstance(out, bytes) else out


def allowed(endpoint: str) -> bool:
    try:
        url = urlsplit(endpoint)
        host, port = (url.hostname or "").lower(), url.port
    except ValueError:
        return False
    return (url.scheme == "https" and port in (None, 443) and not url.username
            and (host in _HOSTS or host.endswith(_HOST_ENDS)))


def add(user_id: str, endpoint: str, p256dh: str, auth: str) -> None:
    if not user_id or not allowed(endpoint):
        raise ValueError("not a browser's push address")
    _query("INSERT OR REPLACE INTO browser (endpoint, user_id, p256dh, auth, ts) VALUES (?,?,?,?,?)",
           (endpoint, user_id, p256dh, auth, time.time()))
    _query("DELETE FROM browser WHERE user_id=? AND endpoint NOT IN "
           "(SELECT endpoint FROM browser WHERE user_id=? ORDER BY ts DESC LIMIT ?)", (user_id, user_id, MAX_BROWSERS))


def remove(user_id: str, endpoint: str) -> None:
    _query("DELETE FROM browser WHERE user_id=? AND endpoint=?", (user_id, endpoint))


def is_on(user_id: Optional[str]) -> bool:
    return bool(user_id) and bool(_query("SELECT 1 FROM browser WHERE user_id=? LIMIT 1", (user_id,)))


def reset() -> None:
    _query("DELETE FROM browser")


def _post(sub: dict, data: str) -> int:
    """→ the push service's answer: 201 taken, 404/410 the subscription is gone, 0 no answer."""
    from pywebpush import WebPushException, webpush
    try:
        got = webpush(sub, data, vapid_private_key=_vapid(), vapid_claims={"sub": _CONTACT}, ttl=TTL_SEC,
                      headers={"Urgency": "high"}, timeout=5)
        return int(got.status_code)
    except WebPushException as e:
        return int(e.response.status_code) if e.response is not None else 0


async def send(user_id: str, payload: dict) -> bool:
    """To every browser of the owner. True if at least one push service has taken it. Never raises."""
    taken = False
    data = json.dumps(payload, ensure_ascii=False)
    try:
        rows: List[tuple] = _query("SELECT endpoint, p256dh, auth FROM browser WHERE user_id=?", (user_id,))
        subs = [{"endpoint": e, "keys": {"p256dh": p, "auth": a}} for e, p, a in rows]
        answers = await asyncio.gather(*(asyncio.to_thread(_post, s, data) for s in subs), return_exceptions=True)
        for sub, code in zip(subs, answers):
            if isinstance(code, BaseException):
                logger.warning("push failed: %s", type(code).__name__)
            elif code in (404, 410):                     # notifications were switched off in the browser
                remove(user_id, sub["endpoint"])
                logger.info("push: a browser is gone")
            elif 200 <= code < 300:
                taken = True
            else:
                logger.warning("push refused: %s", code)
    except Exception as e:  # noqa: BLE001 — a reminder goes to Telegram then
        logger.warning("push failed: %s", type(e).__name__)
    return taken
