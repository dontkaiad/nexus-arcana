"""core/repos/pg_settings_repo.py — the owner's settings (timezone, city): `owner_settings`, one row per owner (#468); `user_settings`
(one row per account, #421) is read as a fallback only, `get` / `set_fields` stay for the move script and that fallback.

Sync SQLAlchemy Core under `asyncio.to_thread`, like `pg_goals_repo`. A handler never calls this: the only readers and
writers are `core/location.py:get_user_tz` / `get_user_city` / `set_user_location`.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import func

from core.repos.settings_table import owner_settings, user_settings


def _get_engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


@dataclass
class Settings:
    tg_id: int = 0
    user_id: str = ""
    utc_offset: Optional[int] = None
    city: Optional[str] = None


def _get_sync(tg_id: int) -> Optional[Settings]:
    with _get_engine().connect() as conn:
        row = conn.execute(select(user_settings).where(user_settings.c.tg_id == tg_id)).first()
    if row is None:
        return None
    return Settings(tg_id=row.tg_id, user_id=row.user_id or "", utc_offset=row.utc_offset, city=row.city)


def _set_sync(tg_id: int, user_id: str, offset: Optional[int], city: Optional[str]) -> None:
    """Writes only the fields given; a field left out keeps its value."""
    values = {"tg_id": tg_id, "user_id": user_id or ""}
    update = {"updated_at": func.now()}
    if user_id:
        update["user_id"] = user_id
    if offset is not None:
        values["utc_offset"] = offset
        update["utc_offset"] = offset
    if city:
        values["city"] = city
        update["city"] = city
    stmt = pg_insert(user_settings).values(**values).on_conflict_do_update(
        index_elements=[user_settings.c.tg_id], set_=update)
    with _get_engine().begin() as conn:
        conn.execute(stmt)


def _get_owner_sync(user_id: str) -> Optional[Settings]:
    with _get_engine().connect() as conn:
        row = conn.execute(select(owner_settings).where(owner_settings.c.user_id == user_id)).first()
    if row is None:
        return None
    return Settings(user_id=row.user_id, utc_offset=row.utc_offset, city=row.city)


def _set_owner_sync(user_id: str, offset: Optional[int], city: Optional[str]) -> None:
    """One row per owner; writes only the fields given, a field left out keeps its value."""
    values = {"user_id": user_id}
    update = {"updated_at": func.now()}
    if offset is not None:
        values["utc_offset"] = offset
        update["utc_offset"] = offset
    if city:
        values["city"] = city
        update["city"] = city
    stmt = pg_insert(owner_settings).values(**values).on_conflict_do_update(
        index_elements=[owner_settings.c.user_id], set_=update)
    with _get_engine().begin() as conn:
        conn.execute(stmt)


async def get_owner(user_id: str) -> Optional[Settings]:
    return await asyncio.to_thread(_get_owner_sync, user_id)


async def set_owner_fields(user_id: str, *, offset: Optional[int] = None, city: Optional[str] = None) -> None:
    await asyncio.to_thread(_set_owner_sync, user_id, offset, city)


async def get(tg_id: int) -> Optional[Settings]:
    return await asyncio.to_thread(_get_sync, tg_id)


async def set_fields(tg_id: int, *, user_id: str = "", offset: Optional[int] = None, city: Optional[str] = None) -> None:
    await asyncio.to_thread(_set_sync, tg_id, user_id, offset, city)
