"""miniapp/backend/routes/memory_import.py — /api/memory/import: review of imported facts (ADR-0053)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from core import memory_proposal_ui, memory_write
from core.rag import _embed
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_consolidate_repo as consolidate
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
                       cat_id: Optional[int] = None, section_id: Optional[int] = None,
                       tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    items = await asyncio.to_thread(repo.facts, user_id, project=project, person_id=person_id, cat_id=cat_id,
                                    section_id=section_id)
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


# ── cleanup proposals: one card per group of facts (ADR-0054) ────────────────

class DecisionBody(BaseModel):
    """`reject` drops the proposal, `reject_facts` rejects its source facts. `text` replaces the proposed summary,
    `person_id` moves the group to another card, `choice` picks the current value on a question card (all with `accept`)."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "reject", "reject_facts", "undo"]
    text: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    person_id: Optional[int] = None
    choice: Optional[int] = Field(default=None, ge=0, le=50)      # «что сейчас?»: the index of the option she picked


def _accept(user_id: str, group_id: int, body: DecisionBody) -> Tuple[int, List[int]]:
    result, to_embed = cleanup.accept(user_id, group_id, summary=body.text, person_id=body.person_id, choice=body.choice)
    # a consolidation makes several facts at once (the current one and its older values)
    pairs = to_embed if isinstance(to_embed, list) else [(result, to_embed)] if to_embed else []
    if pairs:
        vectors = _embed([t for _, t in pairs], input_type="document")  # empty: the facts stay without a vector
        for (fact_id, _), vector in zip(pairs, vectors or []):
            cleanup.set_vector(user_id, fact_id, vector)
    # the current fact of a consolidation that made a new row: ask if Memory already has it (repeats across chunks)
    return result, [result] if isinstance(to_embed, list) and any(i == result for i, _ in pairs) else []


async def _ask_repeats(tg_id: int, user_id: str, made: List[int]) -> None:
    from miniapp.backend.routes.writes import notify_user
    waiting = await asyncio.to_thread(consolidate.on_open_cards, user_id)
    for fact_id in made:
        found = await memory_write.ask_repeat(user_id, fact_id, exclude=waiting)
        if found:
            await notify_user(tg_id, memory_proposal_ui.note(found), bot="nexus",
                              reply_markup=memory_proposal_ui.keyboard(found))


class PartBody(BaseModel):
    """One part of a «split» card: `remove` it, `move` it to another person's card (`person_id`), or `restore` it."""
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0, le=50)
    action: Literal["remove", "move", "restore"]
    person_id: Optional[int] = None


@router.post("/memory/import/cleanup/{group_id}/part")
async def cleanup_part(group_id: int, body: PartBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    try:
        parts = await asyncio.to_thread(cleanup.edit_part, await _owner(tg_id), group_id, body.index, body.action, body.person_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"parts": parts}


@router.get("/memory/import/cleanup")
async def cleanup_groups(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return {"groups": await asyncio.to_thread(cleanup.live, await _owner(tg_id))}


@router.post("/memory/import/cleanup/{group_id}")
async def cleanup_decide(group_id: int, body: DecisionBody, background: BackgroundTasks,
                         tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        if body.action == "accept":
            result, made = await asyncio.to_thread(_accept, user_id, group_id, body)
            if made:
                background.add_task(_ask_repeats, tg_id, user_id, made)
            return {"result_id": result}
        act = {"reject": cleanup.reject, "reject_facts": cleanup.reject_facts, "undo": cleanup.undo}[body.action]
        ids = await asyncio.to_thread(act, user_id, group_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except cleanup.Outdated:
        raise HTTPException(status_code=409, detail="outdated")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"ids": ids}
