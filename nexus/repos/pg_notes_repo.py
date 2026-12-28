"""nexus/repos/pg_notes_repo.py — PG implementation for nexus 💡 Заметки."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select, text, delete, func
from sqlalchemy.engine import Engine

from core.owner import require_owner
from nexus.repos.notes_tables import notes, note_tags, note_tag_map, mcp_note_writes

logger = logging.getLogger("nexus.pg_notes_repo")

_engine: Optional[Engine] = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        from arcana.repos.pg_sessions_repo import get_engine as _arc_engine
        _engine = _arc_engine()
    return _engine


# ── Domain object ──────────────────────────────────────────────────────────────

@dataclass
class Note:
    """Domain representation of one 💡 Заметки row."""
    id: str
    title: str
    tags: List[str] = field(default_factory=list)
    date: str = ""          # YYYY-MM-DD or ""
    user_id: str = ""
    is_archived: bool = False


# ── Lookup caches ─────────────────────────────────────────────────────────────

_tag_id: Dict[str, int] = {}   # code → id
_tag_code: Dict[int, str] = {} # id → code
_lookups_loaded: bool = False


def _load_lookups_sync() -> None:
    global _lookups_loaded
    with get_engine().connect() as conn:
        for row in conn.execute(select(note_tags.c.id, note_tags.c.code)):
            _tag_id[row[1]] = row[0]
            _tag_code[row[0]] = row[1]
    _lookups_loaded = True


def _ensure_lookups() -> None:
    if not _lookups_loaded:
        _load_lookups_sync()



def _fuzzy_match_tag(raw: str) -> Optional[str]:
    """Fuzzy match raw string against canonical tag codes. Returns canonical or None."""
    if not raw:
        return None
    if raw in _tag_id:
        return raw
    raw_low = raw.lower().strip()
    # exact stripped match
    for code in _tag_id:
        if raw_low == code.lower().strip():
            return code
    # substring
    for code in _tag_id:
        if raw_low in code.lower() or code.lower() in raw_low:
            return code
    return None


def _get_or_create_tag_sync(code: str) -> int:
    """Get tag id, creating the tag if needed. Reloads lookups cache."""
    _ensure_lookups()
    # exact match first
    if code in _tag_id:
        return _tag_id[code]
    with get_engine().begin() as conn:
        existing = conn.execute(
            select(note_tags.c.id).where(note_tags.c.code == code)
        ).fetchone()
        if existing:
            tid = existing[0]
        else:
            result = conn.execute(
                note_tags.insert().values(code=code).returning(note_tags.c.id)
            )
            tid = result.fetchone()[0]
    _tag_id[code] = tid
    _tag_code[tid] = code
    return tid


# ── Row → domain object ───────────────────────────────────────────────────────

def _row_to_note(row, tag_codes: List[str]) -> Note:
    d = row.date
    date_str = d.isoformat() if d else ""
    return Note(
        id=str(row.id),
        title=row.title or "",
        tags=tag_codes,
        date=date_str,
        user_id=row.user_id or "",
        is_archived=bool(row.is_archived),
    )


def _fetch_tags_for_note_sync(conn, note_id: int) -> List[str]:
    """Fetch tag codes for one note."""
    rows = conn.execute(
        select(note_tag_map.c.tag_id)
        .where(note_tag_map.c.note_id == note_id)
    ).fetchall()
    if any(r[0] not in _tag_code for r in rows):            # made by the other process since this one read the names
        _load_lookups_sync()
    return [_tag_code[r[0]] for r in rows if r[0] in _tag_code]


def _enrich_notes_sync(rows) -> List[Note]:
    """Add tags to each note row."""
    _ensure_lookups()
    if not rows:
        return []
    with get_engine().connect() as conn:
        result = []
        for row in rows:
            tag_codes = _fetch_tags_for_note_sync(conn, row.id)
            result.append(_row_to_note(row, tag_codes))
        return result


# ── Sync helpers ──────────────────────────────────────────────────────────────

def _add_sync(
    title: str,
    tags: List[str],
    date: Optional[str],
    user_id: str,
    body: Optional[str] = None,
    url: Optional[str] = None,
) -> str:
    _ensure_lookups()
    parsed_date = None
    if date:
        try:
            parsed_date = datetime.strptime(date[:10], "%Y-%m-%d").date()
        except ValueError:
            pass

    with get_engine().begin() as conn:
        result = conn.execute(
            notes.insert().values(
                title=title,
                date=parsed_date,
                user_id=user_id or "",
                **{k: v for k, v in (("body", body), ("url", url)) if v},
            ).returning(notes.c.id)
        )
        note_id = result.fetchone()[0]

        for tag_code in tags:
            tag_id = _get_or_create_tag_sync(tag_code)
            conn.execute(
                note_tag_map.insert().values(note_id=note_id, tag_id=tag_id)
            )

    return str(note_id)


def _tags_by_use_sync(user_id: str) -> List[Tuple[int, str]]:
    """Every tag with its number, the owner's most used first. Read each time: the other process may have made a new one."""
    owner = require_owner(user_id)
    used = (select(note_tag_map.c.tag_id, func.count().label("n")).join(notes, notes.c.id == note_tag_map.c.note_id)
            .where(notes.c.user_id == owner, notes.c.is_archived.is_(False)).group_by(note_tag_map.c.tag_id).subquery())
    with get_engine().connect() as conn:
        rows = conn.execute(select(note_tags.c.id, note_tags.c.code).outerjoin(used, used.c.tag_id == note_tags.c.id)
                            .order_by(func.coalesce(used.c.n, 0).desc(), note_tags.c.id)).all()
    return [(r.id, r.code) for r in rows]


