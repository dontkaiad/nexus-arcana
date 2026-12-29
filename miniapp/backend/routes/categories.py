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
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.categories")

router = APIRouter()


def _task_categories_sync() -> list:
    return tasks_repo.category_codes()


def _for_tasks(code: str) -> bool:
    """Денежные и списочные категории задаче не предлагаются (уже стоящая всё равно показывается)."""
    return categories.find(code) is None or categories.find(code, categories.TASKS) is not None


def _offered() -> tuple[list, list]:
    """Task categories, and those that stand in the card of a task at once."""
    offered = [c for c in _task_categories_sync() if _for_tasks(c)]
    front = [categories.get(k) for k in categories.TASK_FRONT]
    return offered, [c for f in front for c in offered if categories.find(c, categories.TASKS) is f]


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
        cats, front = await asyncio.to_thread(_offered)
        return {"type": type, "categories": cats, "front": front}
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
