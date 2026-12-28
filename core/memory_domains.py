"""core/memory_domains.py — a memory topic that lives in a domain app (ADR-0059, #480). Today: the Atelier (appearance).

The agent does not need to know who owns a topic: bootstrap adds the domain's summary, search its facts, remember sends a
fact there. All through core.atelier.gateway(). A domain that does not answer is named in `skipped`, never an error.
A token narrowed away from the topic does not reach the domain at all.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from core import atelier, cats_gate
from core.atelier import appearance
from core.data_paths import data_db_path

logger = logging.getLogger("core.memory_domains")

ATELIER = "atelier"
TOPIC = "appearance"
# an id of the Atelier inside the ids of memory: undo ids of the two journals never meet
ID_BASE = 10 ** 12
UNDO_DAYS = 7


def is_open(scope) -> bool:
    return scope.category_open(appearance.APPEARANCE_CATEGORY)


async def summary(user_id: str, scope) -> Tuple[List[Dict[str, Any]], List[str]]:
    """→ (domains for bootstrap, skipped codes)."""
    domains, skipped = await _cats_summary(user_id, scope)
    if not is_open(scope):
        return domains, skipped
    try:
        data = await asyncio.to_thread(atelier.gateway().summary, user_id)
        return [{"code": ATELIER, "name": "Ателье", "lines": [str(x)[:300] for x in data["lines"]][:20]}, *domains], skipped
    except Exception as e:  # noqa: BLE001 — a silent domain never breaks the answer
        logger.warning("atelier summary skipped: %s", type(e).__name__)
        return domains, [ATELIER, *skipped]


def wanted(query: Optional[str], about: Optional[str], topic: Optional[str]) -> bool:
    """Is this search about the appearance of the owner herself."""
    from core.memory_routing import _SELF_WORDS
    if about and about.lower() not in _SELF_WORDS:
        return False
    if topic:
        return topic == TOPIC
    return appearance.asked_about(query or "")


async def facts(user_id: str, scope, *, query: Optional[str], about: Optional[str],
                topic: Optional[str]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The facts of the domain apps a search asks for, in the shape of memory facts. → (facts, skipped codes)."""
    if _cats_asked(user_id, query, about, topic):
        return await cat_facts(user_id, scope, cat_id=_named_cat(user_id, about, query))
    if not is_open(scope) or not wanted(query, about, topic):
        return [], []
    try:
        # no words are passed on: the Atelier keeps only lines that hold every word, and a question holds none of them
        found = await asyncio.to_thread(atelier.gateway().search_appearance, user_id, None, 50)
    except Exception as e:  # noqa: BLE001
        logger.warning("atelier search skipped: %s", type(e).__name__)
        return [], [ATELIER]
    return [{"id": f"{ATELIER}:{f['section']}:{n}", "text": f["text"], "category": appearance.APPEARANCE_CATEGORY, "date": "",
             "topic": TOPIC, "section": f["section"], "section_name": f["label"]} for n, f in enumerate(found, 1)], []


# ── remember and its undo ────────────────────────────────────────────────────
# Memory keeps its own list of the lines it added: an undo takes back that one line and nothing else of the section,
# and its token reaches no other write of the wardrobe. The same list remembers «unknown outcome» for a day.

_DB = "memory_atelier_writes.db"


def _db():
    con = sqlite3.connect(data_db_path(_DB))
    con.execute("CREATE TABLE IF NOT EXISTS added (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, "
                "section TEXT NOT NULL, line TEXT NOT NULL, ts REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0)")
    con.execute("CREATE TABLE IF NOT EXISTS unknown (user_id TEXT NOT NULL, hash TEXT NOT NULL, ts REAL NOT NULL, "
                "PRIMARY KEY (user_id, hash))")
    return con


def _hash(line: str) -> str:
    return hashlib.sha256(line.casefold().encode()).hexdigest()


def _doubt(user_id: str, line: str, value: Optional[bool] = None) -> bool:
    """Is there an unanswered write of this line (value=True sets the mark, False drops it)."""
    with _db() as con:
        con.execute("DELETE FROM unknown WHERE ts < ?", (time.time() - 86400,))
        if value:
            con.execute("INSERT OR REPLACE INTO unknown VALUES (?, ?, ?)", (user_id, _hash(line), time.time()))
        elif value is False:
            con.execute("DELETE FROM unknown WHERE user_id = ? AND hash = ?", (user_id, _hash(line)))
        return con.execute("SELECT 1 FROM unknown WHERE user_id = ? AND hash = ?", (user_id, _hash(line))).fetchone() is not None


