"""Which task the reminder of a cat app key is (ADR-0080). The task itself is written only through core/deeds."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from core.db import get_engine
from core.owner import require_owner


def get(user_id: str, key: str) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(text("SELECT fingerprint, cat_id, title, task_id, ends_on, updated_at FROM cat_reminders "
                           "WHERE user_id = :u AND key = :k"), {"u": require_owner(user_id), "k": key}).first()
    return dict(r._mapping) if r else None


def save(user_id: str, key: str, *, fingerprint: str, cat_id: int, title: str, task_id: Optional[int],
         ends_on: Optional[date]) -> None:
    """`fingerprint=''` is the claim written BEFORE the task: whatever appears after it under this title is ours."""
    with get_engine().begin() as c:
        c.execute(text(
            "INSERT INTO cat_reminders (user_id, key, fingerprint, cat_id, title, task_id, ends_on) "
            "VALUES (:u, :k, :f, :c, :n, :t, :e) ON CONFLICT (user_id, key) DO UPDATE SET fingerprint = :f, cat_id = :c, "
            "title = :n, task_id = :t, ends_on = :e, updated_at = now()"),
            {"u": require_owner(user_id), "k": key, "f": fingerprint, "c": cat_id, "n": title, "t": task_id, "e": ends_on})


def delete(user_id: str, key: str) -> None:
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM cat_reminders WHERE user_id = :u AND key = :k"), {"u": require_owner(user_id), "k": key})


def ended(user_id: str, today: date) -> List[str]:
    """Keys whose course is over and that may still have a task."""
    with get_engine().connect() as c:
        return list(c.execute(text(
            "SELECT key FROM cat_reminders WHERE user_id = :u AND ends_on < :d AND (task_id IS NOT NULL OR fingerprint = '') "
            "ORDER BY key"), {"u": require_owner(user_id), "d": today}).scalars())


def forget_task(user_id: str, key: str) -> None:
    """The task is closed for good; the fingerprint stays, so the same request does not bring it back."""
    with get_engine().begin() as c:
        c.execute(text("UPDATE cat_reminders SET task_id = NULL, updated_at = now() WHERE user_id = :u AND key = :k"),
                  {"u": require_owner(user_id), "k": key})


def leftovers(user_id: str, *, cat_id: int, title: str, since: datetime) -> List[int]:
    """Open tasks an attempt that died or half-failed left after its claim: made after it, same title, the same cat or none
    yet, held by no key."""
    with get_engine().connect() as c:
        return list(c.execute(text(
            "SELECT t.id FROM tasks t JOIN task_status s ON s.id = t.status_id "
            "WHERE t.user_id = :u AND t.title = :n AND (t.cat_id = :c OR t.cat_id IS NULL) AND t.created_at >= :since "
            "AND s.code NOT IN ('Done', 'Archived') AND NOT EXISTS (SELECT 1 FROM cat_reminders r WHERE r.task_id = t.id) "
            "ORDER BY t.id"), {"u": require_owner(user_id), "c": cat_id, "n": title, "since": since}).scalars())


def built(user_id: str, task_id: int, *, cat_id: int, daily: bool) -> bool:
    """The task got everything asked: the cat and, for a course, the repeat."""
    with get_engine().connect() as c:
        r = c.execute(text("SELECT cat_id, repeat_id IS NOT NULL AS repeats FROM tasks WHERE id = :i AND user_id = :u"),
                      {"i": task_id, "u": require_owner(user_id)}).first()
    return bool(r) and r.cat_id == cat_id and (r.repeats or not daily)
