"""miniapp/backend/routes/assistants.py — «Что меняли помощники» (#495): the feed of assistants' writes and its undo,
for the owner's own screen only."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from core import assistant_writes
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes.writes import _register_deed_ports

router = APIRouter()


class UndoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: List[str] = Field(min_length=1, max_length=50)


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


@router.get("/assistants/writes")
async def writes(cursor: Optional[str] = Query(None, max_length=200), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        assistant_writes.parse_cursor(cursor)
    except ValueError:
        raise HTTPException(status_code=422, detail="bad cursor")
    return await assistant_writes.feed(user_id, cursor)


@router.post("/assistants/undo")
async def undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _register_deed_ports()                  # an undone task moves its reminders too
    try:
        return {"results": await assistant_writes.undo(user_id, body.keys, tg_id=tg_id)}
    except ValueError:
        raise HTTPException(status_code=422, detail="bad key")
