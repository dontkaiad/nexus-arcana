"""Which task the reminder of a cat app key is (ADR-0080). The task itself is written only through core/deeds."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from core.db import get_engine
from core.owner import require_owner


def get(user_id: str, key: str) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(text("SELECT fingerprint, cat_id, task_id, ends_on FROM cat_reminders "
                           "WHERE user_id = :u AND key = :k"), {"u": require_owner(user_id), "k": key}).first()
    return dict(r._mapping) if r else None


def save(user_id: str, key: str, *, fingerprint: str, cat_id: int, task_id: Optional[int], ends_on: Optional[date]) -> None:
    with get_engine().begin() as c:
        c.execute(text(
            "INSERT INTO cat_reminders (user_id, key, fingerprint, cat_id, task_id, ends_on) "
            "VALUES (:u, :k, :f, :c, :t, :e) ON CONFLICT (user_id, key) DO UPDATE SET fingerprint = :f, cat_id = :c, "
            "task_id = :t, ends_on = :e, updated_at = now()"),
            {"u": require_owner(user_id), "k": key, "f": fingerprint, "c": cat_id, "t": task_id, "e": ends_on})


def delete(user_id: str, key: str) -> None:
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM cat_reminders WHERE user_id = :u AND key = :k"), {"u": require_owner(user_id), "k": key})


def ended(user_id: str, today: date) -> List[Dict[str, Any]]:
    """Reminders whose course is over and that still have a task."""
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(text(
            "SELECT key, task_id FROM cat_reminders WHERE user_id = :u AND task_id IS NOT NULL AND ends_on < :d "
            "ORDER BY key"), {"u": require_owner(user_id), "d": today})]


def forget_task(user_id: str, key: str) -> None:
    """The task is closed for good; the fingerprint stays, so the same request does not bring it back."""
    with get_engine().begin() as c:
        c.execute(text("UPDATE cat_reminders SET task_id = NULL, updated_at = now() WHERE user_id = :u AND key = :k"),
                  {"u": require_owner(user_id), "k": key})


def open_task(user_id: str, cat_id: int, title: str) -> Optional[int]:
    """An open task of this cat with this title that no key holds: what an attempt that died left behind."""
    with get_engine().connect() as c:
        return c.execute(text(
            "SELECT t.id FROM tasks t JOIN task_status s ON s.id = t.status_id "
            "WHERE t.user_id = :u AND t.cat_id = :c AND t.title = :t AND s.code NOT IN ('Done', 'Archived') "
            "AND NOT EXISTS (SELECT 1 FROM cat_reminders r WHERE r.task_id = t.id) ORDER BY t.id DESC LIMIT 1"),
            {"u": require_owner(user_id), "c": cat_id, "t": title}).scalar()
