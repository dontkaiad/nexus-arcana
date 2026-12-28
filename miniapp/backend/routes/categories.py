"""miniapp/backend/routes/categories.py — GET /api/categories?type=task|expense|income|list|memory."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from arcana.repos.grimoire_repo import category_labels as grimoire_labels
from core import categories
from core.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES
from core.list_manager import LIST_CATEGORIES
from core.repos import tasks_repo
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.categories")

router = APIRouter()


def _task_categories_sync() -> list:
    return tasks_repo.category_codes()


def _for_tasks(code: str) -> bool:
    """Денежные и списочные категории задаче не предлагаются (уже стоящая всё равно показывается)."""
    return categories.find(code) is None or categories.find(code, categories.TASKS) is not None


def _offered_and_frequent(user_id: str) -> tuple[list, list]:
    """Task categories, and up to four of them the owner's tasks use most."""
    offered = [c for c in _task_categories_sync() if _for_tasks(c)]
    if not user_id:
        return offered, []
    return offered, [c for c in tasks_repo.categories_by_use(user_id) if c in offered][:4]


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
        # `care` is offered only for a new thing: it is no section of the lists, such a thing goes to the Atelier
        return {"type": type, "categories": list(LIST_CATEGORIES), "care": categories.CARE}
    elif type == "work":
        # 🔮 Работы Арканы — метки категорий из бота (arcana/handlers/works.py)
        from arcana.handlers.works import WORK_CATEGORY_MAP
        cats = list(WORK_CATEGORY_MAP.values())
    elif type == "grimoire":
        # 📖 Гримуар — display-лейблы категорий
        cats = grimoire_labels()
    else:  # memory
        from miniapp.backend.routes.memory import CANONICAL_CATEGORIES
        cats = list(CANONICAL_CATEGORIES)

    return {"type": type, "categories": cats}
