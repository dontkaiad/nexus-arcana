"""miniapp/backend/routes/memory_inbox.py — /api/memory/inbox: «На решении», one list of everything that waits for the owner (#422).

Only the API: the cards of every kind in one list with a filter by kind, and one way to decide a card. The screen itself is described in
docs/specs/MEMORY.md (cards, what each shows, the buttons)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from core import memory_inbox, memory_proposal_ui, memory_write
from core.repos import pg_memory_consolidate_repo as consolidate
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id

router = APIRouter()

_HTTP = {"not_found": 404, "already": 409, "changed_since": 409, "outdated": 409,
         "bad_action": 422, "empty_text": 422, "no_such_person": 404}


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


class DecisionBody(BaseModel):
    """`accept` / `reject` / `undo` for every kind, `reject_facts` on a cleanup card. `text` replaces the proposed summary, `person_id` moves
    a cleanup group to another card, `choice` picks the current value on a «what is now?» card (all with `accept`)."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "reject", "reject_facts", "undo"]
    text: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    person_id: Optional[int] = None
    choice: Optional[int] = Field(default=None, ge=0, le=50)


@router.get("/memory/inbox")
async def inbox_cards(kind: Optional[Literal["import", "cleanup", "inference", "similar", "extracted", "repeat", "merge"]] = None,
                      status: Literal["pending", "decided"] = "pending", limit: int = Query(100, ge=1, le=500),
                      offset: int = Query(0, ge=0), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await asyncio.to_thread(memory_inbox.cards, await _owner(tg_id), kind=kind, status=status, limit=limit, offset=offset)


@router.get("/memory/inbox/count")
async def inbox_count(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    from core.repos import pg_memory_inbox_repo as inbox
    return await asyncio.to_thread(inbox.count, await _owner(tg_id))


async def _ask_repeats(tg_id: int, user_id: str, made: List[int]) -> None:
    from miniapp.backend.routes.writes import notify_user
    waiting = await asyncio.to_thread(consolidate.on_open_cards, user_id)
    for fact_id in made:
        found = await memory_write.ask_repeat(user_id, fact_id, exclude=waiting)
        if found:
            await notify_user(tg_id, memory_proposal_ui.note(found), bot="nexus", reply_markup=memory_proposal_ui.keyboard(found))


@router.post("/memory/inbox/{proposal_id}")
async def inbox_decide(proposal_id: int, body: DecisionBody, background: BackgroundTasks,
                       tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        res = await memory_inbox.decide(user_id, proposal_id, body.action, text=body.text, person_id=body.person_id, choice=body.choice)
    except memory_inbox.Refused as e:
        raise HTTPException(status_code=_HTTP.get(e.code, 422), detail=e.code)
    if res["ask"]:
        background.add_task(_ask_repeats, tg_id, user_id, res["ask"])
    return {"outcome": res["outcome"], "kind": res["kind"], "counts": res["counts"]}
