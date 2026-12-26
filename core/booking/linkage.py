"""core/booking/linkage.py — confirmed booking → Nexus task / 🔮 Work (#23 B6, ADR-0026 §3).

Direct SQLAlchemy-Core writes against the `tasks` / `works` tables. Zarya's
narrow image ships those table defs (`core/repos/tasks_tables`,
`arcana/repos/works_tables`) but NOT the full repos, so we insert here rather
than call `pg_tasks_repo` / `pg_works_repo`.

  friends → `tasks` row, deadline = meeting start (shows in «Мой день», no
            reminder — Zarya owns the reminders)
  arcana  → `works` row, status 'scheduled' (🗓 Запланировано), scheduled_at =
            meeting start (feeds free/busy + open-work lists)

The created id is written back onto `booking.nexus_task_id` / `arcana_work_id`
by `link_booking`. `unlink_booking` archives them on cancellation.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timezone
from typing import Optional

import sqlalchemy as sa

from core.booking.kinds import DEFAULT_CATEGORY, DEFAULT_TITLE, WORK_CATEGORY
from core.booking.tables import booking_meeting_type
from core.booking.repo import (
    Booking, BLOCKING_BOOKING_STATUSES, _set_link_sync, get_booking_by_link, set_booking_status,
)
from core.owner import require_owner

logger = logging.getLogger("booking.linkage")


def _engine():
    from core.db import get_engine
    return get_engine()


def _friends_title(b: Booking) -> str:
    # #239: заголовок = ПОВОД встречи (обязателен для друзей — Кай
    # хочет видеть "шашлыки", а не безликое "Встреча: Ваня"), имя —
    # в заметке вместе с технической меткой брони.
    purpose = (b.note or "").strip()
    return f"☀️ {purpose}" if purpose else f"☀️ Встреча: {b.requester_name}"


def _link_sync(eng, b: Booking):
    uid = b.user_id or None
    if b.context == "friends":
        from core.repos.tasks_tables import task_status, tasks

        title = _friends_title(b)
        task_note = f"с {b.requester_name} · бронь #{b.id} · {b.hours or 1:g} ч · {b.source}"
        # #249: длительность брони → duration_min задачи (busy-калькулятор,
        # core/booking/busy.py, брал раньше жёсткий 1ч на любую задачу — #241).
        duration_min = int(round(b.hours * 60)) if b.hours else None

        with eng.begin() as conn:
            sid = conn.execute(
                sa.select(task_status.c.id).where(task_status.c.code == "Not started")
            ).scalar()
            row = conn.execute(
                tasks.insert().values(
                    title=title,
                    status_id=sid,
                    deadline=b.start_at,
                    user_id=require_owner(uid),
                    note=task_note,
                    duration_min=duration_min,
                ).returning(tasks.c.id)
            ).first()
        return ("nexus_task_id", str(row[0]))

    from arcana.repos.works_tables import work_status, works

    with eng.begin() as conn:
        kind = None
        if b.meeting_type_id:
            kind = conn.execute(sa.select(booking_meeting_type.c.slug, booking_meeting_type.c.title)
                                .where(booking_meeting_type.c.id == b.meeting_type_id)).first()
        sid = conn.execute(
            sa.select(work_status.c.id).where(work_status.c.code == "scheduled")
        ).scalar()
        if sid is None:  # migration not applied yet → fall back to 'open'
            sid = conn.execute(
                sa.select(work_status.c.id).where(work_status.c.code == "open")
            ).scalar()
        row = conn.execute(
            works.insert().values(
                title=f"🔮 {b.requester_name}: {kind.title.lower() if kind and kind.title else DEFAULT_TITLE}",
                status_id=sid,
                scheduled_at=b.start_at,
                category=WORK_CATEGORY.get(kind.slug if kind else "", DEFAULT_CATEGORY),
                user_id=uid,
            ).returning(works.c.id)
        ).first()
    return ("arcana_work_id", str(row[0]))


async def link_booking(b: Booking, *, engine=None) -> Booking:
    """Create the linked task/work for a just-confirmed booking. Skips if already
    linked. Never raises — a failed link must not break confirmation."""
    if b.nexus_task_id or b.arcana_work_id:
        return b
    if not b.user_id:
        logger.warning("link_booking #%s: no owner, neither a task nor a work is created", b.id)
        return b
    eng = engine or _engine()
    try:
        field, new_id = await asyncio.to_thread(_link_sync, eng, b)
        updated = await asyncio.to_thread(_set_link_sync, eng, b.id, **{field: new_id})
        logger.info("booking #%s linked → %s=%s", b.id, field, new_id)
        return updated or b
    except Exception as e:  # noqa: BLE001
        logger.warning("link_booking #%s failed: %s", b.id, e)
        return b


def _unlink_sync(eng, b: Booking) -> None:
    with eng.begin() as conn:
        if b.nexus_task_id and b.user_id:
            from core.repos.tasks_tables import task_status, tasks

            aid = conn.execute(
                sa.select(task_status.c.id).where(task_status.c.code == "Archived")
            ).scalar()
            conn.execute(
                tasks.update().where(tasks.c.id == int(b.nexus_task_id), tasks.c.user_id == b.user_id)
                .values(status_id=aid)
            )
        if b.arcana_work_id and b.user_id:
            from arcana.repos.works_tables import work_status, works

            aid = conn.execute(
                sa.select(work_status.c.id).where(work_status.c.code == "archived")
            ).scalar()
            conn.execute(
                works.update().where(works.c.id == int(b.arcana_work_id), works.c.user_id == b.user_id)
                .values(status_id=aid)
            )


async def unlink_booking(b: Booking, *, engine=None) -> None:
    """Archive the linked task/work when a booking is cancelled. Never raises."""
    if not (b.nexus_task_id or b.arcana_work_id):
        return
    try:
        await asyncio.to_thread(_unlink_sync, engine or _engine(), b)
        logger.info("booking #%s unlinked (archived task/work)", b.id)
    except Exception as e:  # noqa: BLE001
        logger.warning("unlink_booking #%s failed: %s", b.id, e)


def _retime_sync(eng, b: Booking) -> None:
    # #249: перенос брони может поменять и длительность (RescheduleBody.hours)
    # — синкаем duration_min вместе с временем, иначе Nexus-задача врёт про
    # занятость дольше/короче реального нового окна.
    duration_min = int(round(b.hours * 60)) if b.hours else None
    with eng.begin() as conn:
        if b.nexus_task_id and b.user_id:
            from core.repos.tasks_tables import tasks
            conn.execute(                    # the time itself goes through core/deeds: the reminder follows it
                tasks.update().where(tasks.c.id == int(b.nexus_task_id), tasks.c.user_id == b.user_id)
                .values(duration_min=duration_min)
            )
        if b.arcana_work_id and b.user_id:
            from arcana.repos.works_tables import works
            conn.execute(
                works.update().where(works.c.id == int(b.arcana_work_id), works.c.user_id == b.user_id)
                .values(scheduled_at=b.start_at)
            )


async def complete_linked_booking(
    *, nexus_task_id: Optional[str] = None, arcana_work_id: Optional[str] = None, engine=None,
) -> None:
    """Task/work marked Done → the booking it was auto-created from (B6) is
    'completed', not cancelled — the meeting happened, it just isn't upcoming
    anymore. Deliberately does NOT reuse declined/cancelled_by_owner: those
    trigger a "встреча отменена" DM to the requester, which would be a lie
    for a meeting that already took place. 'completed' isn't in
    BLOCKING_BOOKING_STATUSES, so it stops showing as busy by omission — no
    busy.py change needed. Never raises — a failed sync must not break the
    task-done flow that triggered it."""
    if not (nexus_task_id or arcana_work_id):
        return
    try:
        b = await get_booking_by_link(
            nexus_task_id=nexus_task_id, arcana_work_id=arcana_work_id, engine=engine,
        )
        if b and b.status in BLOCKING_BOOKING_STATUSES:
            await set_booking_status(b.id, "completed", engine=engine)
            logger.info("booking #%s completed (linked task/work marked Done)", b.id)
    except Exception as e:  # noqa: BLE001
        logger.warning("complete_linked_booking failed (task=%s work=%s): %s",
                       nexus_task_id, arcana_work_id, e)


async def update_linked_time(b: Booking, *, engine=None) -> None:
    """#220 (B7): admin перенёс бронь на другое время — синкнуть дедлайн
    Nexus-задачи / scheduled_at Работы на новое b.start_at. Never raises."""
    if not (b.nexus_task_id or b.arcana_work_id):
        return
    try:
        await asyncio.to_thread(_retime_sync, engine or _engine(), b)
        if b.nexus_task_id and b.user_id:
            from core.deeds import move, moving
            start = b.start_at if b.start_at.tzinfo else b.start_at.replace(tzinfo=timezone.utc)
            await move(str(b.nexus_task_id), user_id=b.user_id, tg_id=0, tz_offset=0, meeting=moving.MEETING_KEEP,
                       deadline=start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M"))
        logger.info("booking #%s retimed linked task/work → %s", b.id, b.start_at)
    except Exception as e:  # noqa: BLE001
        logger.warning("update_linked_time #%s failed: %s", b.id, e)


def _retitle_sync(eng, b: Booking) -> None:
    from core.repos.tasks_tables import tasks
    with eng.begin() as conn:
        conn.execute(
            tasks.update().where(tasks.c.id == int(b.nexus_task_id), tasks.c.user_id == require_owner(b.user_id))
            .values(title=_friends_title(b))
        )


async def update_linked_title(b: Booking, *, engine=None) -> None:
    """Цель встречи дописали/поменяли после брони — синкнуть заголовок линкованной
    Nexus-задачи (только friends: у arcana-Работы заголовок = имя клиента, цель в него
    не входит). Пусто → «☀️ Встреча: {имя}». Never raises."""
    if b.context != "friends" or not b.nexus_task_id:
        return
    try:
        await asyncio.to_thread(_retitle_sync, engine or _engine(), b)
        logger.info("booking #%s retitled linked task #%s", b.id, b.nexus_task_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("update_linked_title #%s failed: %s", b.id, e)


# ── booking_block (#249) — тот же паттерн, что confirmed booking → task ──────
#
# "я ставлю в букинг что я занята весь день ... у меня нет задачи в нексусе
# на это — неудобно, я же на нексус ориентируюсь". Ручной блок в букинге уже
# блокирует слоты (core/booking/busy.py source='block'), но был невидим в
# Nexus. Здесь — только создание/архивация линкованной задачи; сам блок
# CRUD (booking_block-строка) остаётся в core/booking/repo.py.

_MAX_TASK_DURATION_MIN = 24 * 60  # #249: дольше суток — просто не проставляем


def _link_block_sync(eng, block: dict) -> Optional[str]:
    from core.repos.tasks_tables import task_status, tasks

    start_at, end_at = block["start_at"], block["end_at"]
    reason = (block.get("reason") or "").strip()
    title = f"🚫 {reason}" if reason else "🚫 Занята (букинг)"
    span_days = (end_at.date() - start_at.date()).days
    note = f"букинг-блок #{block['id']}"
    if span_days > 0:
        note += f" · {start_at:%d.%m} – {end_at:%d.%m}"
    duration_min = int((end_at - start_at).total_seconds() // 60)
    if duration_min <= 0 or duration_min > _MAX_TASK_DURATION_MIN:
        duration_min = None

    owner = require_owner(block.get("user_id"))
    with eng.begin() as conn:
        sid = conn.execute(
            sa.select(task_status.c.id).where(task_status.c.code == "Not started")
        ).scalar()
        row = conn.execute(
            tasks.insert().values(
                title=title,
                status_id=sid,
                deadline=start_at,
                user_id=owner,
                note=note,
                duration_min=duration_min,
            ).returning(tasks.c.id)
        ).first()
    return str(row[0]) if row else None


def _set_block_link_sync(eng, block_id: int, task_id: str) -> None:
    from core.booking.tables import booking_block
    with eng.begin() as conn:
        conn.execute(
            booking_block.update().where(booking_block.c.id == block_id)
            .values(nexus_task_id=task_id)
        )


async def link_block(block: dict, *, engine=None) -> dict:
    """Create the linked Nexus task for a just-created booking_block, write its
    id back onto the block row. Never raises — a failed link must not break
    the block itself (booking still blocks slots either way)."""
    eng = engine or _engine()
    try:
        task_id = await asyncio.to_thread(_link_block_sync, eng, block)
        if task_id:
            await asyncio.to_thread(_set_block_link_sync, eng, block["id"], task_id)
            block = dict(block, nexus_task_id=task_id)
            logger.info("booking_block #%s linked → nexus_task_id=%s", block["id"], task_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("link_block #%s failed: %s", block.get("id"), e)
    return block


def _unlink_block_sync(eng, task_id: str, user_id: str) -> None:
    from core.repos.tasks_tables import task_status, tasks
    with eng.begin() as conn:
        aid = conn.execute(
            sa.select(task_status.c.id).where(task_status.c.code == "Archived")
        ).scalar()
        conn.execute(tasks.update().where(tasks.c.id == int(task_id), tasks.c.user_id == require_owner(user_id))
                     .values(status_id=aid))


async def unlink_block(nexus_task_id: Optional[str], user_id: str, *, engine=None) -> None:
    """Archive the linked task when a booking_block is removed. Never raises."""
    if not nexus_task_id:
        return
    try:
        await asyncio.to_thread(_unlink_block_sync, engine or _engine(), nexus_task_id, user_id)
        logger.info("booking_block task #%s archived (block removed)", nexus_task_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("unlink_block task #%s failed: %s", nexus_task_id, e)