def _keep(user_id: str, section: str, line: str) -> int:
    with _db() as con:
        con.execute("DELETE FROM added WHERE ts < ?", (time.time() - 2 * UNDO_DAYS * 86400,))
        return con.execute("INSERT INTO added (user_id, section, line, ts) VALUES (?, ?, ?, ?)",
                           (user_id, section, line, time.time())).lastrowid


def _issued(user_id: str, row_id: int):
    if not os.path.exists(data_db_path(_DB)):
        return None
    with _db() as con:
        return con.execute("SELECT section, line, ts, undone FROM added WHERE user_id = ? AND id = ?",
                           (user_id, row_id)).fetchone()


def journal(user_id: str, before_id: Optional[int], limit: int) -> List[Dict[str, Any]]:
    """The lines memory sent to the Atelier for an assistant, newest first (#495)."""
    if not os.path.exists(data_db_path(_DB)):
        return []
    with _db() as con:
        rows = con.execute("SELECT id, section, line, ts, undone FROM added WHERE user_id = ? AND id < ? "
                           "ORDER BY id DESC LIMIT ?", (user_id, before_id or 2 ** 62, limit)).fetchall()
    return [dict(zip(("id", "section", "line", "ts", "undone"), r)) for r in rows]


def _has_line(user_id: str, section: str, line: str) -> bool:
    found = atelier.gateway().search_appearance(user_id, line[:200], 50)
    return any(f["section"] == section and f["kind"] == "entry" and f["text"] == line for f in found)


