"""miniapp/backend/routes/memory_repeats.py — /api/memory/repeats: clusters of repeated statements (ADR-0056)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from core.people import owner_fact
from core.rag import _embed
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_repeats_repo as repo
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id

router = APIRouter()


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


class DecisionBody(BaseModel):
    """`accept` keeps the statement in one fact and takes it out of the others, `reject` says these are different things."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "reject", "undo"]


def _decide(user_id: str, cluster_id: int, action: str) -> int:
    result = {"accept": repo.accept, "reject": repo.reject, "undo": repo.undo}[action](user_id, cluster_id)
    rows = result["reindex"]
    if rows:                                                          # empty vectors: those facts stay without one
        vectors = _embed([owner_fact(r["fact"], r["related_to"], r["person_id"]) for r in rows], input_type="document")
        for row, vector in zip(rows, vectors):
            cleanup.set_vector(user_id, row["id"], vector)
    return result["changed"]


@router.get("/memory/repeats")
async def repeats(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return {"clusters": await asyncio.to_thread(repo.live, await _owner(tg_id))}


@router.get("/memory/repeats/count")
async def repeats_count(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return {"clusters": await asyncio.to_thread(repo.count_open, await _owner(tg_id))}


@router.post("/memory/repeats/{cluster_id}")
async def repeats_decide(cluster_id: int, body: DecisionBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        return {"changed": await asyncio.to_thread(_decide, user_id, cluster_id, body.action)}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except repo.Outdated:
        raise HTTPException(status_code=409, detail="outdated")
