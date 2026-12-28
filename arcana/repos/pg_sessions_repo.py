"""arcana/repos/pg_sessions_repo.py — PostgreSQL adapter for 🃏 Расклады (Sessions).

Public methods are async (via asyncio.to_thread); callers receive plain dataclasses.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date as _date, datetime
from decimal import Decimal
from typing import Optional, List

from sqlalchemy import select, or_, func

from core.owner import require_owner
from sqlalchemy import text as sql
from arcana.repos import pg_practice_journal as journal
from arcana.repos import pg_practice_works as practice_works
from arcana.repos.sessions_repo import (
    TripletEntry, PrevSessionSnippet, SessionSearchResult,
)
from arcana.repos.sessions_tables import (
    sessions, session_outcome, session_category,
    payment_source as t_payment_source,
    engagement_type,
)
from sqlalchemy import text as _sql_text

from core.db import get_engine
from core.payment import source_label

logger = logging.getLogger("arcana.pg_sessions")


def _attach_titles(entries: "List[TripletEntry]", *, id_attr: str, title_attr: str,
                    table: str, user_id: str) -> None:
    """Заполнить <title_attr> у триплетов с непустым <id_attr> отдельным
    запросом к <table>(id, title). Таблица не джойнится в _select_sessions
    (FK works/rituals ломали бы sessions-only тестовые схемы). None при ошибке."""
    ids = {getattr(e, id_attr, None) for e in entries if getattr(e, id_attr, None)}
    if not ids:
        return
    try:
        # int_ids валидированы как int → безопасно интерполировать (и PG, и sqlite)
        int_ids = [int(x) for x in ids]
        in_clause = ",".join(str(i) for i in int_ids)
        with get_engine().connect() as conn:
            rows = conn.execute(
                _sql_text("SELECT id, title FROM %s WHERE id IN (%s) AND user_id = :owner" % (table, in_clause)),
                {"owner": require_owner(user_id)},
            ).fetchall()
        title_by_id = {str(r[0]): r[1] for r in rows}
        for e in entries:
            if getattr(e, id_attr, None):
                setattr(e, title_attr, title_by_id.get(str(getattr(e, id_attr))))
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("_attach_titles(%s) failed: %s", table, exc)


def _attach_work_titles(entries: "List[TripletEntry]", user_id: str) -> None:
    """#10: work_title у триплетов с work_id. #84: и ritual_title у ritual_id."""
    _attach_titles(entries, id_attr="work_id", title_attr="work_title", table="works", user_id=user_id)
    _attach_titles(entries, id_attr="ritual_id", title_attr="ritual_title", table="rituals", user_id=user_id)

# ── Code maps ─────────────────────────────────────────────────────────────────

_OUTCOME_TO_CODE = {
    "⏳ не проверено": "unverified",
    "〰️ частично":    "partial",
    "❌ нет":          "no",
    "❌ не сбылось":   "no",
    "✅ да":           "yes",
    "✅ сбылось":      "yes",
    # pass-through
    "unverified": "unverified",
    "partial":    "partial",
    "no":         "no",
    "yes":        "yes",
}

_SESSION_TYPE_TO_CODE = {
    "личный":       "personal",
    "🌟 личный":    "personal",
    "клиентский":   "client",
    "🤝 клиентский":"client",
}

_PAYMENT_TO_CODE = {
    "💳 карта":    "card",
    "💵 наличные": "cash",
    "🔄 бартер":   "barter",
    "карта":       "card",
    "наличные":    "cash",
    "бартер":      "barter",
}


