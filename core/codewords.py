"""core/codewords.py — the Arcana codeword dictionary: «a common word → who or what it stands for» (#85, #421, ADR-0058 section 7).

The dictionary lives in `arcana_codewords`, not in Memory. The session parser asks `facts()` (lines «word = meaning») and puts them
into its prompt; writers go through `save()`. Meanings name real people: nothing here logs a word or a meaning.

TRANSITION (removed with step 4 of #418, together with `ORDINARY_INSTEAD`): until `scripts/codewords_move.py` has moved the old
rows, `entries()` also reads the memory rows of the category «🎭 Фигуранты»; a table row with the same word wins over an old one and
a switched-off table row hides it. Everything below the marker «── legacy ──» goes away then.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import func

import asyncio

from core.repos.codewords_tables import arcana_codewords as T

logger = logging.getLogger("core.codewords")

CATEGORY = "🎭 Фигуранты"          # the old home of the dictionary in Memory (the parser still names it)
_SPLIT = re.compile(r"\s*(?:=|—|–)\s*", re.U)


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
    q = select(T)
    if user_id:
        q = q.where(T.c.user_id == user_id)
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
    """The dictionary of the owner: the table first; an old memory row is added only for a word the table does not know."""
    table = await asyncio.to_thread(_list_sync, user_id)
    by_word: Dict[tuple, Entry] = {(e.user_id, e.word): e for e in table}
    for old in await _legacy(user_id):
        by_word.setdefault((old.user_id, old.word), old)
    out = [e for e in by_word.values() if e.is_active or not active_only]
    out.sort(key=lambda e: (e.id <= 0, e.id))
    return out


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


# ── legacy ── (removed with step 4 of #418) ─────────────────────────────────────────────────────────────────────

async def _legacy(user_id: str) -> List[Entry]:
    try:
        from core.repos.memory_repo import _repo as _mem_repo
        mems = await _mem_repo.find_by_category(CATEGORY, is_current=True, user_id=user_id, page_size=200)
    except Exception as e:  # noqa: BLE001
        logger.error("codewords legacy read failed: %s", type(e).__name__)
        return []
    out: List[Entry] = []
    for i, m in enumerate(mems or []):
        e = split_fact(m.fact or "", m.key or m.related_to or "")
        if e is not None:
            e.user_id, e.id = getattr(m, "user_id", "") or user_id or "", -(i + 1)
            out.append(e)
    return out