async def remember(user_id: str, fact: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Send an appearance fact to the Atelier. → (what happened, or None when memory has to keep it; skipped).
    `{"unknown": True}` when the Atelier may or may not have it: then nothing is written a second time anywhere."""
    section, line = appearance.section_for(fact), " ".join(fact.split())
    try:
        if await asyncio.to_thread(_has_line, user_id, section, line):
            await asyncio.to_thread(_doubt, user_id, line, False)
            return {"duplicate": True, "undo_id": None}, False
        await asyncio.to_thread(atelier.gateway().write_profile, user_id, section, add=[line])
    except atelier.AtelierUnavailable as e:
        logger.warning("atelier remember: %s", type(e).__name__)
        if e.sent or await asyncio.to_thread(_doubt, user_id, line):
            await asyncio.to_thread(_doubt, user_id, line, True)
            return {"unknown": True}, True
        return None, True
    except Exception as e:  # noqa: BLE001 — a full section and the like: the fact stays in memory, as from the chat
        logger.warning("atelier remember: %s", type(e).__name__)
        return None, True
    await asyncio.to_thread(_doubt, user_id, line, False)
    return {"undo_id": ID_BASE + await asyncio.to_thread(_keep, user_id, section, line)}, False


async def undo(user_id: str, undo_id: int, token=None) -> Dict[str, Any]:
    """→ {"outcome"} in memory's words. Raises when the Atelier cannot answer. `token` is its topic scope, None for the
    owner's own button."""
    row = None if token is not None and not is_open(token) else await asyncio.to_thread(_issued, user_id, undo_id - ID_BASE)
    if row is None:
        return {"outcome": "not_found", "memory_id": undo_id}
    section, line, written, undone = row
    if undone:
        outcome = "already_undone"
    elif time.time() - written > UNDO_DAYS * 86400:
        outcome = "expired"
    elif not await asyncio.to_thread(_has_line, user_id, section, line):
        outcome = "changed_since"
    else:
        await asyncio.to_thread(atelier.gateway().write_profile, user_id, section, remove=[line])
        with _db() as con:
            con.execute("UPDATE added SET undone = 1 WHERE user_id = ? AND id = ?", (user_id, undo_id - ID_BASE))
        outcome = "undone"
    return {"outcome": outcome, "memory_id": undo_id}


# ── cats (ADR-0080): a domain only once CATS_BACKEND=api ─────────────────────
CATS = "cats"
CATS_CATEGORY = "🐾 Коты"
CATS_ID_BASE = 2 * 10 ** 12          # an id of a write of the cat app inside the undo ids of memory


def cats_open(scope) -> bool:
    return cats_gate.backend() == "api" and scope.category_open(CATS_CATEGORY)


async def _cats_summary(user_id: str, scope) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not cats_open(scope):
        return [], []
    try:
        data = await asyncio.to_thread(cats_gate.gateway().summary, user_id)
    except Exception as e:  # noqa: BLE001 — a silent domain never breaks the answer
        logger.warning("cats summary skipped: %s", type(e).__name__)
        return [], [CATS]
    lines = ["кот " + c["name"] for c in data["cats"]]
    lines += ["%s: %s %s%s" % (d["cat"], d["title"], d["on"], " (просрочено)" if d["overdue"] else "") for d in data["due"]]
    return [{"code": CATS, "name": "Коты", "lines": [x[:300] for x in lines][:20]}], []


def _named_cat(user_id: str, about: Optional[str], query: Optional[str]) -> Optional[int]:
    try:
        for words in (about, query):
            found = cats_gate.gateway().resolve_cat(user_id, (words or "").split()) if words else []
            if len(found) == 1:
                return int(found[0]["id"])
    except Exception as e:  # noqa: BLE001
        logger.warning("cat of a search not resolved: %s", type(e).__name__)
    return None


def _cats_asked(user_id: str, query: Optional[str], about: Optional[str], topic: Optional[str]) -> bool:
    if cats_gate.backend() != "api":
        return False
    words = " ".join(x for x in (query, about, topic) if x).lower()
    return "кот" in words or "кош" in words or (topic or "").startswith("cat") or _named_cat(user_id, about, query) is not None


async def cat_facts(user_id: str, scope, *, cat_id: Optional[int] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The confirmed facts of one cat, or of all. A narrowed token that has no cats does not reach the app."""
    if scope is not None and hasattr(scope, "category_open") and not scope.category_open(CATS_CATEGORY):
        return [], []
    try:
        found = await asyncio.to_thread(cats_gate.gateway().facts, user_id, cat_id)
        names = {c["id"]: c["name"] for c in await asyncio.to_thread(cats_gate.gateway().list_cats, user_id)}
    except Exception as e:  # noqa: BLE001
        logger.warning("cats search skipped: %s", type(e).__name__)
        return [], [CATS]
    return [{"id": f["id"], "cat_id": f.get("cat_id"), "text": f["text"], "category": CATS_CATEGORY, "date": str(f.get("created_at") or "")[:10],
             "type": f.get("type"), "cat": names.get(f.get("cat_id"), "")}
            for f in found if f.get("review_status") == "confirmed"], []


_CATS_DB = "memory_cat_writes.db"


def _cats_db():
    con = sqlite3.connect(data_db_path(_CATS_DB))
    con.execute("CREATE TABLE IF NOT EXISTS added (user_id TEXT NOT NULL, write_id INTEGER NOT NULL, ts REAL NOT NULL, "
                "PRIMARY KEY (user_id, write_id))")
    return con


def keep_cat_write(user_id: str, write_id: int) -> None:
    with _cats_db() as con:
        con.execute("DELETE FROM added WHERE ts < ?", (time.time() - 2 * UNDO_DAYS * 86400,))
        con.execute("INSERT OR REPLACE INTO added VALUES (?, ?, ?)", (user_id, write_id, time.time()))


def issued_cat_writes(user_id: str) -> set:
    with _cats_db() as con:
        return {r[0] for r in con.execute("SELECT write_id FROM added WHERE user_id = ?", (user_id,))}


async def undo_cat(user_id: str, undo_id: int, scope=None) -> Dict[str, Any]:
    """Raises when the cat app cannot answer."""
    # a token takes back only what an assistant wrote through memory; the owner's own button takes back any line of the feed
    if scope is not None and (not scope.category_open(CATS_CATEGORY)
                              or undo_id - CATS_ID_BASE not in await asyncio.to_thread(issued_cat_writes, user_id)):
        return {"outcome": "not_found", "memory_id": undo_id}
    status = await asyncio.to_thread(cats_gate.gateway().undo_write, user_id, undo_id - CATS_ID_BASE)
    return {"outcome": "changed_since" if status == "changed" else status, "memory_id": undo_id}
