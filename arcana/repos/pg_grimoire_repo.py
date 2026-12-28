"""arcana/repos/pg_grimoire_repo.py — PostgreSQL adapter for 📖 Гримуар."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional, List, Tuple

from sqlalchemy import func, select, or_, text as sql

from core.owner import require_owner
from arcana.repos.grimoire_repo import GrimoireEntry
from arcana.repos.grimoire_tables import grimoire_entries, grimoire_category
from core.db import get_engine

logger = logging.getLogger("arcana.pg_grimoire")

_CATEGORY_TO_CODE = {
    "📿 заговор":    "spell",
    "🧴 рецепт":     "recipe",
    "✨ комбинация": "combo",
    "📝 заметка":    "note",
    # bare
    "заговор":    "spell",
    "рецепт":     "recipe",
    "комбинация": "combo",
    "заметка":    "note",
    # pass-through
    "spell":   "spell",
    "recipe":  "recipe",
    "combo":   "combo",
    "note":    "note",
}

# Maps PG code → display label with emoji (for GrimoireEntry.category)
_CODE_TO_DISPLAY = {
    "spell":  "📿 Заговор",
    "recipe": "🧴 Рецепт",
    "combo":  "✨ Комбинация",
    "note":   "📝 Заметка",
}


def _code_for(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    return _CATEGORY_TO_CODE.get(raw.lower().strip()) or _CATEGORY_TO_CODE.get(raw.strip())


def _resolve(conn, code: Optional[str]) -> Optional[int]:
    if not code:
        return None
    row = conn.execute(
        select(grimoire_category.c.id).where(grimoire_category.c.code == code)
    ).fetchone()
    return row[0] if row else None


def _row_to_entry(row) -> GrimoireEntry:
    themes_str = row.themes or ""
    themes = [t.strip() for t in themes_str.split(",") if t.strip()] if themes_str else []
    cat_code = row.cat_code or "note"
    return GrimoireEntry(
        id=str(row.id),
        title=row.title or "",
        category=_CODE_TO_DISPLAY.get(cat_code, cat_code),
        themes=themes,
        verified=bool(row.verified),
        text=row.text or "",
        source=row.source or "",
    )


def _select_grimoire():
    gc = grimoire_category.alias("gc")
    return (
        select(
            grimoire_entries.c.id,
            grimoire_entries.c.title,
            grimoire_entries.c.themes,
            grimoire_entries.c.verified,
            grimoire_entries.c.text,
            grimoire_entries.c.source,
            gc.c.code.label("cat_code"),
        )
        .outerjoin(gc, grimoire_entries.c.category_id == gc.c.id)
        .order_by(grimoire_entries.c.created_at.desc())
    )


class PgGrimoireRepo:

    def _create_sync(
        self,
        title: str,
        category: str,
        themes: Optional[List[str]],
        text: str,
        source: str,
        user_id: str,
    ) -> Optional[str]:
        cat_code = _code_for(category)
        themes_str = ", ".join(themes) if themes else None
        with get_engine().begin() as conn:
            cat_id = _resolve(conn, cat_code)
            row = conn.execute(
                grimoire_entries.insert().values(
                    title=title,
                    category_id=cat_id,
                    themes=themes_str,
                    verified=False,
                    text=text or None,
                    source=source or None,
                    user_id=user_id or None,
                ).returning(grimoire_entries.c.id)
            ).fetchone()
        return str(row[0]) if row else None

    def _record_sync(self, title: str, category: str, themes: Optional[List[str]], text: str, source: str,
                     user_id: str) -> Optional[Tuple[str, int]]:
        owner = require_owner(user_id)
        joined = ", ".join(themes) if themes else ""
        with get_engine().begin() as conn:
            # two presses at once must not make two entries
            conn.execute(sql("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "grimoire:" + owner})
            category_id = _resolve(conn, _code_for(category))
            # «the same» is the whole entry: another type or source is a new record, not silently dropped
            same = conn.execute(select(grimoire_entries.c.id).where(
                grimoire_entries.c.category_id.is_not_distinct_from(category_id),
                func.coalesce(grimoire_entries.c.themes, "") == joined,
                func.coalesce(grimoire_entries.c.source, "") == source,
                grimoire_entries.c.user_id == owner, grimoire_entries.c.title == title,
                func.coalesce(grimoire_entries.c.text, "") == text).limit(1)).scalar()
            if same is not None:
                return str(same), 0
            entry_id = conn.execute(grimoire_entries.insert().values(
                title=title, category_id=category_id,
                themes=joined or None, verified=False, text=text or None, source=source or None,
                user_id=owner).returning(grimoire_entries.c.id)).scalar_one()
            write_id = conn.execute(sql(
                "INSERT INTO practice_writes (user_id, kind, row_id, after) "
                "SELECT :u, 'grimoire', g.id, to_jsonb(g) FROM grimoire_entries g WHERE g.id = :i RETURNING id"),
                {"u": owner, "i": entry_id}).scalar_one()
        return str(entry_id), int(write_id)

    async def record(self, *, user_id: str, title: str, category: str, themes: Optional[List[str]] = None,
                     text: str = "", source: str = "") -> Optional[Tuple[str, int]]:
        return await asyncio.to_thread(self._record_sync, title, category, themes, text, source, user_id)

    def _undo_sync(self, write_id: int, user_id: str, days: int) -> str:
        owner = require_owner(user_id)
        with get_engine().begin() as conn:
            write = conn.execute(sql(
                "SELECT row_id, undone_at IS NOT NULL AS undone, created_at < now() - make_interval(days => :d) AS old "
                "FROM practice_writes WHERE id = :i AND user_id = :u AND kind = 'grimoire' FOR UPDATE"),
                {"i": write_id, "u": owner, "d": days}).fetchone()
            if write is None:
                return "not_found"
            if write.undone:
                return "already_undone"
            if write.old:
                return "expired"
            same = conn.execute(sql(
                "SELECT to_jsonb(g) = w.after FROM grimoire_entries g, practice_writes w "
                "WHERE w.id = :i AND g.id = w.row_id AND g.user_id = :u FOR UPDATE OF g"), {"i": write_id, "u": owner}).scalar()
            if same is False:
                return "changed"
            if same:                                                        # None: the entry is gone already
                conn.execute(grimoire_entries.delete().where(grimoire_entries.c.id == write.row_id))
            conn.execute(sql("UPDATE practice_writes SET undone_at = now() WHERE id = :i"), {"i": write_id})
        return "undone"

    async def undo(self, write_id: int, user_id: str, days: int) -> str:
        return await asyncio.to_thread(self._undo_sync, write_id, user_id, days)

    def _list_by_category_sync(
        self, category: str, user_id: str
    ) -> List[GrimoireEntry]:
        cat_code = _code_for(category)
        if not cat_code:
            return []
        with get_engine().connect() as conn:
            # Резолвим код категории → id и фильтруем по grimoire_entries.category_id.
            # Раньше здесь был .where(grimoire_category.c.code == …) на
            # НЕ-алиасной таблице — а _select_grimoire уже джойнит алиас gc,
            # что давало декартово произведение (SAWarning).
            cat_id = _resolve(conn, cat_code)
            if cat_id is None:
                return []
            stmt = _select_grimoire().where(
                grimoire_entries.c.category_id == cat_id
            )
            stmt = stmt.where(grimoire_entries.c.user_id == require_owner(user_id))
            rows = conn.execute(stmt).fetchall()
        return [_row_to_entry(r) for r in rows]

    def _search_sync(
        self,
        query: str,
        theme: Optional[str],
        user_id: str,
    ) -> List[GrimoireEntry]:
        stmt = _select_grimoire()
        stmt = stmt.where(grimoire_entries.c.user_id == require_owner(user_id))
        if query:
            stmt = stmt.where(
                or_(
                    grimoire_entries.c.title.ilike(f"%{query}%"),
                    grimoire_entries.c.text.ilike(f"%{query}%"),
                )
            )
        if theme:
            stmt = stmt.where(grimoire_entries.c.themes.ilike(f"%{theme}%"))
        stmt = stmt.limit(50)
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_entry(r) for r in rows]

    # ── Public async interface ────────────────────────────────────────────────

    async def add(
        self,
        title: str,
        category: str,
        themes: Optional[List[str]] = None,
        text: str = "",
        source: str = "",
        user_id: str = "",
    ) -> Optional[str]:
        return await asyncio.to_thread(
            self._create_sync, title, category, themes, text, source, user_id
        )

    async def list_by_category(
        self, category: str, user_id: str = ""
    ) -> List[GrimoireEntry]:
        return await asyncio.to_thread(
            self._list_by_category_sync, category, user_id
        )

    async def search(
        self,
        query: str = "",
        theme: Optional[str] = None,
        user_id: str = "",
    ) -> List[GrimoireEntry]:
        return await asyncio.to_thread(
            self._search_sync, query, theme, user_id
        )

    def _list_all_sync(self, user_id: str) -> List[GrimoireEntry]:
        stmt = _select_grimoire()
        stmt = stmt.where(grimoire_entries.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_entry(r) for r in rows]

    def _find_by_id_sync(self, entry_id: str, user_id: str) -> Optional[GrimoireEntry]:
        try:
            eid = int(entry_id)
        except (ValueError, TypeError):
            return None
        stmt = _select_grimoire().where(grimoire_entries.c.id == eid)
        stmt = stmt.where(grimoire_entries.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
        return _row_to_entry(row) if row else None

    async def list_all(self, user_id: str = "") -> List[GrimoireEntry]:
        return await asyncio.to_thread(self._list_all_sync, user_id)

    async def find_by_id(
        self, entry_id: str, user_id: str = ""
    ) -> Optional[GrimoireEntry]:
        return await asyncio.to_thread(self._find_by_id_sync, entry_id, user_id)
