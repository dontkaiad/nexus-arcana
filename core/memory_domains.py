"""core/memory_domains.py — a memory topic that lives in a domain app (ADR-0059, #480). Today: the Atelier (appearance).

The agent does not need to know who owns a topic: bootstrap adds the domain's summary, search its facts, remember sends a
fact there. All through core.atelier.gateway(). A domain that does not answer is named in `skipped`, never an error.
A token narrowed away from the topic does not reach the domain at all.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from core import atelier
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
    if not is_open(scope):
        return [], []
    try:
        data = await asyncio.to_thread(atelier.gateway().summary, user_id)
        return [{"code": ATELIER, "name": "Ателье", "lines": [str(x)[:300] for x in data["lines"]][:20]}], []
    except Exception as e:  # noqa: BLE001 — a silent domain never breaks the answer
        logger.warning("atelier summary skipped: %s", type(e).__name__)
        return [], [ATELIER]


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
    """The facts of the Atelier's profile, in the shape of memory facts. → (facts, skipped codes)."""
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

def _issued():
    """The undo ids memory has given out: its token takes back only its own Atelier writes, not every wardrobe write."""
    con = sqlite3.connect(data_db_path("memory_atelier_writes.db"))
    con.execute("CREATE TABLE IF NOT EXISTS writes (user_id TEXT NOT NULL, write_id INTEGER NOT NULL, ts REAL NOT NULL, "
                "PRIMARY KEY (user_id, write_id))")
    return con


def _keep(user_id: str, write_id: int) -> None:
    with _issued() as con:
        con.execute("DELETE FROM writes WHERE ts < ?", (time.time() - 2 * UNDO_DAYS * 86400,))
        con.execute("INSERT OR REPLACE INTO writes VALUES (?, ?, ?)", (user_id, int(write_id), time.time()))


def _was_issued(user_id: str, write_id: int) -> bool:
    if not os.path.exists(data_db_path("memory_atelier_writes.db")):
        return False
    with _issued() as con:
        return con.execute("SELECT 1 FROM writes WHERE user_id = ? AND write_id = ?", (user_id, int(write_id))).fetchone() is not None


async def remember(user_id: str, fact: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Send an appearance fact to the Atelier. → (what was written, or None when memory has to keep it; skipped).
    `{"unknown": True}` when the Atelier may or may not have it: then nothing is written a second time anywhere."""
    section = appearance.section_for(fact)
    try:
        done = await asyncio.to_thread(atelier.gateway().note_appearance, user_id, section, fact)
    except atelier.AtelierUnavailable as e:
        logger.warning("atelier remember: %s", type(e).__name__)
        return ({"unknown": True} if e.sent else None), True
    except Exception as e:  # noqa: BLE001 — a full section and the like: the fact stays in memory, as from the chat
        logger.warning("atelier remember: %s", type(e).__name__)
        return None, True
    await asyncio.to_thread(_keep, user_id, done["undo_id"])
    return {"undo_id": ID_BASE + done["undo_id"], "label": done["label"]}, False


async def undo(user_id: str, undo_id: int) -> Dict[str, Any]:
    """→ {"outcome"} in memory's words. Raises when the Atelier cannot answer."""
    write_id = undo_id - ID_BASE
    if not await asyncio.to_thread(_was_issued, user_id, write_id):
        return {"outcome": "not_found", "memory_id": undo_id}
    res = await asyncio.to_thread(atelier.gateway().undo_write, user_id, write_id)
    outcome = {"changed": "changed_since", "gone": "not_found"}.get(res["outcome"], res["outcome"])
    return {"outcome": outcome, "memory_id": undo_id}
