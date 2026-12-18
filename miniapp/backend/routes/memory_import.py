"""miniapp/backend/routes/memory_import.py — /api/memory/import: review of imported facts (ADR-0053)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from core.repos import pg_memory_import_repo as repo
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id

router = APIRouter()


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


class ReviewBody(BaseModel):
    """Either `ids` (one by one, undo) or a group: `project`, `person_id` or `cat_id` (all of it)."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject", "reset"]
    ids: Optional[List[int]] = Field(default=None, max_length=5000)
    project: Optional[str] = Field(default=None, min_length=1, max_length=200)
    person_id: Optional[int] = None
    cat_id: Optional[int] = None


@router.get("/memory/import/groups")
async def import_groups(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await asyncio.to_thread(repo.groups, await _owner(tg_id))


@router.get("/memory/import/facts")
async def import_facts(project: Optional[str] = Query(None, min_length=1, max_length=200), person_id: Optional[int] = None,
                       cat_id: Optional[int] = None, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    items = await asyncio.to_thread(repo.facts, user_id, project=project, person_id=person_id, cat_id=cat_id)
    return {"facts": items}


@router.post("/memory/import/review")
async def import_review(body: ReviewBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    if body.ids is None and body.project is None and body.person_id is None and body.cat_id is None:
        raise HTTPException(status_code=422, detail="ids or a group is required")
    if body.action == "reset" and body.ids is None:
        raise HTTPException(status_code=422, detail="reset needs ids")
    ids = await asyncio.to_thread(repo.review, user_id, body.action, ids=body.ids, project=body.project,
                                  person_id=body.person_id, cat_id=body.cat_id)
    return {"changed": len(ids), "ids": ids}
