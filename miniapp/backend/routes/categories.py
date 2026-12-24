"""miniapp/backend/routes/categories.py — GET /api/categories?type=task|expense|income|list|memory."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select

from core import categories
from core.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES
from core.list_manager import LIST_CATEGORIES
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.categories")

router = APIRouter()


def _task_categories_sync() -> list:
    from nexus.repos.pg_tasks_repo import get_engine
    from nexus.repos.tasks_tables import task_category
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(task_category.c.code).order_by(task_category.c.id)
        ).fetchall()
    return [r[0] for r in rows]


def _for_tasks(code: str) -> bool:
    """Денежные и списочные категории задаче не предлагаются (уже стоящая всё равно показывается)."""
    return categories.find(code) is None or categories.find(code, categories.TASKS) is not None


def _offered_and_frequent(user_id: str) -> tuple[list, list]:
    """Task categories, and up to four of them the owner's tasks use most."""
    from nexus.repos.pg_tasks_repo import get_engine
    from nexus.repos.tasks_tables import task_category, tasks
    offered = [c for c in _task_categories_sync() if _for_tasks(c)]
    if not user_id:
        return offered, []
    query = (select(task_category.c.code).join(tasks, tasks.c.category_id == task_category.c.id)
             .where(tasks.c.user_id == user_id).group_by(task_category.c.code)
             .order_by(func.count().desc(), task_category.c.code))
    with get_engine().connect() as conn:
        used = [r[0] for r in conn.execute(query).fetchall()]
    return offered, [c for c in used if c in offered][:4]


@router.get("/categories")
async def get_categories(
    tg_id: int = Depends(current_user_id),
    type: str = Query("task", description="task|expense|income|list|memory"),
) -> dict[str, Any]:
    allowed = {"task", "expense", "income", "list", "memory", "work", "grimoire"}
    if type not in allowed:
        raise HTTPException(status_code=400, detail=f"type must be one of {sorted(allowed)}")

    if type == "task":
        import asyncio
        user_id = (await get_user_id(tg_id)) or ""
        cats, frequent = await asyncio.to_thread(_offered_and_frequent, user_id)
        return {"type": type, "categories": cats, "frequent": frequent}
    elif type == "expense":
        cats = list(EXPENSE_CATEGORIES)
    elif type == "income":
        cats = list(INCOME_CATEGORIES)
    elif type == "list":
        cats = list(LIST_CATEGORIES)
    elif type == "work":
        # 🔮 Работы Арканы — метки категорий из бота (arcana/handlers/works.py)
        from arcana.handlers.works import WORK_CATEGORY_MAP
        cats = list(WORK_CATEGORY_MAP.values())
    elif type == "grimoire":
        # 📖 Гримуар — display-лейблы категорий (arcana/repos/pg_grimoire_repo.py)
        from arcana.repos.pg_grimoire_repo import _CODE_TO_DISPLAY
        cats = list(_CODE_TO_DISPLAY.values())
    else:  # memory
        from miniapp.backend.routes.memory import CANONICAL_CATEGORIES
        cats = list(CANONICAL_CATEGORIES)

    return {"type": type, "categories": cats}
