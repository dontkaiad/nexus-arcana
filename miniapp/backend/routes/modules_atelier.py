"""miniapp/backend/routes/modules_atelier.py — what the standalone Atelier expects from Nexus (heylark-atelier
docs/API.md): where the owner is, and a message to her. Both only under the Atelier's own token and only for the owner's
accounts."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core.bot_notify import notify_user
from core.config import config
from core.location import get_user_city, get_user_tz
from core.mcp_tasks import DailyLimiter
from core.user_manager import get_user_id
from miniapp.backend.module_atelier_auth import module_atelier_gate

logger = logging.getLogger("miniapp.modules_atelier")

router = APIRouter(dependencies=[Depends(module_atelier_gate)])

NOTIFY_PER_DAY = 100
_notify_limiter = DailyLimiter(NOTIFY_PER_DAY)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OwnerBody(_Body):
    tg_id: int


class NotifyBody(_Body):
    tg_id: int
    text: str = Field(min_length=1, max_length=1000, pattern=r"^[^<]*$")      # no markup: her things are escaped text
    undo_id: Optional[int] = Field(default=None, ge=1)


async def _owner_user_id(tg_id: int) -> str:
    """The user id behind `tg_id` when it is one of the owner's accounts; anything else is «not found»."""
    owner = await get_user_id(config.nexus_atelier_owner_tg_id)
    if not owner or tg_id not in config.allowed_ids or await get_user_id(tg_id) != owner:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "not found"})
    return owner


@router.post("/modules/atelier/owner")
async def atelier_owner(body: OwnerBody) -> Dict[str, Any]:
    user_id = await _owner_user_id(body.tg_id)
    return {"tz_offset": await get_user_tz(body.tg_id), "city": await get_user_city(body.tg_id, user_id) or ""}


@router.post("/modules/atelier/notify")
async def atelier_notify(body: NotifyBody) -> Dict[str, Any]:
    await _owner_user_id(body.tg_id)
    wait = _notify_limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="daily limit", headers={"Retry-After": str(wait)})
    markup = None
    # the button undoes a write of whoever Nexus treats as the Atelier: while that is the code here, an id from the
    # standalone journal would undo some other record, so there is no button
    if body.undo_id is not None and getattr(config, "atelier_backend", "local") == "api":
        markup = {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"mcp_obraz_undo:{body.undo_id}"}]]}
    try:
        sent = await notify_user(body.tg_id, body.text, "nexus", reply_markup=markup)
    except Exception as e:  # noqa: BLE001
        logger.warning("atelier notify failed (%s)", type(e).__name__)
        sent = False
    if sent is False:
        _notify_limiter.release()
        raise HTTPException(status_code=502, detail={"code": "not_sent", "message": "the message was not sent"})
    return {"sent": True}