def _code_for(mapping: dict, raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    return mapping.get(raw.lower().strip()) or mapping.get(raw.strip())


def _resolve(conn, table, code: Optional[str]) -> Optional[int]:
    if not code:
        return None
    row = conn.execute(
        select(table.c.id).where(table.c.code == code)
    ).fetchone()
    if row is None:
        logger.warning("FK lookup: code %r not found in %s", code, table.name)
    return row[0] if row else None


def _resolve_client_id(conn, client_id: Optional[str]) -> Optional[int]:
    if not client_id:
        return None
    try:
        return int(client_id)
    except (ValueError, TypeError):
        logger.warning("sessions: invalid client_id %r", client_id)
        return None


# ── Row mappers ───────────────────────────────────────────────────────────────

def _row_to_triplet(row) -> TripletEntry:
    cid = str(row.client_id) if row.client_id else None
    d = row.occurred_at
    date_str = d.strftime("%Y-%m-%d") if d else ""
    cat_emoji = getattr(row, "category_emoji", None) or ""
    cat_label = getattr(row, "category_label_col", None) or ""
    category_display = f"{cat_emoji} {cat_label}".strip() if cat_label else ""
    return TripletEntry(
        id=str(row.id),
        question=row.question or row.title or "",
        cards=row.cards or "",
        interpretation=row.interpretation or "",
        deck=row.deck or "Уэйт",
        session_name=row.session_name or "",
        client_id=cid,
        date=date_str,
        outcome=row.outcome_code or "unverified",
        amount=row.amount or Decimal("0"),
        paid=row.paid or Decimal("0"),
        category_id=row.category_id if row.category_id else None,
        category_display=category_display,
        subject_id=row.subject_id if getattr(row, "subject_id", None) else None,
        area=row.area or "",
        triplet_summary=row.triplet_summary or "",
        session_summary=row.session_summary or "",
        theme_summary=getattr(row, "theme_summary", None) or "",
        barter_what=row.barter_what or "",
        bottom_card=row.bottom_card or "",
        photo_url=row.photo_url or None,
        user_id=getattr(row, "user_id", None) or "",
        payment_source=source_label(getattr(row, "payment_code", None)),  # #7
        work_id=str(row.work_id) if getattr(row, "work_id", None) else None,   # #10
        work_title=getattr(row, "work_title", None) or None,                    # #10
        ritual_id=str(row.ritual_id) if getattr(row, "ritual_id", None) else None,  # #84
        ritual_title=getattr(row, "ritual_title", None) or None,                    # #84
    )


def _row_to_snippet(row) -> PrevSessionSnippet:
    interp = row.interpretation or ""
    d = row.occurred_at
    date_str = d.strftime("%Y-%m-%d") if d else ""
    return PrevSessionSnippet(
        date=date_str,
        question=row.question or row.title or "",
        cards=row.cards or "",
        interpretation_excerpt=interp[:300] + ("..." if len(interp) > 300 else ""),
    )


def _row_to_search_result(row) -> SessionSearchResult:
    d = row.occurred_at
    date_str = d.strftime("%Y-%m-%d") if d else ""
    cards = row.cards or ""
    cat_emoji = getattr(row, "category_emoji", None) or ""
    cat_label = getattr(row, "category_label_col", None) or ""
    category_display = f"{cat_emoji} {cat_label}".strip() if cat_label else ""
    return SessionSearchResult(
        date=date_str,
        theme=row.question or row.title or "—",
        category_name=category_display,
        area_name=row.area or "",
        cards_short=(cards[:80] + "…") if len(cards) > 80 else cards,
    )


def _select_sessions():
    return (
        select(
            sessions.c.id,
            sessions.c.title,
            sessions.c.question,
            sessions.c.cards,
            sessions.c.interpretation,
            sessions.c.triplet_summary,
            sessions.c.session_summary,
            sessions.c.theme_summary,
            sessions.c.bottom_card,
            sessions.c.session_name,
            sessions.c.category_id,
            sessions.c.subject_id,
            sessions.c.area,
            sessions.c.deck,
            sessions.c.occurred_at,
            sessions.c.amount,
            sessions.c.paid,
            sessions.c.barter_what,
            sessions.c.photo_url,
            sessions.c.client_id,
            sessions.c.user_id,
            sessions.c.work_id,
            sessions.c.ritual_id,
            session_outcome.c.code.label("outcome_code"),
            session_category.c.emoji.label("category_emoji"),
            session_category.c.label.label("category_label_col"),
            t_payment_source.c.code.label("payment_code"),   # #7: Источник оплаты
        )
        .outerjoin(session_outcome, sessions.c.outcome_id == session_outcome.c.id)
        .outerjoin(session_category, sessions.c.category_id == session_category.c.id)
        .outerjoin(t_payment_source, sessions.c.payment_src_id == t_payment_source.c.id)
        .where(sessions.c.archived == False)
        .order_by(sessions.c.occurred_at.desc().nullslast())
    )


# ── Adapter ───────────────────────────────────────────────────────────────────

class PgSessionsRepo:

    def _create_sync(
        self,
        title: str,
        occurred_at: Optional[_date],
        question: str,
        cards: str,
        interpretation: str,
        triplet_summary: str,
        bottom_card: str,
        session_name: str,
        area: str,
        deck: str,
        amount: float,
        paid: float,
        session_type: str,
        payment_source: Optional[str],
        outcome_code: str,
        client_id: Optional[str],
        user_id: str,
        category_id: Optional[int] = None,
        subject_id: Optional[int] = None,
    ) -> Optional[str]:
        args = {k: v for k, v in locals().items() if k != "self"}
        with get_engine().begin() as conn:
            return self._create_in(conn, **args)

    def _create_in(
        self, conn, *, title, occurred_at, question, cards, interpretation, triplet_summary, bottom_card, session_name,
        area, deck, amount, paid, session_type, payment_source, outcome_code, client_id, user_id,
        category_id=None, subject_id=None,
    ) -> Optional[str]:
        type_code    = _code_for(_SESSION_TYPE_TO_CODE, session_type)
        pay_code     = _code_for(_PAYMENT_TO_CODE,      payment_source)

        type_id    = _resolve(conn, engagement_type,   type_code)
        pay_id     = _resolve(conn, t_payment_source,  pay_code)
        outcome_id = _resolve(conn, session_outcome,   outcome_code)
        cid_int    = _resolve_client_id(conn, client_id)

        row = conn.execute(
            sessions.insert().values(
                title=title or question or "Сеанс",
                occurred_at=occurred_at,
                question=question or None,
                cards=cards or None,
                interpretation=interpretation[:4000] if interpretation else None,
                triplet_summary=triplet_summary[:2000] if triplet_summary else None,
                bottom_card=bottom_card or None,
                session_name=session_name or None,
                category_id=category_id,
                subject_id=subject_id,
                area=area or None,
                deck=deck or None,
                amount=Decimal(str(amount)) if amount else Decimal("0"),
                paid=Decimal(str(paid)) if paid else Decimal("0"),
                type_id=type_id,
                payment_src_id=pay_id,
                outcome_id=outcome_id,
                client_id=cid_int,
                user_id=user_id or None,
            ).returning(sessions.c.id)
        ).fetchone()
        return str(row[0]) if row else None

    # ── actions of the practice (ADR-0083) ───────────────────────────────────

    # the money is part of it: a reading sent again with a sum added must not lose the sum
    _SAME = ("client_id", "occurred_at", "question", "cards", "bottom_card", "deck", "session_name",
             "amount", "paid", "payment_src_id")

    def _record_sync(self, args) -> Optional[tuple]:
        user_id = require_owner(args["user_id"])
        same = self._SAME + (() if args["cards"] else ("interpretation",))
        with get_engine().begin() as conn:
            journal.lock(conn, user_id, "session_add")
            new_id = self._create_in(conn, **args)
            if new_id is None:
                return None
            old = journal.twin(conn, "sessions", int(new_id), same, "AND NOT o.archived")
            if old is not None:
                conn.execute(sessions.delete().where(sessions.c.id == int(new_id), sessions.c.user_id == user_id))
                return str(old), 0
            return new_id, journal.added(conn, user_id, "session_add", "sessions", int(new_id))

    async def record(self, **args) -> Optional[tuple]:
        """(session id, journal id); journal id 0: the same reading was already there."""
        return await asyncio.to_thread(self._record_sync, args)

    def _note_work_sync(self, record_ids: list, work_id: str, user_id: str, done_write: int) -> None:
        with get_engine().begin() as conn:
            practice_works.note_in(conn, "sessions", record_ids, int(work_id), user_id, done_write)

    async def note_work(self, record_ids: list, work_id: str, user_id: str, done_write: int = 0) -> None:
        await asyncio.to_thread(self._note_work_sync, record_ids, work_id, user_id, done_write)

    def _closed_work_sync(self, record_id: str, user_id: str) -> Optional[int]:
        with get_engine().connect() as conn:
            return practice_works.closed_in(conn, "sessions", int(record_id), require_owner(user_id))

    async def closed_work(self, record_id: str, user_id: str) -> Optional[int]:
        """The «done» to take back after this record was removed; None: leave the work as it is."""
        return await asyncio.to_thread(self._closed_work_sync, record_id, user_id)

    def _remove_in(self, conn, session_id: int, user_id: str) -> None:
        """Archive; a work that was made only for archived readings goes with them."""
        work_id = conn.execute(
            sessions.update().where(sessions.c.id == session_id, sessions.c.user_id == require_owner(user_id))
            .values(archived=True).returning(sessions.c.work_id)).scalar()
        if work_id is None:
            return
        conn.execute(sql(
            "UPDATE works SET status_id = (SELECT id FROM work_status WHERE code = 'archived'), updated_at = now() "
            "WHERE id = :w AND user_id = :u "
            "AND EXISTS (SELECT 1 FROM practice_writes p WHERE p.user_id = :u AND p.kind = 'session_work' "
            "            AND p.after->>'work' = CAST(:w AS text) AND coalesce(p.after->>'created', 'true') = 'true') "
            "AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.user_id = :u AND s.work_id = :w AND NOT s.archived)"),
            {"w": work_id, "u": user_id})

    async def undo_saved(self, write_id: int, user_id: str) -> tuple:
        """One saved reading, or all readings of one send (`note_batch`). (outcome, removed session ids)."""
        ids = await asyncio.to_thread(self._batch_sync, write_id, user_id)
        outcomes, removed = [], []
        for write_id in ids:
            # linking a work, a photo, summaries and the theme's person come after the save and are not an edit
            outcome, row_id, after = await journal.undo_add(
                write_id, user_id, "session_add", "sessions", self._remove_in,
                ignore=("updated_at", "work_id", "ritual_id", "photo_url", "session_summary", "theme_summary",
                        "subject_id"))
            outcomes.append(outcome)
            if outcome == journal.UNDONE:
                removed.append(str(row_id))
        if journal.UNDONE in outcomes and journal.CHANGED in outcomes:
            return "partial", removed
        for wanted in (journal.UNDONE, journal.CHANGED, journal.ALREADY_UNDONE, journal.EXPIRED):
            if wanted in outcomes:
                return wanted, removed
        return journal.NOT_FOUND, removed

    def _batch_sync(self, write_id: int, user_id: str) -> list:
        with get_engine().connect() as conn:
            writes = conn.execute(sql(
                "SELECT after->'writes' FROM practice_writes WHERE id = :i AND user_id = :u AND kind = 'session_batch'"),
                {"i": write_id, "u": require_owner(user_id)}).scalar()
        return [int(i) for i in writes] if writes else [write_id]

    def _note_batch_sync(self, write_ids: list, user_id: str) -> int:
        with get_engine().begin() as conn:
            return journal.note(conn, user_id, "session_batch", 0, {"writes": list(write_ids)})

    async def note_batch(self, write_ids: list, user_id: str) -> int:
        """One journal id that stands for exactly these writes: what one message saved."""
        return await asyncio.to_thread(self._note_batch_sync, write_ids, user_id)

    def _find_by_id_sync(self, session_id: str, user_id: str) -> Optional[TripletEntry]:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return None
        with get_engine().connect() as conn:
            row = conn.execute(
                _select_sessions().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id))
            ).fetchone()
        if not row:
            return None
        entry = _row_to_triplet(row)
        _attach_work_titles([entry], user_id)
        return entry

    def _list_by_client_sync(self, client_id: str, user_id: str) -> List[PrevSessionSnippet]:
        cid_int = _resolve_client_id(None, client_id)
        if cid_int is None:
            return []
        stmt = _select_sessions().where(sessions.c.client_id == cid_int, sessions.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_snippet(r) for r in rows]

    def _list_all_sync(
        self,
        user_id: str,
        outcome_filter: Optional[str],
    ) -> List[TripletEntry]:
        stmt = _select_sessions()
        stmt = stmt.where(sessions.c.user_id == require_owner(user_id))
        if outcome_filter:
            code = _code_for(_OUTCOME_TO_CODE, outcome_filter) or outcome_filter
            stmt = stmt.where(session_outcome.c.code == code)
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_triplet(r) for r in rows]

    def _list_all_owners_sync(self) -> List[TripletEntry]:
        with get_engine().connect() as conn:
            rows = conn.execute(_select_sessions()).fetchall()
        return [_row_to_triplet(r) for r in rows]

    async def list_all_owners(self) -> List[TripletEntry]:
        """Every owner's spreads: for a maintenance job that rebuilds an index, never for a reply to somebody."""
        return await asyncio.to_thread(self._list_all_owners_sync)

    def _search_sync(
        self,
        keywords: List[str],
        user_id: str,
        limit: int,
    ) -> List[SessionSearchResult]:
        if not keywords:
            return []
        stmt = _select_sessions()
        stmt = stmt.where(sessions.c.user_id == require_owner(user_id))
        filters = [
            or_(
                sessions.c.title.ilike(f"%{kw}%"),
                sessions.c.question.ilike(f"%{kw}%"),
                sessions.c.cards.ilike(f"%{kw}%"),
            )
            for kw in keywords
        ]
        for f in filters:
            stmt = stmt.where(f)
        stmt = stmt.limit(max(1, min(limit, 100)))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_search_result(r) for r in rows]

    def _update_interp_sync(
        self, session_id: str, interpretation: str, summary: str, user_id: str
    ) -> None:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return
        vals = {"interpretation": interpretation[:4000] if interpretation else None}
        if summary:
            vals["triplet_summary"] = summary[:2000]
        with get_engine().begin() as conn:
            conn.execute(sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(**vals))

    def _update_cards_sync(
        self, session_id: str, cards: str, bottom_card: Optional[str], user_id: str
    ) -> None:
        """Правка КАРТ триплета. cards — каноническая EN-строка (как в add).
        bottom_card=None → не трогаем дно; "" → очищаем."""
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return
        vals = {"cards": cards or None}
        if bottom_card is not None:
            vals["bottom_card"] = bottom_card or None
        with get_engine().begin() as conn:
            conn.execute(sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(**vals))

    def _set_outcome_sync(self, session_id: str, outcome_code: str, user_id: str) -> bool:
        code = _code_for(_OUTCOME_TO_CODE, outcome_code) or outcome_code
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            oid = _resolve(conn, session_outcome, code)
            if oid is None:
                logger.warning("set_outcome: unknown code %r", outcome_code)
                return False
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(outcome_id=oid)
            )
        return res.rowcount > 0

    def _set_photo_sync(self, session_id: str, url: str, user_id: str) -> bool:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(photo_url=url or None)
            )
        return res.rowcount > 0

    def _update_summary_sync(self, session_id: str, summary: str, user_id: str) -> None:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return
        with get_engine().begin() as conn:
            conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id))
                .values(triplet_summary=summary[:2000] if summary else None)
            )

    def _set_session_summary_sync(self, session_id: str, summary: str, user_id: str) -> bool:
        """Пишет общее саммари сессии на якорный (первый) триплет (#162)."""
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id))
                .values(session_summary=(summary or None) and summary[:4000])
            )
        return res.rowcount > 0

    def _clear_session_summary_sync(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> int:
        """Сбрасывает session_summary на всех триплетах сессии (стало устаревшим
        после правки/удаления триплета) → миниап предложит регенерацию (#162)."""
        if not session_name:
            return 0
        cond = sessions.c.session_name == session_name
        if client_id:
            try:
                cond = cond & (sessions.c.client_id == int(client_id))
            except (ValueError, TypeError):
                cond = cond & (sessions.c.client_id.is_(None))
        else:
            cond = cond & (sessions.c.client_id.is_(None))
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(cond, sessions.c.user_id == require_owner(user_id)).values(session_summary=None)
            )
        return res.rowcount or 0

    @staticmethod
    def _theme_group_cond(session_name: str, client_id: Optional[str]):
        """WHERE для ТЕМЫ (session_name ilike + client) — кросс-дневная группа."""
        cond = sessions.c.session_name.ilike(session_name.strip())
        if client_id:
            try:
                cond = cond & (sessions.c.client_id == int(client_id))
            except (ValueError, TypeError):
                cond = cond & (sessions.c.client_id.is_(None))
        else:
            cond = cond & (sessions.c.client_id.is_(None))
        return cond

    def _set_theme_summary_sync(self, session_id: str, summary: str, user_id: str) -> bool:
        """Пишет кросс-дневную сводку ТЕМЫ на якорный триплет группы (#165)."""
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id))
                .values(theme_summary=(summary or None) and summary[:4000])
            )
        return res.rowcount > 0

    def _clear_theme_summary_sync(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> int:
        """Сбрасывает theme_summary на всех триплетах ТЕМЫ — после пополнения
        группы сводка устарела, миниап предложит «Сгенерировать» (#165)."""
        if not session_name:
            return 0
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update()
                .where(self._theme_group_cond(session_name, client_id), sessions.c.user_id == require_owner(user_id))
                .values(theme_summary=None)
            )
        return res.rowcount or 0

    def _session_group_exists_sync(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> bool:
        """Существует ли ТЕМА (session_name ilike + client) хотя бы одной строкой.
        Используется до сохранения новой отправки, чтобы понять — пополняем ли
        существующую тему (тогда её theme_summary надо обнулить), #165."""
        if not session_name:
            return False
        cond = self._theme_group_cond(session_name, client_id)
        cond = cond & (sessions.c.user_id == require_owner(user_id))
        stmt = select(sessions.c.id).where(cond).limit(1)
        with get_engine().connect() as conn:
            return conn.execute(stmt).first() is not None

    def _list_by_slug_sync(self, slug: str, user_id: str) -> List[TripletEntry]:
        """Load all sessions and filter by slug (session_name__client_id|self)."""
        all_entries = self._list_all_sync(user_id, None)
        from core.session_cache import slugify as _slugify
        result = []
        for e in all_entries:
            if e.session_name:
                entry_slug = f"{_slugify(e.session_name)}__{e.client_id or 'self'}"
            else:
                entry_slug = e.id
            if entry_slug == slug:
                result.append(e)
        _attach_work_titles(result, user_id)
        return result

    def _list_by_subject_sync(self, subject_id: int, user_id: str) -> List[TripletEntry]:
        """Все сессии, привязанные к теме (subject_id) — за ВСЁ время, поперёк
        любых формулировок session_name (#189)."""
        all_entries = self._list_all_sync(user_id, None)
        result = [e for e in all_entries if e.subject_id == subject_id]
        _attach_work_titles(result, user_id)
        return result

    def _list_by_ritual_sync(self, ritual_id: str, user_id: str) -> List[TripletEntry]:
        """#84: все триплеты, привязанные к записи ритуала (sessions.ritual_id)."""
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return []
        stmt = _select_sessions().where(sessions.c.ritual_id == rid)
        stmt = stmt.where(sessions.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_triplet(r) for r in rows]

    def _archive_sync(self, session_id: str, user_id: str) -> bool:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(archived=True)
            )
        return res.rowcount > 0

    def _canonical_session_name_sync(
        self, name: str, client_id: Optional[str], user_id: str
    ) -> str:
        """Return the earliest-used spelling of session_name for merge dedup."""
        if not name:
            return name
        target = name.strip().lower()
        cid_int = _resolve_client_id(None, client_id) if client_id else None
        stmt = (
            select(sessions.c.session_name, sessions.c.occurred_at)
            .where(sessions.c.session_name.ilike(target))
        )
        if cid_int is not None:
            stmt = stmt.where(sessions.c.client_id == cid_int)
        else:
            stmt = stmt.where(sessions.c.client_id.is_(None))
        stmt = stmt.where(sessions.c.user_id == require_owner(user_id))
        stmt = stmt.order_by(sessions.c.occurred_at.asc().nullsfirst()).limit(1)
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
        return (row[0] or name) if row else name

    # ── Public async interface ────────────────────────────────────────────────

    async def create(
        self,
        title: str = "",
        occurred_at: Optional[_date] = None,
        question: str = "",
        cards: str = "",
        interpretation: str = "",
        triplet_summary: str = "",
        bottom_card: str = "",
        session_name: str = "",
        area: str = "",
        deck: str = "",
        amount: float = 0,
        paid: float = 0,
        session_type: str = "Личный",
        payment_source: Optional[str] = None,
        outcome_code: str = "unverified",
        client_id: Optional[str] = None,
        user_id: str = "",
        category_id: Optional[int] = None,
        subject_id: Optional[int] = None,
    ) -> Optional[str]:
        return await asyncio.to_thread(
            self._create_sync,
            title, occurred_at, question, cards, interpretation,
            triplet_summary, bottom_card, session_name,
            area, deck, amount, paid, session_type, payment_source,
            outcome_code, client_id, user_id, category_id, subject_id,
        )

    async def find_by_id(self, session_id: str, user_id: str) -> Optional[TripletEntry]:
        return await asyncio.to_thread(self._find_by_id_sync, session_id, user_id)

    async def list_by_client(self, client_id: str, user_id: str) -> List[PrevSessionSnippet]:
        return await asyncio.to_thread(self._list_by_client_sync, client_id, user_id)

    async def list_all(
        self,
        user_id: str = "",
        outcome_filter: Optional[str] = None,
    ) -> List[TripletEntry]:
        return await asyncio.to_thread(
            self._list_all_sync, user_id, outcome_filter
        )

    async def search(
        self,
        keywords: List[str],
        user_id: str = "",
        limit: int = 10,
    ) -> List[SessionSearchResult]:
        return await asyncio.to_thread(
            self._search_sync, keywords, user_id, limit
        )

    async def update_interpretation(
        self, session_id: str, interpretation: str, summary: str, user_id: str) -> None:
        await asyncio.to_thread(
            self._update_interp_sync, session_id, interpretation, summary, user_id)

    async def update_cards(
        self, session_id: str, cards: str, bottom_card: Optional[str], user_id: str) -> None:
        await asyncio.to_thread(
            self._update_cards_sync, session_id, cards, bottom_card, user_id)

    async def set_photo_url(self, session_id: str, url: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_photo_sync, session_id, url, user_id)

    async def update_summary(self, session_id: str, summary: str, user_id: str) -> None:
        await asyncio.to_thread(self._update_summary_sync, session_id, summary, user_id)

    async def set_session_summary(self, session_id: str, summary: str, user_id: str) -> bool:
        return await asyncio.to_thread(
            self._set_session_summary_sync, session_id, summary, user_id)

    async def clear_session_summary(
        self, session_name: str, client_id: Optional[str], user_id: str) -> int:
        return await asyncio.to_thread(
            self._clear_session_summary_sync, session_name, client_id, user_id)

    async def set_theme_summary(self, session_id: str, summary: str, user_id: str) -> bool:
        return await asyncio.to_thread(
            self._set_theme_summary_sync, session_id, summary, user_id)

    async def clear_theme_summary(
        self, session_name: str, client_id: Optional[str], user_id: str) -> int:
        return await asyncio.to_thread(
            self._clear_theme_summary_sync, session_name, client_id, user_id)

    async def session_group_exists(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> bool:
        return await asyncio.to_thread(
            self._session_group_exists_sync, session_name, client_id, user_id
        )

    async def list_by_slug(
        self, slug: str, user_id: str = ""
    ) -> List[TripletEntry]:
        return await asyncio.to_thread(self._list_by_slug_sync, slug, user_id)

    async def list_by_ritual(
        self, ritual_id: str, user_id: str = "",
    ) -> "List[TripletEntry]":
        return await asyncio.to_thread(self._list_by_ritual_sync, ritual_id, user_id)

    async def list_by_subject(
        self, subject_id: int, user_id: str = ""
    ) -> List[TripletEntry]:
        return await asyncio.to_thread(self._list_by_subject_sync, subject_id, user_id)

    async def set_outcome(self, session_id: str, outcome_code: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_outcome_sync, session_id, outcome_code, user_id)

    async def archive(self, session_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._archive_sync, session_id, user_id)

    def _set_work_id_sync(self, session_id: str, work_id: str, user_id: str) -> bool:
        try:
            sid = int(session_id)
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(work_id=wid)
            )
        return res.rowcount > 0

    async def set_work_id(self, session_id: str, work_id: str, user_id: str) -> bool:
        """Привязать расклад к Работе (#151): set work_id."""
        return await asyncio.to_thread(self._set_work_id_sync, session_id, work_id, user_id)

    def _set_ritual_id_sync(self, session_id: str, ritual_id: str, user_id: str) -> bool:
        try:
            sid = int(session_id)
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(ritual_id=rid)
            )
        return res.rowcount > 0

    async def set_ritual_id(self, session_id: str, ritual_id: str, user_id: str) -> bool:
        """Привязать расклад-просмотр к ритуалу (#84): set ritual_id."""
        return await asyncio.to_thread(self._set_ritual_id_sync, session_id, ritual_id, user_id)

    def _get_mode_category_for_client_sync(self, client_id: str, user_id: str):
        """SELECT mode (category_id, category_code) for client — anchor (#174)."""
        cid_int = _resolve_client_id(None, client_id)
        if cid_int is None:
            return (None, None)
        with get_engine().connect() as conn:
            row = conn.execute(
                select(
                    sessions.c.category_id,
                    session_category.c.code,
                    func.count().label("n"),
                )
                .outerjoin(
                    session_category,
                    sessions.c.category_id == session_category.c.id,
                )
                .where(sessions.c.client_id == cid_int)
                .where(sessions.c.user_id == require_owner(user_id))
                .where(sessions.c.category_id.isnot(None))
                .group_by(sessions.c.category_id, session_category.c.code)
                .order_by(func.count().desc())
                .limit(1)
            ).fetchone()
        return (row[0], row[1]) if row else (None, None)

    async def get_mode_category_for_client(self, client_id: str, user_id: str):
        """Returns (category_id, category_code) tuple (#174)."""
        return await asyncio.to_thread(self._get_mode_category_for_client_sync, client_id, user_id)

    def _resolve_category_code_sync(self, code: str) -> Optional[int]:
        with get_engine().connect() as conn:
            return _resolve(conn, session_category, code)

    async def resolve_category_code(self, code: str) -> Optional[int]:
        return await asyncio.to_thread(self._resolve_category_code_sync, code)

    def _set_subject_sync(self, page_ids: List[str], subject_id: int, user_id: str) -> int:
        ids = []
        for pid in page_ids:
            try:
                ids.append(int(pid))
            except (ValueError, TypeError):
                continue
        if not ids:
            return 0
        with get_engine().begin() as conn:
            res = conn.execute(
                sessions.update()
                .where(sessions.c.id.in_(ids), sessions.c.user_id == require_owner(user_id))
                .values(subject_id=subject_id)
            )
        return res.rowcount or 0

    async def set_subject(self, page_ids: List[str], subject_id: int, user_id: str) -> int:
        return await asyncio.to_thread(self._set_subject_sync, page_ids, subject_id, user_id)

    def _group_subject_id_sync(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> Optional[int]:
        """Уже подтверждённый subject_id для этой ТЕМЫ (session_name+client),
        если хоть одна строка группы его несёт — новые отправки наследуют
        молча, без повторного вопроса боту (#189)."""
        if not session_name:
            return None
        cond = self._theme_group_cond(session_name, client_id) & sessions.c.subject_id.isnot(None)
        cond = cond & (sessions.c.user_id == require_owner(user_id))
        stmt = select(sessions.c.subject_id).where(cond).limit(1)
        with get_engine().connect() as conn:
            row = conn.execute(stmt).first()
        return int(row[0]) if row and row[0] is not None else None

    async def group_subject_id(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> Optional[int]:
        return await asyncio.to_thread(
            self._group_subject_id_sync, session_name, client_id, user_id
        )

    def _recent_areas_for_subject_sync(self, subject_id: int, user_id: str, limit: int) -> List[str]:
        """Последние (по occurred_at desc) непустые area темы, без повторов
        подряд — контекстная подсказка для area-классификатора (#190). НЕ
        анкер: используется только как best-guess при отсутствии явного
        триггера в самом вопросе, см. arcana/handlers/sessions.py."""
        stmt = (
            select(sessions.c.area)
            .where(sessions.c.subject_id == subject_id)
            .where(sessions.c.user_id == require_owner(user_id))
            .where(sessions.c.area.isnot(None))
            .where(sessions.c.area != "")
            .order_by(sessions.c.occurred_at.desc().nullslast(), sessions.c.id.desc())
            .limit(20)
        )
        with get_engine().connect() as conn:
            rows = [r[0] for r in conn.execute(stmt)]
        out: List[str] = []
        for a in rows:
            if a not in out:
                out.append(a)
            if len(out) >= limit:
                break
        return out

    async def recent_areas_for_subject(self, subject_id: int, user_id: str, limit: int = 3) -> List[str]:
        return await asyncio.to_thread(self._recent_areas_for_subject_sync, subject_id, user_id, limit)

    def _set_props_sync(self, session_id: str, fields: dict, user_id: str) -> bool:
        try:
            sid = int(session_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            vals = {}
            q = fields.get("question")
            if q is not None:
                vals["question"] = str(q)
            ar = fields.get("area")
            if ar is not None:
                vals["area"] = str(ar)
            cid = fields.get("client_id")
            if cid is not None:
                resolved = _resolve_client_id(conn, cid)
                if resolved is not None:
                    vals["client_id"] = resolved
            tc = fields.get("type_code")
            if tc:
                tid = _resolve(conn, engagement_type, tc)
                if tid:
                    vals["type_id"] = tid
            cat_code = fields.get("category_code")
            if cat_code:
                cat_id = _resolve(conn, session_category, cat_code)
                if cat_id:
                    vals["category_id"] = cat_id
            app = fields.get("append_interpretation")
            if app:
                row = conn.execute(
                    select(sessions.c.interpretation).where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id))
                ).fetchone()
                cur = (row[0] if row and row[0] else "") or ""
                combined = (cur + "\n" + str(app)).strip() if cur else str(app)
                vals["interpretation"] = combined[:4000]
            if not vals:
                return False
            res = conn.execute(
                sessions.update().where(sessions.c.id == sid, sessions.c.user_id == require_owner(user_id)).values(**vals)
            )
        return res.rowcount > 0

    async def set_props(self, session_id: str, user_id: str, **fields) -> bool:
        """Обновить поля расклада (reply-правка #156; переиспользуемо #154).

        Поля: question (Тема), area (Область), append_interpretation (Трактовка,
        дописать), client_id + type_code='client' (привязка клиента).
        """
        return await asyncio.to_thread(self._set_props_sync, session_id, fields, user_id)

    async def canonical_session_name(
        self, name: str, client_id: Optional[str], user_id: str
    ) -> str:
        return await asyncio.to_thread(
            self._canonical_session_name_sync, name, client_id, user_id
        )
