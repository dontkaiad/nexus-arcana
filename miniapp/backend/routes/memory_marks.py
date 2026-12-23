"""miniapp/backend/routes/memory_marks.py — PATCH /api/memory/{id}/marks: the owner's hand on the card of a fact (#423).

Two marks: `locked` (the owner's lock: the sitter and a foreign agent never see the fact; her own agent and she do) and `offer_unasked` (false: found by
a direct question, never offered in the first call of an agent). Only the owner's hand sets or clears the lock. Only the API; the control on the card
is not built yet (see docs/specs/MEMORY.md)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, model_validator

from core.repos import pg_memory_marks_repo as repo
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id

router = APIRouter()


class MarksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locked: Optional[bool] = None
    offer_unasked: Optional[bool] = None

    @model_validator(mode="after")
    def _something(self):
        if self.locked is None and self.offer_unasked is None:
            raise ValueError("nothing to set")
        return self


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


@router.get("/memory/{fact_id}/marks")
async def get_marks(fact_id: int, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    got = await asyncio.to_thread(repo.get_marks, await _owner(tg_id), fact_id)
    if got is None:
        raise HTTPException(status_code=404, detail="not found")
    return got


@router.patch("/memory/{fact_id}/marks")
async def set_marks(fact_id: int, body: MarksBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    got = await asyncio.to_thread(repo.set_marks, await _owner(tg_id), fact_id, locked=body.locked, offer_unasked=body.offer_unasked)
    if got is None:
        raise HTTPException(status_code=404, detail="not found")
    return got
