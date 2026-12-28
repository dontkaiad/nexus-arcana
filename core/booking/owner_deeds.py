"""What booking and Zarya READ about the owner's tasks and works (#602): the one place that knows those tables.

When Zarya moves out, these functions become calls to the core and to Arcana («busy from … to …»); what calls them does
not change. Writing a task or a work for a booking is another dependency, still in `linkage.py`."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa

from arcana.repos.works_tables import work_status, works
from core.owner import require_owner
from core.repos.tasks_tables import task_category, task_status, tasks

# Закрытые статусы. Регистр РАЗНЫЙ: у задач Nexus 'Done'/'Archived', у works в PG
# 'done'/'archived' — поэтому сравниваем через lower() (#273).
DONE_CODES = ("done", "archived")


def _done(status_table):
    """SELECT id статусов «закрыто/архив» без учёта регистра кода."""
    return sa.select(status_table.c.id).where(sa.func.lower(status_table.c.code).in_(DONE_CODES))


def open_timed(engine, user_id: str, since: datetime, until: datetime) -> "tuple[list, list]":
    """Open tasks with a deadline and open works with a time in [since, until): (tasks, works).
    A task: id, title, deadline, duration_min, deadline_all_day. A work: id, title, scheduled_at, duration_min."""
    who = require_owner(user_id)
    with engine.connect() as conn:
        t = conn.execute(
            sa.select(tasks.c.id, tasks.c.title, tasks.c.deadline, tasks.c.duration_min, tasks.c.deadline_all_day)
            .where(tasks.c.user_id == who, tasks.c.status_id.notin_(_done(task_status)),
                   tasks.c.deadline >= since, tasks.c.deadline < until)).fetchall()
        # work_status may lack the Done/Archived codes on older DBs — notin_ of an empty subquery is still fine
        w = conn.execute(
            sa.select(works.c.id, works.c.title, works.c.scheduled_at, works.c.duration_min)
            .where(works.c.user_id == who, works.c.status_id.notin_(_done(work_status)),
                   works.c.scheduled_at >= since, works.c.scheduled_at < until)).fetchall()
    return t, w


def open_to_show(engine, user_id: str) -> list:
    """Open tasks with a deadline or a reminder, by id: what the calendar feed of tasks is made of (ADR-0047).
    The owner is compared strictly; the caller refuses an empty one."""
    q = (sa.select(tasks.c.id, tasks.c.title, tasks.c.deadline, tasks.c.deadline_all_day, tasks.c.reminder,
                   tasks.c.duration_min, tasks.c.for_sitter, task_category.c.code.label("category"))
         .select_from(tasks.outerjoin(task_category, tasks.c.category_id == task_category.c.id))
         .where(tasks.c.user_id == user_id, tasks.c.status_id.notin_(_done(task_status)),
                sa.or_(tasks.c.deadline.isnot(None), tasks.c.reminder.isnot(None)))
         .order_by(tasks.c.id))
    with engine.connect() as conn:
        return conn.execute(q).fetchall()


def open_task_titled(engine, user_id: str, title: str) -> Optional[int]:
    with engine.connect() as conn:
        return conn.execute(
            sa.select(tasks.c.id).select_from(tasks.join(task_status, task_status.c.id == tasks.c.status_id))
            .where(tasks.c.user_id == user_id, tasks.c.title == title, task_status.c.code.notin_(["Done", "Archived"]))
            .order_by(tasks.c.id)).scalar()


def task_title_and_status(engine, user_id: str, task_id: int):
    """(title, code) of the owner's task, None for no such task."""
    with engine.connect() as conn:
        return conn.execute(
            sa.select(tasks.c.title, task_status.c.code).select_from(tasks.join(task_status, task_status.c.id == tasks.c.status_id))
            .where(tasks.c.id == task_id, tasks.c.user_id == user_id)).first()