def _get_all_tags_sync() -> List[str]:
    _ensure_lookups()
    return list(_tag_id.keys())


def _find_or_prepare_tag_sync(raw: str) -> Tuple[str, bool]:
    """Returns (canonical_code, is_new). is_new=True means tag not in DB yet."""
    _ensure_lookups()
    canonical = _fuzzy_match_tag(raw)
    if canonical:
        return (canonical, False)
    # Not found — format and mark as new
    from core.option_helper import format_option
    formatted = format_option(raw)
    return (formatted, True)


def _list_active_sync(user_id: str) -> List:
    q = select(notes).where(notes.c.is_archived == False)  # noqa: E712
    q = q.where(notes.c.user_id == require_owner(user_id))
    q = q.order_by(notes.c.date.desc().nulls_last(), notes.c.created_at.desc())
    with get_engine().connect() as conn:
        return conn.execute(q).fetchall()


def _find_older_than_days_sync(user_id: str, days: int) -> List[Note]:
    """Не архивные заметки старше `days` дней: счёт для недельного пинга «не разобранные заметки». Идеи (тег «идея») не считаются:
    их не разбирают, они лежат до нужного дня (ADR-0050)."""
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=days)
    q = (
        select(notes)
        .where(notes.c.is_archived == False)  # noqa: E712
        .where(notes.c.date <= cutoff)
        .where(notes.c.date.isnot(None))
    )
    q = q.where(notes.c.user_id == require_owner(user_id))
    q = q.order_by(notes.c.date.asc())
    with get_engine().connect() as conn:
        idea_ids = [r.id for r in conn.execute(select(note_tags.c.id, note_tags.c.code)) if _tag_key(r.code) == IDEA_TAG]
        if idea_ids:
            q = q.where(notes.c.id.notin_(select(note_tag_map.c.note_id).where(note_tag_map.c.tag_id.in_(idea_ids))))
        rows = conn.execute(q).fetchall()
    return _enrich_notes_sync(rows)


def _list_recent_sync(user_id: str, limit: int = 50) -> List[Note]:
    rows = _list_active_sync(user_id)
    rows = rows[:limit]
    return _enrich_notes_sync(rows)


def _search_by_tag_sync(tag: str, user_id: str) -> List[Note]:
    _ensure_lookups()
    tag_low = tag.lower()
    matching_ids = [tid for code, tid in _tag_id.items() if tag_low in code.lower()]
    if not matching_ids:
        return []
    q = (
        select(notes)
        .join(note_tag_map, note_tag_map.c.note_id == notes.c.id)
        .where(note_tag_map.c.tag_id.in_(matching_ids))
        .where(notes.c.is_archived == False)  # noqa: E712
    )
    q = q.where(notes.c.user_id == require_owner(user_id))
    q = q.order_by(notes.c.date.desc().nulls_last())
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return _enrich_notes_sync(rows)


