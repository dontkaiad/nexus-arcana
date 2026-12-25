"""core/codewords.py — the Arcana codeword dictionary: «a common word → who or what it stands for» (#85, #421, ADR-0058 section 7).

The dictionary lives in `arcana_codewords`, not in Memory. The session parser asks `facts()` (lines «word = meaning») and puts them
into its prompt; writers go through `save()`. Meanings name real people: nothing here logs a word or a meaning.
"""
from __future__ import annotations
from core.owner import require_owner

import logging
import re
from dataclasses import dataclass
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import func

import asyncio

from core.repos.codewords_tables import arcana_codewords as T

logger = logging.getLogger("core.codewords")

CATEGORY = "🎭 Фигуранты"          # the old home of the dictionary in Memory (the parser still names it)
_SPLIT = re.compile(r"\s*(?:=|—|–)\s*", re.U)


# How she says that a word stands for somebody. Without one of these a sentence is a fact about its subject, not an entry.
_MEANS = re.compile(r"кодов\w+\s+слов|\w\s*(?:=|\s[—–-]\s)\s*\w|(?<!\w)(?:это|значит|означает|обозначает|имею\s+в\s+виду|подразумеваю|"
                    r"называю|зову)(?!\w)", re.I | re.U)


def says_meaning(text: str) -> bool:
    """Her own words name a word and what it stands for (the parser sees a codeword in any unknown short name)."""
    return bool(_MEANS.search(text or ""))


@dataclass
class Entry:
    word: str
    meaning: str
    is_active: bool = True
    user_id: str = ""
    id: int = 0

    def line(self) -> str:
        return f"{self.word} = {self.meaning}"


def norm(word: str) -> str:
    return re.sub(r"\s+", " ", (word or "").strip().lower())


def split_fact(fact: str, fallback_word: str = "") -> Optional[Entry]:
    """«корабль = кто это» → Entry; a fact without «=» takes `fallback_word` (the key the parser named) as the word."""
    fact = (fact or "").strip()
    if not fact:
        return None
    parts = _SPLIT.split(fact, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return Entry(norm(parts[0]), parts[1].strip())
    word = norm(fallback_word)
    return Entry(word, fact) if word else None


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _list_sync(user_id: str) -> List[Entry]:
    q = select(T).where(T.c.user_id == require_owner(user_id))
    with _engine().connect() as conn:
        return [Entry(r.word, r.meaning, bool(r.is_active), r.user_id or "", int(r.id))
                for r in conn.execute(q.order_by(T.c.id)).fetchall()]


def _save_sync(user_id: str, word: str, meaning: str, active: bool) -> bool:
    """Insert or update by (owner, word). True when the word existed."""
    with _engine().begin() as conn:
        existed = conn.execute(select(T.c.id).where(T.c.user_id == (user_id or ""), T.c.word == word)).first() is not None
        stmt = pg_insert(T).values(user_id=user_id or "", word=word, meaning=meaning, is_active=active)
        conn.execute(stmt.on_conflict_do_update(index_elements=[T.c.user_id, T.c.word],
                                                set_={"meaning": meaning, "is_active": active, "updated_at": func.now()}))
        return existed


async def save(user_id: str, word: str, meaning: str, *, active: bool = True) -> bool:
    return await asyncio.to_thread(_save_sync, user_id, norm(word), (meaning or "").strip(), active)


async def entries(user_id: str, *, active_only: bool = True) -> List[Entry]:
    """The dictionary of the owner, in the order the words were written."""
    table = await asyncio.to_thread(_list_sync, user_id)
    return [e for e in table if e.is_active or not active_only]


async def facts(user_id: str, max_results: int = 40) -> List[str]:
    """Lines «word = meaning» for the session parser. Empty: the owner has no codewords (the parser behaves as before)."""
    if not user_id:
        return []
    try:
        found = await entries(user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("codewords read failed: %s", type(e).__name__)
        return []
    return [e.line() for e in found[:max_results]]


async def save_from_fact(user_id: str, fact: str, key: str = "") -> Optional[bool]:
    """The write the memory parser asks for: a fact of the category «🎭 Фигуранты». None when it does not read as «word = meaning»."""
    e = split_fact(fact, key)
    if e is None:
        logger.warning("codeword not written: the fact does not read as «word = meaning»")
        return None
    return await save(user_id, e.word, e.meaning)
