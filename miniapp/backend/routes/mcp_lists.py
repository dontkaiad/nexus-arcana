"""miniapp/backend/routes/mcp_lists.py — the inventory in Nexus Lists for the MCP server kai-mcp (ADR-0061).

Routes under the gate `mcp_lists_gate` (Bearer required, a token of its own), everything in the body:
  • `POST /api/mcp/lists/inventory` — the live inventory (a part of the name to search, a limit);
  • `POST /api/mcp/lists/inventory/add` — 1..30 new things; a name already in the live inventory is skipped and named in
    the answer;
  • `POST /api/mcp/lists/shopping` and `/shopping/add` — the open shopping list and 1..30 new things on it, with an
    optional priority (#461); a name already on the open list is skipped;
  • `POST /api/mcp/lists/undo` — undo one addition of THIS token, not older than 7 days (the same function as the
    «Отменить» button in Nexus).
No changes to existing rows, no deletes but the undo, no Checklist, no Arcana (its inventory is under the
practice token, mcp_arcana_inventory.py; this undo never reaches it). No LLM. Names of things never
reach the logs or alerts: on an error only the exception type is logged, the log group gets the action, an id and a count.
The owner gets «📦 Claude добавил в инвентарь …» with an undo button.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import mcp_lists as ml
from core.bot_notify import notify_user
from core.mcp_memory import McpMemoryError
from core.mcp_tasks import DailyLimiter
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id
from miniapp.backend.mcp_lists_auth import mcp_lists_gate

logger = logging.getLogger("miniapp.mcp_lists")

router = APIRouter()

_write_limiter = DailyLimiter(ml.WRITE_LIMIT_PER_DAY)
_undo_limiter = DailyLimiter(ml.UNDO_LIMIT_PER_DAY)

_UNDO_STATUS = {"not_found": 404, "expired": 410, "changed": 409}
_Category = Literal[ml.CATEGORIES]                          # type: ignore[valid-type]
_Priority = Literal[ml.PRIORITIES]                          # type: ignore[valid-type]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InventoryBody(_Body):
    query: Optional[str] = Field(default=None, max_length=100)
    limit: int = Field(default=200, ge=1, le=ml.READ_LIMIT_MAX)


class ItemBody(_Body):
    name: str = Field(min_length=1, max_length=200)
    quantity: Optional[float] = Field(default=None, gt=0, le=10000)
    category: Optional[_Category] = None
    location: Optional[str] = Field(default=None, max_length=120)
    note: Optional[str] = Field(default=None, max_length=500)


class AddBody(_Body):
    items: List[ItemBody] = Field(min_length=1, max_length=ml.ITEMS_MAX)


class ShopItemBody(_Body):
    name: str = Field(min_length=1, max_length=200)
    quantity: Optional[float] = Field(default=None, gt=0, le=10000)
    category: Optional[_Category] = None
    note: Optional[str] = Field(default=None, max_length=500)
    priority: Optional[_Priority] = None


class ShopAddBody(_Body):
    items: List[ShopItemBody] = Field(min_length=1, max_length=ml.ITEMS_MAX)


class UndoBody(_Body):
    undo_id: int = Field(ge=1)


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=409, detail={"code": "no_owner", "message": "owner is not configured"})
    return user_id


def _daily(limiter: DailyLimiter) -> None:
    wait = limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="daily limit", headers={"Retry-After": str(wait)})


async def _tell_owner(tg_id: int, text: str, markup: Optional[dict] = None) -> None:
    try:
        await notify_user(tg_id, text, "nexus", reply_markup=markup)
    except Exception as e:  # noqa: BLE001
        logger.warning("mcp lists notify failed (%s)", type(e).__name__)


@router.post("/mcp/lists/inventory", dependencies=[Depends(mcp_lists_gate)])
async def mcp_inventory(body: InventoryBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        return await asyncio.to_thread(ml.list_inventory, user_id, body.query, body.limit)
    except McpMemoryError as e:
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        logger.warning("mcp lists read failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "read_failed", "message": "the lists are unavailable"})


@router.post("/mcp/lists/inventory/add", dependencies=[Depends(mcp_lists_gate)])
async def mcp_inventory_add(body: AddBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_write_limiter)
    items = [i.model_dump() for i in body.items]
    try:
        res = await asyncio.to_thread(ml.add_inventory, user_id, items)
    except McpMemoryError as e:
        _write_limiter.release()
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values, that is her things
        _write_limiter.release()
        logger.warning("mcp lists add failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "the lists are unavailable"})
    if res["undo_id"] is None:                    # everything was there already: nothing written, nothing to tell
        _write_limiter.release()
        return ml.public(res)
    await _tell_owner(tg_id, ml.chat_text(res["_names"]), ml.undo_keyboard(res["undo_id"]))
    await ml.send_alert(ml.alert_written(res["undo_id"], len(res["added"])))
    return ml.public(res)


@router.post("/mcp/lists/shopping", dependencies=[Depends(mcp_lists_gate)])
async def mcp_shopping(body: InventoryBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        return await asyncio.to_thread(ml.list_shopping, user_id, body.query, body.limit)
    except McpMemoryError as e:
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        logger.warning("mcp lists shopping read failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "read_failed", "message": "the lists are unavailable"})


@router.post("/mcp/lists/shopping/add", dependencies=[Depends(mcp_lists_gate)])
async def mcp_shopping_add(body: ShopAddBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_write_limiter)
    items = [i.model_dump() for i in body.items]
    try:
        res = await asyncio.to_thread(ml.add_shopping, user_id, items)
    except McpMemoryError as e:
        _write_limiter.release()
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values, that is her things
        _write_limiter.release()
        logger.warning("mcp lists shopping add failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "the lists are unavailable"})
    if res["undo_id"] is None:                    # everything was on the list already: nothing written, nothing to tell
        _write_limiter.release()
        return ml.public(res)
    await _tell_owner(tg_id, ml.chat_text(res["_names"], shopping=True), ml.undo_keyboard(res["undo_id"]))
    await ml.send_alert(ml.alert_written(res["undo_id"], len(res["added"]), ml.repo.SHOPPING_ADD))
    return ml.public(res)


@router.post("/mcp/lists/undo", dependencies=[Depends(mcp_lists_gate)])
async def mcp_lists_undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_undo_limiter)
    try:
        res = await asyncio.to_thread(ml.undo, user_id, body.undo_id, ml.NEXUS_ACTIONS)   # only this token's own
    except Exception as e:  # noqa: BLE001
        _undo_limiter.release()
        logger.warning("mcp lists undo failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "undo_failed", "message": "the lists are unavailable"})
    outcome = res["outcome"]
    if outcome in _UNDO_STATUS:
        _undo_limiter.release()
        raise HTTPException(status_code=_UNDO_STATUS[outcome], detail={"code": outcome, "message": ml.UNDO_WORDS[outcome]})
    if outcome == "already_undone":
        _undo_limiter.release()
        return {"status": "already_undone", "id": res["ref_id"]}
    if outcome == "undone":
        await _tell_owner(tg_id, ml.undo_chat_text(res["removed"], res["kept"], res["action"]))
        await ml.send_alert(ml.alert_undone(res["ref_id"], res["removed"], res["action"]))
    return {"status": outcome, "id": res["ref_id"], "removed": res.get("removed", 0), "kept": res.get("kept", 0)}