def _search_by_title_sync(hint: str, user_id: str) -> List[Note]:
    q = (
        select(notes)
        .where(notes.c.is_archived == False)  # noqa: E712
        .where(notes.c.title.ilike(f"%{hint}%"))
    )
    q = q.where(notes.c.user_id == require_owner(user_id))
    q = q.order_by(notes.c.date.desc().nulls_last())
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return _enrich_notes_sync(rows)


def _find_for_edit_sync(hint: str, user_id: str) -> Optional[Note]:
    if hint == "последняя":
        q = (
            select(notes)
            .where(notes.c.is_archived == False)  # noqa: E712
            .order_by(notes.c.created_at.desc())
            .limit(1)
        )
    else:
        q = (
            select(notes)
            .where(notes.c.is_archived == False)  # noqa: E712
            .where(notes.c.title.ilike(f"%{hint}%"))
            .order_by(notes.c.created_at.desc())
            .limit(1)
        )
    q = q.where(notes.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        row = conn.execute(q).fetchone()
    if not row:
        return None
    return _enrich_notes_sync([row])[0]


def _update_tags_sync(note_id: str, tags: List[str], user_id: str, hers: bool = True) -> None:
    """`hers=False`: a press under the agent's own record, its undo still takes the note back."""
    owner = require_owner(user_id)
    _ensure_lookups()
    nid = int(note_id)
    with get_engine().begin() as conn:
        # her change of the note: the undo of an assistant's write sees it and leaves the note (#495)
        if not conn.execute(notes.update().where(notes.c.id == nid, notes.c.user_id == owner)
                            .values(updated_at=text("now()") if hers else notes.c.updated_at)).rowcount:
            return
        conn.execute(
            delete(note_tag_map).where(note_tag_map.c.note_id == nid)
        )
        for tag_code in tags:
            tag_id = _get_or_create_tag_sync(tag_code)
            conn.execute(
                note_tag_map.insert().values(note_id=nid, tag_id=tag_id)
            )


def _archive_sync(note_id: str, user_id: str) -> bool:
    owner = require_owner(user_id)
    try:
        nid = int(note_id)
        with get_engine().begin() as conn:
            conn.execute(
                notes.update()
                .where(notes.c.id == nid, notes.c.user_id == owner)
                .values(is_archived=True, updated_at=text("now()"))
            )
        return True
    except Exception as e:
        logger.error("archive %s failed: %s", note_id, e)
        return False


def _get_own_sync(note_id: str, user_id: str) -> Optional[Note]:
    owner = require_owner(user_id)
    if not str(note_id).isdigit():
        return None
    with get_engine().connect() as conn:
        rows = conn.execute(select(notes).where(notes.c.id == int(note_id), notes.c.user_id == owner,
                                                notes.c.is_archived.is_(False))).fetchall()
    found = _enrich_notes_sync(rows)
    return found[0] if found else None


def _archive_own_sync(note_id: str, user_id: str) -> bool:
    owner = require_owner(user_id)
    if not str(note_id).isdigit():
        return False
    with get_engine().begin() as conn:
        return bool(conn.execute(notes.update().where(notes.c.id == int(note_id), notes.c.user_id == owner)
                                 .values(is_archived=True, updated_at=text("now()"))).rowcount)


def _unarchive_own_sync(note_id: str, user_id: str) -> bool:
    owner = require_owner(user_id)
    if not str(note_id).isdigit():
        return False
    with get_engine().begin() as conn:
        done = conn.execute(notes.update().where(notes.c.id == int(note_id), notes.c.user_id == owner,
                                                 notes.c.is_archived.is_(True))
                            .values(is_archived=False, updated_at=text("now()")))
    return done.rowcount > 0


def _take_back(conn, user_id: str, note_id: int, written_at: datetime) -> bool:
    """Archives a note an assistant wrote. False: it was changed after the write and stays (#495, #664)."""
    mine = (notes.c.id == note_id) & (notes.c.user_id == require_owner(user_id))
    note = conn.execute(select(notes.c.is_archived, notes.c.updated_at).where(mine).with_for_update()).first()
    if note and not note.is_archived and note.updated_at > written_at:
        return False
    conn.execute(notes.update().where(mine).values(is_archived=True, updated_at=text("now()")))
    return True


def _take_back_sync(user_id: str, note_id: str, written_at: datetime) -> bool:
    with get_engine().begin() as conn:
        return _take_back(conn, user_id, int(note_id), written_at)


# ── Идеи через MCP (ADR-0050) ──────────────────────────────────────────────────

IDEA_UNDO_DAYS = 7
IDEA_TAG = "идея"


def _tag_key(code: str) -> str:
    """Имя тега без эмодзи и регистра: «💡 Идея» → «идея». Сравнение строгое, не подстрокой (в отличие от _fuzzy_match_tag)."""
    from core.option_helper import strip_emoji
    return strip_emoji(code or "").strip().casefold()


def _idea_add_sync(user_id: str, title: str, date: Optional[str], extra_tags: List[str]) -> Dict:
    """Заметка + её теги + строка журнала — одной транзакцией. Теги только из существующих (читаются из базы, не из кеша),
    новых не создаём. → {outcome: created | no_idea_tag | unknown_tag, ...}."""
    parsed_date = None
    if date:
        try:
            parsed_date = datetime.strptime(date[:10], "%Y-%m-%d").date()
        except ValueError:
            parsed_date = None
    with get_engine().begin() as conn:
        codes = {r.id: r.code for r in conn.execute(select(note_tags.c.id, note_tags.c.code))}
        by_key = {_tag_key(code): (tid, code) for tid, code in codes.items()}
        idea = by_key.get(IDEA_TAG)
        if not idea:
            return {"outcome": "no_idea_tag"}
        picked = [idea]
        for raw in extra_tags:
            hit = by_key.get(_tag_key(raw))
            if hit is None:
                return {"outcome": "unknown_tag", "known": sorted(codes.values())}
            if hit not in picked:
                picked.append(hit)
        note_id = int(conn.execute(notes.insert().values(title=title, date=parsed_date, user_id=user_id)
                                   .returning(notes.c.id)).scalar_one())
        for tid, _code in picked:
            conn.execute(note_tag_map.insert().values(note_id=note_id, tag_id=tid))
        write_id = int(conn.execute(mcp_note_writes.insert().values(user_id=user_id, note_id=note_id)
                                    .returning(mcp_note_writes.c.id)).scalar_one())
    return {"outcome": "created", "note_id": note_id, "write_id": write_id, "tags": [c for _t, c in picked],
            "date": parsed_date.isoformat() if parsed_date else ""}


def _ideas_list_sync(user_id: str, limit: int) -> List[Dict]:
    """Последние не архивные заметки с тегом «идея», новые сверху: {id, text, date, tags}."""
    with get_engine().connect() as conn:
        tags = {r.id: r.code for r in conn.execute(select(note_tags.c.id, note_tags.c.code))}
        idea_ids = [tid for tid, code in tags.items() if _tag_key(code) == IDEA_TAG]
        if not idea_ids:
            return []
        rows = conn.execute(
            select(notes.c.id, notes.c.title, notes.c.date)
            .where(notes.c.user_id == user_id, notes.c.is_archived == False)  # noqa: E712
            .where(notes.c.id.in_(select(note_tag_map.c.note_id).where(note_tag_map.c.tag_id.in_(idea_ids))))
            .order_by(notes.c.date.desc().nulls_last(), notes.c.created_at.desc(), notes.c.id.desc())
            .limit(limit)).fetchall()
        ids = [r.id for r in rows]
        by_note: Dict[int, List[str]] = {i: [] for i in ids}
        if ids:
            for nid, tid in conn.execute(select(note_tag_map.c.note_id, note_tag_map.c.tag_id)
                                         .where(note_tag_map.c.note_id.in_(ids))):
                if tid in tags:
                    by_note[nid].append(tags[tid])
    return [{"id": int(r.id), "text": r.title or "", "date": r.date.isoformat() if r.date else "",
             "tags": sorted(by_note.get(r.id, []))} for r in rows]


def _idea_undo_sync(user_id: str, write_id: int) -> Dict:
    """Отмена идеи, записанной через MCP: заметка уходит в архив. Только строка журнала ЭТОЙ владелицы, не отменённая и не старше
    7 дней. outcome: undone | already_undone | not_found | expired."""
    with get_engine().begin() as conn:
        w = conn.execute(text(
            "SELECT id, note_id, undone_at, created_at, created_at < now() - make_interval(days => :d) AS old "
            "FROM mcp_note_writes WHERE id = :w AND user_id = :u FOR UPDATE"),
            {"w": write_id, "u": user_id, "d": IDEA_UNDO_DAYS}).first()
        if not w:
            return {"outcome": "not_found"}
        base = {"note_id": int(w.note_id)}
        if w.undone_at is not None:
            return {"outcome": "already_undone", **base}
        if w.old:
            return {"outcome": "expired", **base}
        if not _take_back(conn, user_id, int(w.note_id), w.created_at):
            return {"outcome": "changed", **base}
        conn.execute(text("UPDATE mcp_note_writes SET undone_at = now() WHERE id = :w"), {"w": write_id})
    return {"outcome": "undone", **base}


def idea_journal(user_id: str, before_id: Optional[int], limit: int) -> List[dict]:
    """The owner's journal of ideas written by an assistant, newest first, with the note as it is now (#495)."""
    j = mcp_note_writes
    q = (select(j.c.id, j.c.created_at, j.c.undone_at, notes.c.title, notes.c.is_archived, notes.c.updated_at)
         .select_from(j.outerjoin(notes, (notes.c.id == j.c.note_id) & (notes.c.user_id == j.c.user_id)))
         .where(j.c.user_id == require_owner(user_id), j.c.id < (before_id or 2 ** 62))
         .order_by(j.c.id.desc()).limit(limit))
    with get_engine().connect() as conn:
        return [dict(r._mapping) for r in conn.execute(q)]


# ── Public async API ───────────────────────────────────────────────────────────

class PgNotesRepo:
    async def add(
        self,
        text: str,
        tags: Optional[List[str]] = None,
        date: Optional[str] = None,
        user_id: str = "",
        body: Optional[str] = None,
        url: Optional[str] = None,
    ) -> Optional[str]:
        return await asyncio.to_thread(
            _add_sync, text, tags or [], date, user_id, body, url
        )

    async def get_all_tags(self) -> List[str]:
        return await asyncio.to_thread(_get_all_tags_sync)

    async def find_or_prepare_tag(self, raw: str) -> Tuple[str, bool]:
        return await asyncio.to_thread(_find_or_prepare_tag_sync, raw)

    async def find_older_than_days(
        self, user_id: str = "", days: int = 7
    ) -> List[Note]:
        return await asyncio.to_thread(_find_older_than_days_sync, user_id, days)

    async def list_recent(
        self, user_id: str = "", limit: int = 50
    ) -> List[Note]:
        return await asyncio.to_thread(_list_recent_sync, user_id, limit)

    async def search_by_tag(
        self, tag: str, user_id: str = ""
    ) -> List[Note]:
        return await asyncio.to_thread(_search_by_tag_sync, tag, user_id)

    async def search_by_title(
        self, hint: str, user_id: str = ""
    ) -> List[Note]:
        return await asyncio.to_thread(_search_by_title_sync, hint, user_id)

    async def find_for_edit(
        self, hint: str, user_id: str = ""
    ) -> Optional[Note]:
        return await asyncio.to_thread(_find_for_edit_sync, hint, user_id)

    async def update_tags(self, note_id: str, tags: List[str], user_id: str, *, hers: bool = True) -> None:
        await asyncio.to_thread(_update_tags_sync, note_id, tags, user_id, hers)

    async def tags_by_use(self, user_id: str) -> List[Tuple[int, str]]:
        return await asyncio.to_thread(_tags_by_use_sync, user_id)

    async def archive(self, note_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_archive_sync, note_id, user_id)

    async def get_own(self, note_id: str, user_id: str) -> Optional[Note]:
        return await asyncio.to_thread(_get_own_sync, note_id, user_id)

    async def archive_own(self, note_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_archive_own_sync, note_id, user_id)

    async def unarchive_own(self, note_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_unarchive_own_sync, note_id, user_id)

    async def take_back(self, user_id: str, note_id: str, written_at: datetime) -> bool:
        return await asyncio.to_thread(_take_back_sync, user_id, note_id, written_at)

    async def add_idea(self, user_id: str, title: str, date: Optional[str], tags: List[str]) -> Dict:
        return await asyncio.to_thread(_idea_add_sync, user_id, title, date, tags)

    async def list_ideas(self, user_id: str, limit: int) -> List[Dict]:
        return await asyncio.to_thread(_ideas_list_sync, user_id, limit)

    async def undo_idea(self, user_id: str, write_id: int) -> Dict:
        return await asyncio.to_thread(_idea_undo_sync, user_id, write_id)
