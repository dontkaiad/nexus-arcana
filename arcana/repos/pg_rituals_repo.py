"""arcana/repos/pg_rituals_repo.py — PostgreSQL adapter for 🕯️ Ритуалы.

Uses SQLAlchemy Core (synchronous psycopg2) wrapped in asyncio.to_thread so
public methods are async and drop-in compatible with the Notion-backed RitualsRepo.
Callers receive plain Ritual dataclasses.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, List

from sqlalchemy import select
from sqlalchemy.engine import Connection

from core.owner import require_owner
from arcana.repos import pg_practice_journal as journal
from arcana.repos import pg_practice_works as practice_works
from arcana.repos.rituals_repo import Ritual
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo
from arcana.repos.rituals_tables import (
    engagement_type,
    magical_purpose,
    outcome_status,
    payment_source as t_payment_source,
    ritual_place,
    rituals,
)
from core.db import get_engine
from sqlalchemy import text as _sql_text


def _work_title(conn, work_id: Optional[str], user_id: str) -> Optional[str]:
    """SELECT title FROM works WHERE id = work_id. None при любой ошибке
    (нет таблицы works в тестовой схеме, битый id и т.п.)."""
    if not work_id:
        return None
    try:
        row = conn.execute(
            _sql_text("SELECT title FROM works WHERE id = :wid AND user_id = :u"),
            {"wid": int(work_id), "u": require_owner(user_id)},
        ).fetchone()
        return row[0] if row else None
    except Exception:
        return None
from core.payment import source_label

logger = logging.getLogger("arcana.pg_rituals")

# ── Code → display label maps (for miniapp serializers) ──────────────────────

CODE_TO_GOAL = {
    "attract": "🧲 Привлечение",
    "protect": "🛡️ Защита",
    "cleanse": "🌊 Очищение",
    "love": "💕 Любовь",
    "finance": "💰 Финансы",
    "destruct_return": "💀 Деструктив",
    "cut_off": "⚔️ Развязка",
    "love_bind": "💘 Приворот",
    "other": "🔮 Другое",
}

CODE_TO_PLACE = {
    "home": "🏠 Дома",
    "forest": "🌲 Лес",
    "graveyard": "✝️ Погост",
    "crossroad": "🛤️ Перекрёсток",
    "church": "⛪ Церковь",
    "water": "🌊 Водоём",
    "field": "🌾 Поле",
    "other": "📍 Другое",
}

CODE_TO_RESULT = {
    "unverified": "⏳ Не проверено",
    "partial": "〰️ Частично",
    "negative": "❌ Не сработало",
    "positive": "✅ Сработало",
}

CODE_TO_TYPE = {
    "personal": "👤 Личный",
    "client": "🤝 Клиентский",
}

# ── Label → code maps (callers pass Russian labels; PG stores codes) ──────────

# ritual_type: "Личный" / "Клиентский" (from handler)
_TYPE_TO_CODE = {
    "личный":      "personal",
    "клиентский":  "client",
    "клиентская":  "client",  # gender drift tolerance
}

# goal: lowercase Russian (from LLM parser)
_GOAL_TO_CODE = {
    "привлечение": "attract",
    "защита":      "protect",
    "очищение":    "cleanse",
    "любовь":      "love",
    "финансы":     "finance",
    "деструктив":  "destruct_return",
    "развязка":    "cut_off",
    "приворот":    "love_bind",
    "другое":      "other",
}

# place: lowercase Russian (from LLM parser). Canonical labels + colloquial
# synonyms so the parser resolves «кладбище»/«озеро»/«храм» too — same synonym
# set the Arcana router keys off (see core/ritual_places.py).
_PLACE_TO_CODE = {
    "дома":         "home",
    "дом":          "home",
    "лес":          "forest",
    "роща":         "forest",
    "чаща":         "forest",
    "погост":       "graveyard",
    "кладбище":     "graveyard",
    "могила":       "graveyard",
    "перекрёсток":  "crossroad",
    "перекресток":  "crossroad",
    "распутье":     "crossroad",
    "церковь":      "church",
    "храм":         "church",
    "часовня":      "church",
    "водоём":       "water",
    "водоем":       "water",
    "озеро":        "water",
    "пруд":         "water",
    "речка":        "water",
    "река":         "water",
    "поле":         "field",
    "луг":          "field",
    "другое":       "other",
}

# payment_source: display label with emoji (from PAYMENT_SOURCE_MAP)
_PAYMENT_TO_CODE = {
    "💳 карта":    "card",
    "💵 наличные": "cash",
    "🔄 бартер":   "barter",
    # bare words (defensive)
    "карта":       "card",
    "наличные":    "cash",
    "бартер":      "barter",
}

# payment_source code → display label — общий с 🃏 Раскладами
# (core.payment.source_label, #7/#8).

# result: "⏳ Не проверено" default; also accept codes directly
_RESULT_TO_CODE = {
    "⏳ не проверено":  "unverified",
    "〰️ частично":     "partial",
    "❌ не сработал":   "negative",
    "✅ сработал":      "positive",
    # Notion label forms (verb agreement variant)
    "❌ не сработало":  "negative",
    "✅ сработало":     "positive",
    # pass-through if already a code
    "unverified": "unverified",
    "partial":    "partial",
    "negative":   "negative",
    "positive":   "positive",
}


# ── FK resolution helpers ─────────────────────────────────────────────────────

def _resolve(
    conn: Connection,
    table,
    code: Optional[str],
) -> Optional[int]:
    """Return the integer PK for `code` in `table`, or None if missing/unknown."""
    if not code:
        return None
    row = conn.execute(
        select(table.c.id).where(table.c.code == code)
    ).fetchone()
    if row is None:
        logger.warning("FK lookup: code %r not found in %s", code, table.name)
        return None
    return row.id


def _code_for(mapping: dict, raw: Optional[str]) -> Optional[str]:
    """Map a raw caller-supplied label to a PG code string."""
    if not raw:
        return None
    return mapping.get(raw.lower().strip()) or mapping.get(raw.strip())


def place_code(raw: str) -> Optional[str]:
    """Код места по слову пользователя или None."""
    return _code_for(_PLACE_TO_CODE, raw)


def known_places() -> list:
    """По одному слову на каждое место — для подсказки."""
    return ["дом", "лес", "кладбище", "перекрёсток", "церковь", "водоём", "поле", "другое"]


# ── Row → Ritual ──────────────────────────────────────────────────────────────

def _row_to_ritual(row) -> Ritual:
    """Convert a SELECT row (with joined lookup columns) to a Ritual dataclass."""
    return Ritual(
        id=str(row.id),
        name=row.title,
        date=row.occurred_at,
        client_id=str(row.client_id) if row.client_id else None,
        result=row.outcome_code,
        price=row.price,
        paid=row.paid if row.paid is not None else Decimal("0"),
        goal=row.purpose_code,
        place=row.place_code,
        type_code=getattr(row, "type_code", None),
        time_min=int(row.duration_min) if getattr(row, "duration_min", None) else None,
        consumables=getattr(row, "consumables", None) or "",
        offerings=getattr(row, "offerings", None) or "",
        powers=getattr(row, "forces", None) or "",
        structure=getattr(row, "structure", None) or "",
        notes=getattr(row, "notes", None) or None,
        photo_url=getattr(row, "photo_url", None) or None,
        payment_source=source_label(getattr(row, "payment_code", None)),
        barter_what=getattr(row, "barter_what", None) or "",
        work_id=str(row.work_id) if getattr(row, "work_id", None) else None,
        work_title=getattr(row, "work_title", None) or None,
        consumables_written_off=getattr(row, "consumables_written_off", None) or None,
    )


def _client_id_int(client_id: Optional[str]) -> Optional[int]:
    """Convert caller-supplied PG int str to int. None if absent or invalid."""
    if not client_id:
        return None
    try:
        return int(client_id)
    except (ValueError, TypeError):
        logger.warning("rituals: invalid client_id %r", client_id)
        return None


# ── Base SELECT with all joins (DRY) ─────────────────────────────────────────

def _select_rituals():
    """Base query: rituals + joined lookup codes + all detail columns."""
    oc = outcome_status.alias("oc")
    mp = magical_purpose.alias("mp")
    rp = ritual_place.alias("rp")
    et = engagement_type.alias("et")
    ps = t_payment_source.alias("ps")
    return (
        select(
            rituals.c.id,
            rituals.c.title,
            rituals.c.occurred_at,
            rituals.c.client_id,
            rituals.c.price,
            rituals.c.paid,
            rituals.c.photo_url,
            rituals.c.forces,
            rituals.c.structure,
            rituals.c.consumables,
            rituals.c.offerings,
            rituals.c.notes,
            rituals.c.duration_min,
            rituals.c.barter_what,
            rituals.c.work_id,
            rituals.c.consumables_written_off,
            oc.c.code.label("outcome_code"),
            mp.c.code.label("purpose_code"),
            rp.c.code.label("place_code"),
            et.c.code.label("type_code"),
            ps.c.code.label("payment_code"),
        )
        .outerjoin(oc,  rituals.c.outcome_id  == oc.c.id)
        .outerjoin(mp,  rituals.c.purpose_id  == mp.c.id)
        .outerjoin(rp,  rituals.c.place_id    == rp.c.id)
        .outerjoin(et,  rituals.c.type_id     == et.c.id)
        .outerjoin(ps,  rituals.c.payment_src_id == ps.c.id)
        .order_by(rituals.c.occurred_at.desc().nullslast())
    )


# ── Public adapter ────────────────────────────────────────────────────────────

class PgRitualsRepo:
    """PostgreSQL adapter for the rituals domain.

    Drop-in replacement for the Notion-backed RitualsRepo once cutover happens.
    Public methods are async (via asyncio.to_thread) so callers can await them
    identically to the Notion adapter. Blocking I/O stays in a thread pool.
    """

    # ── Private sync implementations ─────────────────────────────────────────

    def _create_sync(
        self,
        name: str,
        date: str,
        ritual_type: str,
        consumables: str,
        consumables_cost: float,
        duration_min: float,
        offerings: str,
        forces: str,
        structure: str,
        amount: float,
        paid: float,
        client_id: Optional[str],
        user_id: str,
        goal: Optional[str],
        place: Optional[str],
        notes: Optional[str],
        payment_source: Optional[str],
        offerings_cost: Optional[float],
    ) -> Optional[Ritual]:
        args = {k: v for k, v in locals().items() if k != "self"}
        with get_engine().begin() as conn:
            return self._create_in(conn, **args)

    def _create_in(
        self, conn, *, name, date, ritual_type, consumables, consumables_cost, duration_min, offerings, forces,
        structure, amount, paid, client_id, user_id, goal, place, notes, payment_source, offerings_cost,
    ) -> Optional[Ritual]:
        type_code   = _code_for(_TYPE_TO_CODE,    ritual_type)
        goal_code   = _code_for(_GOAL_TO_CODE,    goal)
        place_code  = _code_for(_PLACE_TO_CODE,   place)
        pay_code    = _code_for(_PAYMENT_TO_CODE, payment_source)
        result_code = "unverified"

        occurred_at: Optional[datetime] = None
        if date:
            try:
                occurred_at = datetime.strptime(date, "%Y-%m-%d").replace(
                    tzinfo=timezone.utc
                )
            except ValueError:
                logger.warning("create: bad date %r — storing NULL", date)

        type_id    = _resolve(conn, engagement_type,  type_code)
        purpose_id = _resolve(conn, magical_purpose,  goal_code)
        place_id   = _resolve(conn, ritual_place,     place_code)
        pay_id     = _resolve(conn, t_payment_source, pay_code)
        outcome_id = _resolve(conn, outcome_status,   result_code)

        client_id_int = _client_id_int(client_id)

        row = conn.execute(
            rituals.insert().values(
                title=name,
                occurred_at=occurred_at,
                client_id=client_id_int,
                user_id=require_owner(user_id),
                type_id=type_id,
                purpose_id=purpose_id,
                place_id=place_id,
                payment_src_id=pay_id,
                outcome_id=outcome_id,
                price=Decimal(str(amount)) if amount else None,
                paid=Decimal(str(paid)),
                offerings_sum=Decimal(str(offerings_cost)) if offerings_cost else None,
                duration_min=int(duration_min) if duration_min else None,
                forces=forces or None,
                structure=structure or None,
                consumables=consumables or None,
                offerings=offerings or None,
                notes=notes or None,
            ).returning(rituals.c.id)
        ).fetchone()

        if row is None:
            return None

        return Ritual(
            id=str(row.id),
            name=name,
            date=occurred_at,
            client_id=client_id,
            result=result_code,
            price=Decimal(str(amount)) if amount else None,
            paid=Decimal(str(paid)),
            goal=goal_code,
            place=place_code,
        )

    # ── actions of the practice (ADR-0083) ───────────────────────────────────

    _SAME = ("client_id", "occurred_at", "title", "consumables", "offerings", "forces", "structure", "notes",
             "purpose_id", "place_id", "price", "paid", "payment_src_id", "offerings_sum")

    def _record_sync(self, args) -> Optional[tuple]:
        user_id = require_owner(args["user_id"])
        with get_engine().begin() as conn:
            journal.lock(conn, user_id, "ritual_add")
            ritual = self._create_in(conn, **args)
            if ritual is None:
                return None
            new_id = int(ritual.id)
            old = journal.twin(conn, "rituals", new_id, self._SAME, "AND NOT o.archived")
            if old is not None:
                conn.execute(rituals.delete().where(rituals.c.id == new_id, rituals.c.user_id == user_id))
                ritual.id = str(old)
                return ritual, 0
            return ritual, journal.added(conn, user_id, "ritual_add", "rituals", new_id)

    async def record(
        self, name: str, date: str, ritual_type: str = "Личный", consumables: str = "", consumables_cost: float = 0,
        duration_min: float = 0, offerings: str = "", forces: str = "", structure: str = "", amount: float = 0,
        paid: float = 0, client_id: Optional[str] = None, user_id: str = "", goal: Optional[str] = None,
        place: Optional[str] = None, notes: Optional[str] = None, payment_source: Optional[str] = None,
        offerings_cost: Optional[float] = None,
    ) -> Optional[tuple]:
        """`create` once: (ritual, journal id); journal id 0: the same ritual was already there."""
        args = {k: v for k, v in locals().items() if k != "self"}
        return await asyncio.to_thread(self._record_sync, args)

    def _note_work_sync(self, record_ids: list, work_id: str, user_id: str, done_write: int) -> None:
        with get_engine().begin() as conn:
            practice_works.note_in(conn, "rituals", record_ids, int(work_id), user_id, done_write)

    async def note_work(self, record_ids: list, work_id: str, user_id: str, done_write: int = 0) -> None:
        await asyncio.to_thread(self._note_work_sync, record_ids, work_id, user_id, done_write)

    def _closed_work_sync(self, record_id: str, user_id: str) -> Optional[int]:
        with get_engine().connect() as conn:
            return practice_works.closed_in(conn, "rituals", int(record_id), require_owner(user_id))

    async def closed_work(self, record_id: str, user_id: str) -> Optional[int]:
        """The «done» to take back after this record was removed; None: leave the work as it is."""
        return await asyncio.to_thread(self._closed_work_sync, record_id, user_id)

    def remove_in(self, conn, ritual_id: int, user_id: str) -> None:
        """Archive; a work that was made only for this ritual goes with it."""
        work_id = conn.execute(
            rituals.update().where(rituals.c.id == ritual_id, rituals.c.user_id == require_owner(user_id))
            .values(archived=True).returning(rituals.c.work_id)).scalar()
        if work_id is None:
            return
        conn.execute(_sql_text(
            "UPDATE works SET status_id = (SELECT id FROM work_status WHERE code = 'archived'), updated_at = now() "
            "WHERE id = :w AND user_id = :u "
            "AND EXISTS (SELECT 1 FROM practice_writes p WHERE p.user_id = :u AND p.kind = 'ritual_work' "
            "            AND p.after->>'work' = CAST(:w AS text) AND coalesce(p.after->>'created', 'true') = 'true') "
            "AND NOT EXISTS (SELECT 1 FROM rituals r WHERE r.user_id = :u AND r.work_id = :w AND NOT r.archived)"),
            {"w": work_id, "u": user_id})

    def _claim_in(self, conn, ritual_id: str, user_id: str) -> bool:
        """True: the ritual is there, its consumables were not written off before, and are marked so now."""
        if not str(ritual_id).isdigit():
            return False
        return conn.execute(
            rituals.update().where(rituals.c.id == int(ritual_id), rituals.c.user_id == require_owner(user_id),
                                   rituals.c.consumables_written_off.is_(None), rituals.c.archived.isnot(True))
            .values(consumables_written_off=datetime.now(timezone.utc))).rowcount > 0

    def _write_off_sync(self, claim: str, wanted: list, user_id: str, ritual_id: str) -> Optional[list]:
        user_id = require_owner(user_id)
        stock, writes = PgArcanaInventoryRepo(), []
        with get_engine().begin() as conn:
            journal.lock(conn, user_id, "ritual_writeoff")
            if claim and not self._claim_in(conn, claim, user_id):
                return None
            for item_id, left in wanted:
                before = journal.row(conn, "arcana_inventory", item_id, user_id, for_update=True)
                if before is None:
                    continue
                stock.set_left_in(conn, item_id, user_id, left)
                write_id = journal.changed_in(conn, user_id, "ritual_writeoff", "arcana_inventory", item_id, before,
                                              ("quantity", "status"), extra={"ritual": ritual_id})
                if write_id:
                    writes.append(write_id)
        return writes

    async def write_off(self, claim: str, wanted: list, user_id: str, ritual_id: str) -> Optional[list]:
        """One transaction: mark the ritual `claim`, set what is left of each stock item, journal it.
        The journal ids; None: the ritual is removed or was written off before, nothing changed."""
        return await asyncio.to_thread(self._write_off_sync, claim, wanted, user_id, ritual_id)

    def _unclaim_writeoff_sync(self, ritual_id: str, user_id: str) -> None:
        with get_engine().begin() as conn:
            conn.execute(rituals.update()
                         .where(rituals.c.id == int(ritual_id), rituals.c.user_id == require_owner(user_id))
                         .values(consumables_written_off=None))

    async def unclaim_writeoff(self, ritual_id: str, user_id: str) -> None:
        await asyncio.to_thread(self._unclaim_writeoff_sync, ritual_id, user_id)

    def _list_by_client_sync(
        self,
        client_id: str,
        user_id: str,
    ) -> List[Ritual]:
        cid_int = _client_id_int(client_id)
        if cid_int is None:
            return []
        stmt = (
            _select_rituals()
            .where(rituals.c.client_id == cid_int)
            .where(rituals.c.user_id == require_owner(user_id))
            .where(rituals.c.archived == False)  # noqa: E712
        )
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_ritual(r) for r in rows]

    def _find_recent_for_client_sync(
        self,
        client_id: str,
        user_id: str,
        within_days: int,
    ) -> Optional[Ritual]:
        """#84: самый свежий не-архивный ритуал клиента за последние
        within_days (по occurred_at). None — если нет."""
        cid_int = _client_id_int(client_id)
        if cid_int is None:
            return None
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(within_days, 1))
        stmt = (
            _select_rituals()
            .where(rituals.c.client_id == cid_int)
            .where(rituals.c.user_id == require_owner(user_id))
            .where(rituals.c.archived == False)  # noqa: E712
            .where(rituals.c.occurred_at.isnot(None))
            .where(rituals.c.occurred_at >= cutoff)
            .limit(1)
        )
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
        return _row_to_ritual(row) if row else None

    def _list_all_sync(
        self,
        user_id: str,
        result_filter: Optional[str],
    ) -> List[Ritual]:
        stmt = _select_rituals().where(rituals.c.archived == False)  # noqa: E712
        stmt = stmt.where(rituals.c.user_id == require_owner(user_id))
        if result_filter:
            code = _code_for(_RESULT_TO_CODE, result_filter) or result_filter
            oc = outcome_status.alias("oc")
            stmt = stmt.where(
                select(oc.c.code)
                .where(oc.c.id == rituals.c.outcome_id)
                .scalar_subquery() == code
            )
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_ritual(r) for r in rows]

    def _delete_sync(self, ritual_id: str, user_id: str) -> bool:
        with get_engine().begin() as conn:
            result = conn.execute(
                rituals.delete().where(rituals.c.id == int(ritual_id), rituals.c.user_id == require_owner(user_id))
            )
        return result.rowcount > 0

    def _archive_sync(self, ritual_id: str, user_id: str) -> bool:
        return self._set_archived(ritual_id, user_id, True)

    def _restore_sync(self, ritual_id: str, user_id: str) -> bool:
        return self._set_archived(ritual_id, user_id, False)

    def _set_archived(self, ritual_id: str, user_id: str, archived: bool) -> bool:
        """Another owner's ritual is «not found» (#548)."""
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(rituals.update().where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id))
                               .values(archived=archived))
        return res.rowcount > 0

    def _set_result_sync(self, ritual_id: str, result_code: str, user_id: str) -> bool:
        code = _code_for(_RESULT_TO_CODE, result_code) or result_code
        with get_engine().begin() as conn:
            outcome_id = _resolve(conn, outcome_status, code)
            if outcome_id is None:
                logger.warning("set_result: unknown result_code %r (resolved=%r)", result_code, code)
                return False
            res = conn.execute(
                rituals.update()
                .where(rituals.c.id == int(ritual_id), rituals.c.user_id == require_owner(user_id))
                .values(outcome_id=outcome_id)
            )
        return res.rowcount > 0

    # ── Public async interface (drop-in for Notion adapter) ───────────────────

    async def create(
        self,
        name: str,
        date: str,
        ritual_type: str = "Личный",
        consumables: str = "",
        consumables_cost: float = 0,
        duration_min: float = 0,
        offerings: str = "",
        forces: str = "",
        structure: str = "",
        amount: float = 0,
        paid: float = 0,
        client_id: Optional[str] = None,
        user_id: str = "",
        goal: Optional[str] = None,
        place: Optional[str] = None,
        notes: Optional[str] = None,
        payment_source: Optional[str] = None,
        offerings_cost: Optional[float] = None,
    ) -> Optional[Ritual]:
        return await asyncio.to_thread(
            self._create_sync,
            name, date, ritual_type, consumables, consumables_cost,
            duration_min, offerings, forces, structure, amount, paid,
            client_id, user_id, goal, place, notes,
            payment_source, offerings_cost,
        )

    async def list_by_client(
        self,
        client_id: str,
        user_id: str,
    ) -> List[Ritual]:
        return await asyncio.to_thread(
            self._list_by_client_sync, client_id, user_id
        )

    async def find_recent_for_client(
        self,
        client_id: str,
        user_id: str,
        within_days: int = 120,
    ) -> Optional[Ritual]:
        return await asyncio.to_thread(
            self._find_recent_for_client_sync, client_id, user_id, within_days
        )

    async def list_all(
        self,
        user_id: str = "",
        result_filter: Optional[str] = None,
    ) -> List[Ritual]:
        return await asyncio.to_thread(
            self._list_all_sync, user_id, result_filter
        )

    async def delete(self, ritual_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._delete_sync, ritual_id, user_id)

    async def archive(self, ritual_id: str, user_id: str) -> bool:
        """Soft-delete: помечает archived=True (запись остаётся в БД,
        пропадает из list_all/list_by_client, но находится find_by_id)."""
        return await asyncio.to_thread(self._archive_sync, ritual_id, user_id)

    async def restore(self, ritual_id: str, user_id: str) -> bool:
        """Вернуть из архива."""
        return await asyncio.to_thread(self._restore_sync, ritual_id, user_id)

    async def set_result(self, ritual_id: str, result_code: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_result_sync, ritual_id, result_code, user_id)

    def _find_by_id_sync(self, ritual_id: str, user_id: str) -> Optional[Ritual]:
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return None
        stmt = _select_rituals().where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
            if not row:
                return None
            ritual = _row_to_ritual(row)
            # #10: подтянуть заголовок плановой Работы (отдельным запросом —
            # не джойним works в _select_rituals, чтобы не тащить FK-на-clients
            # в rituals-only тестовые схемы).
            if ritual.work_id:
                ritual.work_title = _work_title(conn, ritual.work_id, user_id)
        return ritual

    def _update_photo_url_sync(self, ritual_id: str, url: str, user_id: str) -> bool:
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                rituals.update().where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id)).values(photo_url=url)
            )
        return res.rowcount > 0

    async def find_by_id(self, ritual_id: str, user_id: str) -> Optional[Ritual]:
        return await asyncio.to_thread(self._find_by_id_sync, ritual_id, user_id)

    async def update_photo_url(self, ritual_id: str, url: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._update_photo_url_sync, ritual_id, url, user_id)

    def _set_work_id_sync(self, ritual_id: str, work_id: str, user_id: str) -> bool:
        try:
            rid = int(ritual_id)
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                rituals.update().where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id)).values(work_id=wid)
            )
        return res.rowcount > 0

    async def set_work_id(self, ritual_id: str, work_id: str, user_id: str) -> bool:
        """Привязать ритуал к Работе (#151): set work_id."""
        return await asyncio.to_thread(self._set_work_id_sync, ritual_id, work_id, user_id)

    def _mark_consumables_written_off_sync(self, ritual_id: str, user_id: str) -> bool:
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            res = conn.execute(
                rituals.update()
                .where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id))
                .values(consumables_written_off=datetime.now(timezone.utc))
            )
        return res.rowcount > 0

    async def mark_consumables_written_off(self, ritual_id: str, user_id: str) -> bool:
        """Отметить, что расходники ритуала списаны из инвентаря (#8)."""
        return await asyncio.to_thread(
            self._mark_consumables_written_off_sync, ritual_id, user_id
        )

    def _set_props_sync(self, ritual_id: str, fields: dict, user_id: str) -> bool:
        try:
            rid = int(ritual_id)
        except (ValueError, TypeError):
            return False
        vals = {}
        for col in ("forces", "structure", "consumables", "offerings", "notes"):
            v = fields.get(col)
            if v is not None:
                vals[col] = str(v)
        dm = fields.get("duration_min")
        if dm is not None:
            try:
                vals["duration_min"] = int(dm)
            except (ValueError, TypeError):
                pass
        code = place_code(str(fields.get("place") or ""))
        if not vals and not code:
            return False
        with get_engine().begin() as conn:
            if code:
                vals["place_id"] = _resolve(conn, ritual_place, code)
            res = conn.execute(rituals.update().where(rituals.c.id == rid, rituals.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    async def set_props(self, ritual_id: str, user_id: str, **fields) -> bool:
        """Обновить поля ритуала (reply-правка #156; переиспользуемо #154).

        Поля: forces/structure/consumables/offerings/notes (text), duration_min (int), place (слово из _PLACE_TO_CODE).
        """
        return await asyncio.to_thread(self._set_props_sync, ritual_id, fields, user_id)
