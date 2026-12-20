"""miniapp/backend/routes/mcp_arcana_inventory.py — the Arcana inventory (the practice tab) for kai-mcp (#445, ADR-0061).

Under the practice gate `mcp_practice_gate` (ADR-0040): the Arcana inventory is part of the practice domain, so the token that
already creates her own practice reads and adds to it, and no other token does. Everything in the body:
  • `POST /api/mcp/practice/inventory` — the live Arcana inventory (barter left out), a part of the name to search, a limit;
  • `POST /api/mcp/practice/inventory/add` — 1..30 new things (name, quantity, Arcana category, note, expiry); a name already
    there is skipped and named in the answer; a name or note matching a client name is refused (422 client_name);
  • `POST /api/mcp/practice/inventory/undo` — undo one addition of THIS token, not older than 7 days; the same function as
    the «Отменить» button.
No change or delete of existing rows, no barter, no shopping or checklist rows, no works. No LLM. Names of things never reach
the logs or alerts. The owner gets «📦 Claude добавил в инвентарь Арканы …» in Nexus with an undo button.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from arcana.repos.pg_clients_repo import PgClientsRepo
from core import mcp_lists as ml
from core.bot_notify import notify_user
from core.mcp_memory import McpMemoryError
from core.mcp_tasks import DailyLimiter
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id
from miniapp.backend.mcp_practice_auth import mcp_practice_gate

logger = logging.getLogger("miniapp.mcp_arcana_inventory")

router = APIRouter()
_clients_repo = PgClientsRepo()

_write_limiter = DailyLimiter(ml.WRITE_LIMIT_PER_DAY)
_undo_limiter = DailyLimiter(ml.UNDO_LIMIT_PER_DAY)

_UNDO_STATUS = {"not_found": 404, "expired": 410, "changed": 409}
_Category = Literal[ml.ARCANA_CATEGORIES]                   # type: ignore[valid-type]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InventoryBody(_Body):
    query: Optional[str] = Field(default=None, max_length=100)
    limit: int = Field(default=200, ge=1, le=ml.READ_LIMIT_MAX)


class ItemBody(_Body):
    name: str = Field(min_length=1, max_length=200)
    quantity: Optional[float] = Field(default=None, gt=0, le=10000)
    category: Optional[_Category] = None
    note: Optional[str] = Field(default=None, max_length=500)
    expires_at: Optional[dt.date] = None


class AddBody(_Body):
    items: List[ItemBody] = Field(min_length=1, max_length=ml.ITEMS_MAX)


class UndoBody(_Body):
    undo_id: int = Field(ge=1)


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=409, detail={"code": "no_owner", "message": "owner is not configured"})
    return user_id


async def _client_names(user_id: str) -> List[str]:
    """Client names, without her own card. A failed read is 503: nothing is written unchecked."""
    try:
        return [c.name for c in await _clients_repo.list_all(user_id) if (c.type_code or "") != "self" and c.name]
    except Exception as e:  # noqa: BLE001
        logger.warning("mcp arcana inventory: client list failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "client_check_failed",
                                                     "message": "could not check the names against clients, try later"})


def _daily(limiter: DailyLimiter) -> None:
    wait = limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="daily limit", headers={"Retry-After": str(wait)})


async def _tell_owner(tg_id: int, text: str, markup: Optional[dict] = None) -> None:
    try:
        await notify_user(tg_id, text, "nexus", reply_markup=markup)
    except Exception as e:  # noqa: BLE001
        logger.warning("mcp arcana inventory notify failed (%s)", type(e).__name__)


@router.post("/mcp/practice/inventory", dependencies=[Depends(mcp_practice_gate)])
async def mcp_arcana_inventory(body: InventoryBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    try:
        return await asyncio.to_thread(ml.list_arcana_inventory, user_id, body.query, body.limit)
    except McpMemoryError as e:
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        logger.warning("mcp arcana inventory read failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "read_failed", "message": "the inventory is unavailable"})


@router.post("/mcp/practice/inventory/add", dependencies=[Depends(mcp_practice_gate)])
async def mcp_arcana_inventory_add(body: AddBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    names = await _client_names(user_id)
    _daily(_write_limiter)
    items = [i.model_dump() for i in body.items]
    try:
        res = await asyncio.to_thread(ml.add_arcana_inventory, user_id, items, names)
    except McpMemoryError as e:
        _write_limiter.release()
        if e.code == "client_name":
            logger.warning("mcp arcana inventory: a name matched a client")     # neither the name nor the client
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        _write_limiter.release()
        logger.warning("mcp arcana inventory add failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "the inventory is unavailable"})
    if res["undo_id"] is None:                    # everything was there already
        _write_limiter.release()
        return ml.public(res)
    await _tell_owner(tg_id, ml.chat_text(res["_names"], arcana=True), ml.undo_keyboard(res["undo_id"]))
    await ml.send_alert(ml.alert_written(res["undo_id"], len(res["added"]), ml.ARCANA_ACTIONS[0]))
    return ml.public(res)


@router.post("/mcp/practice/inventory/undo", dependencies=[Depends(mcp_practice_gate)])
async def mcp_arcana_inventory_undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_undo_limiter)
    try:
        res = await asyncio.to_thread(ml.undo, user_id, body.undo_id, ml.ARCANA_ACTIONS)   # only this token's own
    except Exception as e:  # noqa: BLE001
        _undo_limiter.release()
        logger.warning("mcp arcana inventory undo failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "undo_failed", "message": "the inventory is unavailable"})
    outcome = res["outcome"]
    if outcome in _UNDO_STATUS:
        _undo_limiter.release()
        raise HTTPException(status_code=_UNDO_STATUS[outcome], detail={"code": outcome, "message": ml.UNDO_WORDS[outcome]})
    if outcome == "already_undone":
        _undo_limiter.release()
        return {"status": "already_undone", "id": res["ref_id"]}
    if outcome == "undone":
        await _tell_owner(tg_id, ml.undo_chat_text(res["removed"], res["kept"]))
        await ml.send_alert(ml.alert_undone(res["ref_id"], res["removed"], ml.ARCANA_ACTIONS[0]))
    return {"status": outcome, "id": res["ref_id"], "removed": res.get("removed", 0), "kept": res.get("kept", 0)}
