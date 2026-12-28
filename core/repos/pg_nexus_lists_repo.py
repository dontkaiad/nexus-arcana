"""core/repos/pg_nexus_lists_repo.py — PG implementation for 🗒️ Списки (split by Бот).

nexus_lists  → PgNexusListsRepo  + ListItem domain object
arcana_inventory → PgArcanaInventoryRepo + InventoryItem domain object

All async methods use asyncio.to_thread over sync SQLAlchemy (no asyncpg).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Dict, List, Optional

from sqlalchemy import and_, func, select, text

from core.repos.lists_table import arcana_inventory, nexus_lists

from core.owner import require_owner
from core.repos import row_snapshot

logger = logging.getLogger("core.pg_nexus_lists_repo")

# ── Notion ↔ PG value mappings ────────────────────────────────────────────────

NOTION_TYPE_TO_PG: Dict[str, str] = {
    "🛒 Покупки": "покупки",
    "📋 Чеклист": "чеклист",
    "📦 Инвентарь": "инвентарь",
}
PG_TYPE_TO_NOTION: Dict[str, str] = {v: k for k, v in NOTION_TYPE_TO_PG.items()}

NOTION_STATUS_TO_PG: Dict[str, str] = {
    "Not started": "not_started",
    "In progress": "in_progress",
    "Done": "done",
    "Archived": "archived",
}
PG_STATUS_TO_NOTION: Dict[str, str] = {v: k for k, v in NOTION_STATUS_TO_PG.items()}

NOTION_PRIORITY_TO_PG: Dict[str, str] = {
    "⚪ Можно потом": "можно_потом",
    "🟡 Важно": "важно",
    "🔴 Срочно": "срочно",
}
PG_PRIORITY_TO_NOTION: Dict[str, str] = {v: k for k, v in NOTION_PRIORITY_TO_PG.items()}

# GUARD: бартер категория — ТОЛЬКО arcana_inventory
BARTER_CATEGORY = "🔄 Бартер"


def _notion_type(pg_type: str) -> str:
    return PG_TYPE_TO_NOTION.get(pg_type, "🛒 Покупки")


def _pg_type(notion_type: str) -> str:
    return NOTION_TYPE_TO_PG.get(notion_type, "покупки")


def _pg_status(notion_status: str) -> str:
    return NOTION_STATUS_TO_PG.get(notion_status, "not_started")


def _notion_status(pg_status: str) -> str:
    return PG_STATUS_TO_NOTION.get(pg_status, "Not started")


def _pg_priority(notion_priority: str) -> str:
    return NOTION_PRIORITY_TO_PG.get(notion_priority, "")


def _notion_priority(pg_priority: str) -> str:
    return PG_PRIORITY_TO_NOTION.get(pg_priority, "")


def _parse_date(val) -> Optional[str]:
    """Row date/datetime field → 'YYYY-MM-DD' string or ''."""
    if val is None:
        return ""
    if isinstance(val, (date, datetime)):
        return val.isoformat()[:10]
    return str(val)[:10]


# ── Engine ────────────────────────────────────────────────────────────────────

def _get_engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


# ── Domain objects ─────────────────────────────────────────────────────────────

@dataclass
class ListItem:
    """One row from nexus_lists."""
    id: str
    name: str
    list_type: str       # "покупки" | "чеклист" | "инвентарь"
    status: str          # "not_started" | "in_progress" | "done" | "archived"
    category: str = ""
    quantity: Optional[float] = None
    note: str = ""
    price_actual: Optional[float] = None
    price_plan: Optional[float] = None
    store: str = ""
    priority: str = ""   # "" | "можно_потом" | "важно" | "срочно"
    group_name: str = ""
    is_recurring: bool = False
    remind_days: Optional[int] = None
    expires_at: str = ""  # "YYYY-MM-DD" or ""
    stage: Optional[int] = None
    task_id: str = ""
    works_id: str = ""
    user_id: str = ""
    date: str = ""        # created_at[:10]
    for_sitter: bool = False   # покупки/чеклист: виден ситтеру через GET /api/sitter/lists
    sitter_hidden: bool = False  # инвентарь: скрыт от ситтера (по умолчанию виден)
    location: str = ""           # инвентарь: где лежит ("" = не указано; в БД NULL)


@dataclass
class InventoryItem:
    """One row from arcana_inventory."""
    id: str
    name: str
    list_type: str       # "инвентарь" | "чеклист"
    status: str
    category: str = ""   # may be "🔄 Бартер"
    quantity: Optional[float] = None
    note: str = ""
    group_name: str = ""  # barter: session/ritual title
    is_recurring: bool = False
    remind_days: Optional[int] = None
    expires_at: str = ""
    works_id: str = ""
    user_id: str = ""
    date: str = ""


# ── Row converters ─────────────────────────────────────────────────────────────

def _row_to_list_item(row) -> ListItem:
    created = getattr(row, "created_at", None)
    date_str = _parse_date(created)
    return ListItem(
        id=str(row.id),
        name=row.name or "",
        list_type=row.list_type or "покупки",
        status=row.status or "not_started",
        category=row.category or "",
        quantity=float(row.quantity) if row.quantity is not None else None,
        note=row.note or "",
        price_actual=float(row.price_actual) if row.price_actual is not None else None,
        price_plan=float(row.price_plan) if row.price_plan is not None else None,
        store=row.store or "",
        priority=row.priority or "",
        group_name=row.group_name or "",
        is_recurring=bool(row.is_recurring),
        remind_days=int(row.remind_days) if row.remind_days is not None else None,
        expires_at=_parse_date(getattr(row, "expires_at", None)),
        stage=int(row.stage) if row.stage is not None else None,
        task_id=row.task_id or "",
        works_id=row.works_id or "",
        user_id=row.user_id or "",
        date=date_str,
        for_sitter=bool(getattr(row, "for_sitter", False)),
        sitter_hidden=bool(getattr(row, "sitter_hidden", False)),
        location=getattr(row, "location", None) or "",
    )


def _row_to_inventory_item(row) -> InventoryItem:
    created = getattr(row, "created_at", None)
    return InventoryItem(
        id=str(row.id),
        name=row.name or "",
        list_type=row.list_type or "инвентарь",
        status=row.status or "not_started",
        category=row.category or "",
        quantity=float(row.quantity) if row.quantity is not None else None,
        note=row.note or "",
        group_name=row.group_name or "",
        is_recurring=bool(row.is_recurring),
        remind_days=int(row.remind_days) if row.remind_days is not None else None,
        expires_at=_parse_date(getattr(row, "expires_at", None)),
        works_id=row.works_id or "",
        user_id=row.user_id or "",
        date=_parse_date(created),
    )


# ── nexus_lists: sync helpers ─────────────────────────────────────────────────

def _nl_add_sync(
    name: str,
    list_type: str,
    status: str,
    category: str,
    quantity: Optional[float],
    note: str,
    price_actual: Optional[float],
    price_plan: Optional[float],
    store: str,
    priority: str,
    group_name: str,
    is_recurring: bool,
    remind_days: Optional[int],
    expires_at: Optional[str],
    stage: Optional[int],
    task_id: str,
    works_id: str,
    user_id: str,
) -> ListItem:
    exp = None
    if expires_at:
        try:
            exp = date.fromisoformat(expires_at[:10])
        except ValueError:
            pass
    with _get_engine().begin() as conn:
        result = conn.execute(
            nexus_lists.insert().values(
                name=name,
                list_type=list_type,
                status=status,
                category=category or "",
                quantity=quantity,
                note=note or "",
                price_actual=price_actual,
                price_plan=price_plan,
                store=store or "",
                priority=priority or "",
                group_name=group_name or "",
                is_recurring=is_recurring,
                remind_days=remind_days,
                expires_at=exp,
                stage=stage,
                task_id=task_id or "",
                works_id=works_id or "",
                user_id=user_id or "",
            ).returning(nexus_lists)
        )
        row = result.fetchone()
    return _row_to_list_item(row)


def _nl_get_list_sync(
    list_type: Optional[str],
    status: str,
    user_id: str,
    page_size: int = 100,
) -> List[ListItem]:
    q = select(nexus_lists).where(nexus_lists.c.status == _pg_status(status))
    if list_type:
        q = q.where(nexus_lists.c.list_type == _pg_type(list_type))
    q = q.where(nexus_lists.c.user_id == require_owner(user_id))
    q = q.order_by(nexus_lists.c.created_at.desc()).limit(page_size)
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _nl_search_sync(
    query: str,
    list_type: Optional[str],
    status: Optional[str],
    user_id: str,
    page_size: int = 20,
) -> List[ListItem]:
    q = select(nexus_lists)
    if query:
        q = q.where(nexus_lists.c.name.ilike(f"%{query}%"))
    if list_type:
        q = q.where(nexus_lists.c.list_type == _pg_type(list_type))
    if status:
        q = q.where(nexus_lists.c.status == _pg_status(status))
    else:
        q = q.where(nexus_lists.c.status != "archived")
    q = q.where(nexus_lists.c.user_id == require_owner(user_id))
    q = q.order_by(nexus_lists.c.created_at.desc()).limit(page_size)
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _nl_get_by_id_sync(item_id: str, user_id: str) -> Optional[ListItem]:
    try:
        iid = int(item_id)
    except (ValueError, TypeError):
        return None
    with _get_engine().connect() as conn:
        row = conn.execute(
            select(nexus_lists).where(nexus_lists.c.id == iid, nexus_lists.c.user_id == require_owner(user_id))
        ).fetchone()
    return _row_to_list_item(row) if row else None


def _nl_update_sync(item_id: str, user_id: str, **fields) -> bool:
    owner = require_owner(user_id)
    try:
        iid = int(item_id)
    except (ValueError, TypeError):
        return False
    if not fields:
        return False
    fields["updated_at"] = text("now()")
    with _get_engine().begin() as conn:
        result = conn.execute(
            nexus_lists.update().where(nexus_lists.c.id == iid, nexus_lists.c.user_id == owner).values(**fields)
        )
    return result.rowcount > 0


def _nl_get_recurring_all_owners_sync() -> List[ListItem]:
    q = (
        select(nexus_lists)
        .where(nexus_lists.c.status == "done")
        .where(nexus_lists.c.is_recurring == True)  # noqa: E712
        .limit(200)
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _nl_get_expiry_due_sync(today: date, user_id: str) -> List[ListItem]:
    q = (
        select(nexus_lists)
        .where(nexus_lists.c.user_id == require_owner(user_id))
        .where(nexus_lists.c.list_type == "инвентарь")
        .where(nexus_lists.c.status != "archived")
        .where(nexus_lists.c.expires_at.isnot(None))
        .limit(200)
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _nl_get_summary_sync(
    user_id: str,
    list_type: Optional[str] = None,
    group: Optional[str] = None,
    category: Optional[str] = None,
) -> List[ListItem]:
    q = select(nexus_lists).where(nexus_lists.c.status != "archived")
    if list_type:
        q = q.where(nexus_lists.c.list_type == _pg_type(list_type))
    if category:
        q = q.where(nexus_lists.c.category == category)
    q = q.where(nexus_lists.c.user_id == require_owner(user_id))
    q = q.order_by(nexus_lists.c.created_at.desc()).limit(500)
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    items = [_row_to_list_item(r) for r in rows]
    if group:
        g_lower = group.strip().lower()
        items = [it for it in items if it.group_name.strip().lower() == g_lower]
    return items


def _nl_get_group_remaining_sync(group_name: str, list_type: str, user_id: str) -> int:
    q = (
        select(nexus_lists.c.id)
        .where(nexus_lists.c.user_id == require_owner(user_id))
        .where(nexus_lists.c.group_name == group_name)
        .where(nexus_lists.c.list_type == _pg_type(list_type))
        .where(nexus_lists.c.status.notin_(["done", "archived"]))
        .limit(1)
    )
    with _get_engine().connect() as conn:
        row = conn.execute(q).fetchone()
    return 0 if row is None else 1


# ── arcana_inventory: sync helpers ────────────────────────────────────────────

def _ai_add_sync(
    name: str,
    list_type: str,
    status: str,
    category: str,
    quantity: Optional[float],
    note: str,
    group_name: str,
    is_recurring: bool,
    remind_days: Optional[int],
    expires_at: Optional[str],
    works_id: str,
    user_id: str,
) -> InventoryItem:
    exp = None
    if expires_at:
        try:
            exp = date.fromisoformat(expires_at[:10])
        except ValueError:
            pass
    with _get_engine().begin() as conn:
        result = conn.execute(
            arcana_inventory.insert().values(
                name=name,
                list_type=list_type,
                status=status,
                category=category or "",
                quantity=quantity,
                note=note or "",
                group_name=group_name or "",
                is_recurring=is_recurring,
                remind_days=remind_days,
                expires_at=exp,
                works_id=works_id or "",
                user_id=user_id or "",
            ).returning(arcana_inventory)
        )
        row = result.fetchone()
    return _row_to_inventory_item(row)


def _ai_record_sync(user_id: str, items: List[dict]) -> "List[tuple]":
    """Add the practice's items in one transaction with their journal rows. → [(item id, journal id)]; journal id 0:
    the same open item was there already."""
    from arcana.repos import pg_practice_journal as journal
    owner, out = require_owner(user_id), []
    with _get_engine().begin() as conn:
        journal.lock(conn, owner, "arcana_inventory")
        for item in items:
            values = {
                "name": item["name"], "list_type": _pg_type(item["list_type"]), "status": "not_started",
                "category": item.get("category") or "", "quantity": item.get("quantity"), "note": item.get("note") or "",
                "group_name": item.get("group_name") or "", "is_recurring": bool(item.get("is_recurring")),
                "remind_days": item.get("remind_days"), "works_id": item.get("works_id") or "", "user_id": owner,
            }
            if item.get("expires_at"):
                try:
                    values["expires_at"] = date.fromisoformat(item["expires_at"][:10])
                except ValueError:
                    pass
            new_id = conn.execute(arcana_inventory.insert().values(**values).returning(arcana_inventory.c.id)).scalar_one()
            same = journal.twin(conn, "arcana_inventory", new_id,
                                ("list_type", "status", "category", "quantity", "note", "group_name", "works_id"),
                                extra="AND lower(o.name) = lower(n.name)")
            if same is not None:
                conn.execute(arcana_inventory.delete().where(arcana_inventory.c.id == new_id,
                                                            arcana_inventory.c.user_id == owner))
                out.append((str(same), 0))
                continue
            out.append((str(new_id), journal.added(conn, owner, "supply_add", "arcana_inventory", new_id)))
    return out


def _ai_search_sync(
    query: str,
    status: Optional[str],
    user_id: str,
    page_size: int = 20,
) -> List[InventoryItem]:
    q = select(arcana_inventory)
    if query:
        q = q.where(arcana_inventory.c.name.ilike(f"%{query}%"))
    if status:
        q = q.where(arcana_inventory.c.status == _pg_status(status))
    else:
        q = q.where(arcana_inventory.c.status != "archived")
    q = q.where(arcana_inventory.c.user_id == require_owner(user_id))
    q = q.order_by(arcana_inventory.c.created_at.desc()).limit(page_size)
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


def _ai_get_by_id_sync(item_id: str, user_id: str) -> Optional[InventoryItem]:
    try:
        iid = int(item_id)
    except (ValueError, TypeError):
        return None
    with _get_engine().connect() as conn:
        row = conn.execute(
            select(arcana_inventory).where(arcana_inventory.c.id == iid, arcana_inventory.c.user_id == require_owner(user_id))
        ).fetchone()
    return _row_to_inventory_item(row) if row else None


def _ai_get_list_sync(
    category: Optional[str],
    status: Optional[str],
    user_id: str,
    page_size: int = 100,
) -> List[InventoryItem]:
    q = select(arcana_inventory)
    if category:
        q = q.where(arcana_inventory.c.category == category)
    if status:
        q = q.where(arcana_inventory.c.status == _pg_status(status))
    else:
        q = q.where(arcana_inventory.c.status != "archived")
    q = q.where(arcana_inventory.c.user_id == require_owner(user_id))
    q = q.order_by(arcana_inventory.c.created_at.desc()).limit(page_size)
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


def _ai_update_sync(item_id: str, user_id: str, **fields) -> bool:
    owner = require_owner(user_id)
    try:
        iid = int(item_id)
    except (ValueError, TypeError):
        return False
    if not fields:
        return False
    fields["updated_at"] = text("now()")
    with _get_engine().begin() as conn:
        result = conn.execute(
            arcana_inventory.update().where(arcana_inventory.c.id == iid, arcana_inventory.c.user_id == owner).values(**fields)
        )
    return result.rowcount > 0


def _ai_get_recurring_all_owners_sync() -> List[InventoryItem]:
    q = (
        select(arcana_inventory)
        .where(arcana_inventory.c.status == "done")
        .where(arcana_inventory.c.is_recurring == True)  # noqa: E712
        .limit(200)
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


def _ai_get_expiry_due_sync(today: date, user_id: str) -> List[InventoryItem]:
    q = (
        select(arcana_inventory)
        .where(arcana_inventory.c.user_id == require_owner(user_id))
        .where(arcana_inventory.c.list_type == "инвентарь")
        .where(arcana_inventory.c.status != "archived")
        .where(arcana_inventory.c.expires_at.isnot(None))
        .limit(200)
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


def _ai_get_group_remaining_sync(group_name: str, list_type: str, user_id: str) -> int:
    q = (
        select(arcana_inventory.c.id)
        .where(arcana_inventory.c.user_id == require_owner(user_id))
        .where(arcana_inventory.c.group_name == group_name)
        .where(arcana_inventory.c.list_type == _pg_type(list_type))
        .where(arcana_inventory.c.status.notin_(["done", "archived"]))
        .limit(1)
    )
    with _get_engine().connect() as conn:
        row = conn.execute(q).fetchone()
    return 0 if row is None else 1


def _nl_get_items_for_works_sync(works_ids: List[str], user_id: str) -> List[ListItem]:
    if not works_ids:
        return []
    q = (
        select(nexus_lists)
        .where(nexus_lists.c.works_id.in_(list(works_ids)))
        .where(nexus_lists.c.status != "archived")
    )
    q = q.where(nexus_lists.c.user_id == require_owner(user_id))
    q = q.order_by(nexus_lists.c.created_at.asc())
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _nl_get_items_for_task_sync(task_id: str, user_id: str) -> List[ListItem]:
    q = (
        select(nexus_lists)
        .where(nexus_lists.c.task_id == task_id)
        .where(nexus_lists.c.status != "archived")
    )
    q = q.where(nexus_lists.c.user_id == require_owner(user_id))
    q = q.order_by(nexus_lists.c.created_at.asc())
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_list_item(r) for r in rows]


def _ai_get_items_for_works_sync(works_ids: List[str], user_id: str) -> List[InventoryItem]:
    if not works_ids:
        return []
    q = (
        select(arcana_inventory)
        .where(arcana_inventory.c.works_id.in_(list(works_ids)))
        .where(arcana_inventory.c.status != "archived")
    )
    q = q.where(arcana_inventory.c.user_id == require_owner(user_id))
    q = q.order_by(arcana_inventory.c.created_at.asc())
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


def _ai_get_open_barter_sync(user_id: str) -> List[InventoryItem]:
    q = (
        select(arcana_inventory)
        .where(arcana_inventory.c.category == BARTER_CATEGORY)
        .where(arcana_inventory.c.status.notin_(["done", "archived"]))
    )
    q = q.where(arcana_inventory.c.user_id == require_owner(user_id))
    q = q.order_by(arcana_inventory.c.created_at.asc())
    with _get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_inventory_item(r) for r in rows]


# ── Public async repos ─────────────────────────────────────────────────────────

class PgNexusListsRepo:
    """Async repo for nexus_lists table."""

    async def add_item(
        self,
        name: str,
        list_type: str,
        status: str = "Not started",
        category: str = "",
        quantity: Optional[float] = None,
        note: str = "",
        price_actual: Optional[float] = None,
        price_plan: Optional[float] = None,
        store: str = "",
        priority: str = "",
        group_name: str = "",
        is_recurring: bool = False,
        remind_days: Optional[int] = None,
        expires_at: Optional[str] = None,
        stage: Optional[int] = None,
        task_id: str = "",
        works_id: str = "",
        user_id: str = "",
    ) -> ListItem:
        return await asyncio.to_thread(
            _nl_add_sync,
            name, _pg_type(list_type), _pg_status(status),
            category, quantity, note, price_actual, price_plan,
            store, _pg_priority(priority), group_name,
            is_recurring, remind_days, expires_at, stage,
            task_id, works_id, user_id,
        )

    async def get_list(
        self,
        list_type: Optional[str],
        status: str = "Not started",
        user_id: str = "",
        page_size: int = 100,
    ) -> List[ListItem]:
        return await asyncio.to_thread(
            _nl_get_list_sync, list_type, status, user_id, page_size
        )

    async def search(
        self,
        query: str,
        list_type: Optional[str] = None,
        status: Optional[str] = None,
        user_id: str = "",
        page_size: int = 20,
    ) -> List[ListItem]:
        return await asyncio.to_thread(
            _nl_search_sync, query, list_type, status, user_id, page_size
        )

    async def get_by_id(self, item_id: str, user_id: str) -> Optional[ListItem]:
        return await asyncio.to_thread(_nl_get_by_id_sync, item_id, user_id)

    async def update(self, item_id: str, user_id: str, **fields) -> bool:
        return await asyncio.to_thread(_nl_update_sync, item_id, user_id, **fields)

    async def snapshot(self, item_id: str, user_id: str) -> Optional[dict]:
        return await asyncio.to_thread(row_snapshot.take_owned, _get_engine(), nexus_lists, item_id, user_id)

    async def restore(self, item_id: str, values: dict, user_id: str) -> None:
        await asyncio.to_thread(row_snapshot.put_owned, _get_engine(), nexus_lists, item_id, values, user_id)

    async def update_status(self, item_id: str, user_id: str, status: str) -> bool:
        return await self.update(item_id, user_id, status=_pg_status(status))

    async def get_recurring_all_owners(self) -> List[ListItem]:
        return await asyncio.to_thread(_nl_get_recurring_all_owners_sync)

    async def get_expiry_due(self, today: date, user_id: str) -> List[ListItem]:
        return await asyncio.to_thread(_nl_get_expiry_due_sync, today, user_id)

    async def get_summary_items(
        self,
        user_id: str,
        list_type: Optional[str] = None,
        group: Optional[str] = None,
        category: Optional[str] = None,
    ) -> List[ListItem]:
        return await asyncio.to_thread(
            _nl_get_summary_sync, user_id, list_type, group, category
        )

    async def get_group_remaining(self, group_name: str, list_type: str, user_id: str) -> int:
        return await asyncio.to_thread(_nl_get_group_remaining_sync, group_name, list_type, user_id)

    async def get_items_for_works(
        self, works_ids: List[str], user_id: str = ""
    ) -> List[ListItem]:
        return await asyncio.to_thread(_nl_get_items_for_works_sync, works_ids, user_id)

    async def get_items_for_task(
        self, task_id: str, user_id: str = ""
    ) -> List[ListItem]:
        return await asyncio.to_thread(_nl_get_items_for_task_sync, task_id, user_id)


class PgArcanaInventoryRepo:
    """Async repo for arcana_inventory table.

    GUARD: category BARTER_CATEGORY ('🔄 Бартер') must only appear here.
    barter_prompt.py routes to this store, NOT nexus_lists.
    """

    async def record(self, user_id: str, items: List[dict]) -> "List[tuple]":
        return await asyncio.to_thread(_ai_record_sync, user_id, items)

    def set_left_in(self, conn, item_id: int, user_id: str, left: float) -> None:
        """What is left after a write-off, inside the caller's transaction; nothing left: the item is archived."""
        values = {"quantity": max(float(left), 0.0), "updated_at": text("now()")}
        if left <= 0:
            values["status"] = _pg_status("Archived")
        conn.execute(arcana_inventory.update().where(
            arcana_inventory.c.id == item_id, arcana_inventory.c.user_id == require_owner(user_id)).values(**values))

    def archive_in(self, conn, item_id: int, user_id: str) -> None:
        conn.execute(arcana_inventory.update()
                     .where(arcana_inventory.c.id == item_id, arcana_inventory.c.user_id == require_owner(user_id))
                     .values(status="archived", updated_at=func.now()))

    async def add_item(
        self,
        name: str,
        list_type: str = "📦 Инвентарь",
        status: str = "Not started",
        category: str = "",
        quantity: Optional[float] = None,
        note: str = "",
        group_name: str = "",
        is_recurring: bool = False,
        remind_days: Optional[int] = None,
        expires_at: Optional[str] = None,
        works_id: str = "",
        user_id: str = "",
    ) -> InventoryItem:
        return await asyncio.to_thread(
            _ai_add_sync,
            name, _pg_type(list_type), _pg_status(status),
            category, quantity, note, group_name,
            is_recurring, remind_days, expires_at,
            works_id, user_id,
        )

    async def search(
        self,
        query: str,
        status: Optional[str] = None,
        user_id: str = "",
        page_size: int = 20,
    ) -> List[InventoryItem]:
        return await asyncio.to_thread(
            _ai_search_sync, query, status, user_id, page_size
        )

    async def get_list(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
        user_id: str = "",
        page_size: int = 100,
    ) -> List[InventoryItem]:
        return await asyncio.to_thread(
            _ai_get_list_sync, category, status, user_id, page_size
        )

    async def get_by_id(self, item_id: str, user_id: str) -> Optional[InventoryItem]:
        return await asyncio.to_thread(_ai_get_by_id_sync, item_id, user_id)

    async def update(self, item_id: str, user_id: str, **fields) -> bool:
        return await asyncio.to_thread(_ai_update_sync, item_id, user_id, **fields)

    async def snapshot(self, item_id: str, user_id: str) -> Optional[dict]:
        return await asyncio.to_thread(row_snapshot.take_owned, _get_engine(), arcana_inventory, item_id, user_id)

    async def restore(self, item_id: str, values: dict, user_id: str) -> None:
        await asyncio.to_thread(row_snapshot.put_owned, _get_engine(), arcana_inventory, item_id, values, user_id)

    async def update_status(self, item_id: str, user_id: str, status: str) -> bool:
        return await self.update(item_id, user_id, status=_pg_status(status))

    async def get_recurring_all_owners(self) -> List[InventoryItem]:
        return await asyncio.to_thread(_ai_get_recurring_all_owners_sync)

    async def get_expiry_due(self, today: date, user_id: str) -> List[InventoryItem]:
        return await asyncio.to_thread(_ai_get_expiry_due_sync, today, user_id)

    async def get_group_remaining(self, group_name: str, list_type: str, user_id: str) -> int:
        return await asyncio.to_thread(_ai_get_group_remaining_sync, group_name, list_type, user_id)

    async def get_items_for_works(
        self, works_ids: List[str], user_id: str = ""
    ) -> List[InventoryItem]:
        return await asyncio.to_thread(_ai_get_items_for_works_sync, works_ids, user_id)

    async def get_open_barter(self, user_id: str = "") -> List[InventoryItem]:
        return await asyncio.to_thread(_ai_get_open_barter_sync, user_id)
