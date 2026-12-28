"""One row of a table as plain JSON, and back: what «Отменить» keeps of a record before an action (#512)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import Table, delete, select, update

from core.owner import require_owner

_TYPES = {"dt": datetime.fromisoformat, "d": date.fromisoformat, "n": Decimal}


def _encode(value: Any) -> Any:
    if isinstance(value, datetime):
        return ["dt", value.isoformat()]
    if isinstance(value, date):
        return ["d", value.isoformat()]
    if isinstance(value, Decimal):
        return ["n", str(value)]
    return value


def _decode(value: Any) -> Any:
    return _TYPES[value[0]](value[1]) if isinstance(value, list) else value


def take(engine, table: Table, row_id: str) -> Optional[Dict[str, Any]]:
    """Every column but the id and the time of the last change; None for a row that is not there."""
    if not str(row_id).isdigit():
        return None
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.id == int(row_id))).mappings().first()
    return None if row is None else {k: _encode(v) for k, v in row.items() if k not in ("id", "updated_at")}


def put(engine, table: Table, row_id: str, values: Dict[str, Any]) -> None:
    if not values:
        return
    with engine.begin() as conn:
        conn.execute(update(table).where(table.c.id == int(row_id)).values(**{k: _decode(v) for k, v in values.items()}))


def take_owned(engine, table: Table, row_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """`take` of the owner's row only; None for another's, as for a row that is not there."""
    owner = require_owner(user_id)
    if not str(row_id).isdigit():
        return None
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.id == int(row_id), table.c.user_id == owner)).mappings().first()
    return None if row is None else {k: _encode(v) for k, v in row.items() if k not in ("id", "updated_at")}


def put_owned(engine, table: Table, row_id: str, values: Dict[str, Any], user_id: str) -> None:
    owner = require_owner(user_id)
    if not values:
        return
    with engine.begin() as conn:
        conn.execute(update(table).where(table.c.id == int(row_id), table.c.user_id == owner)
                     .values(**{k: _decode(v) for k, v in values.items()}))


def remove(engine, table: Table, row_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(delete(table).where(table.c.id == int(row_id)))


def owned(engine, table: Table, user_id: str) -> Dict[str, Dict[str, Any]]:
    """Every row of one owner by id, as plain JSON: what an action is compared with afterwards."""
    with engine.connect() as conn:
        rows = conn.execute(select(table).where(table.c.user_id == user_id)).mappings().all()
    return {str(r["id"]): {k: _encode(v) for k, v in r.items() if k not in ("id", "updated_at")} for r in rows}


def differs(before: Dict[str, dict], after: Dict[str, dict]) -> Dict[str, Optional[dict]]:
    """id → the row as it was, None for a row the action made."""
    return {i: before.get(i) for i, row in after.items() if before.get(i) != row}


def put_back(engine, table: Table, user_id: str, changed: Dict[str, Optional[dict]]) -> None:
    """Only the owner's rows: a made row is deleted, a changed one gets its columns back."""
    with engine.begin() as conn:
        for row_id, was in changed.items():
            mine = (table.c.id == int(row_id), table.c.user_id == user_id)
            if was is None:
                conn.execute(delete(table).where(*mine))
            else:
                conn.execute(update(table).where(*mine).values(**{k: _decode(v) for k, v in was.items()}))
