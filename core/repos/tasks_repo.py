"""The door to task data for handlers and routes that may not import the PG adapter (#368)."""
from __future__ import annotations


def category_codes() -> list:
    from core.repos.pg_tasks_repo import category_codes_sync
    return category_codes_sync()


def categories_by_use(user_id: str) -> list:
    from core.repos.pg_tasks_repo import categories_by_use_sync
    return categories_by_use_sync(user_id)
