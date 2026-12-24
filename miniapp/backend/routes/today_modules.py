"""miniapp/backend/routes/today_modules.py — what the modules have for today (ADR-0063): their items next to the tasks
of the day, and a tick passed back to the module. Nexus keeps no state of an item. A module is one entry of MODULES."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core import atelier
from core.user_manager import get_user_id
from miniapp.backend._helpers import today_user_tz
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.today_modules")
router = APIRouter()

MODULES = {"atelier": {"title": "Уход", "link_title": "Ателье", "gateway": lambda: atelier.gateway()}}
_SILENT = 424                                  # the server is alive, the module is not: the tick waits in the queue


def part_of(hour: int) -> str:
    """The part of the day that is open now; the small hours still show the morning of the new day."""
    return "morning" if hour < 11 else "day" if hour < 17 else "evening"


def _now_hour(tz_offset: int) -> int:
    return (datetime.now(timezone.utc) + timedelta(hours=tz_offset)).hour


@router.get("/today/modules")
async def today_modules(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    day, tz_offset = await today_user_tz(tg_id)
    modules = []
    for code, module in MODULES.items():
        try:
            piece = await asyncio.to_thread(module["gateway"]().today, user_id, day)
        except Exception as e:  # noqa: BLE001 — a broken module never breaks the day
            logger.warning("today of %s failed: %s", code, type(e).__name__)
            piece = {"available": False, "generated_at": None, "url": None, "items": []}
        if piece["items"] or not piece["available"]:
            modules.append({"module": code, "title": module["title"], "link_title": module["link_title"], **piece})
    return {"day": day.isoformat(), "part": part_of(_now_hour(tz_offset)), "modules": modules}


class ActBody(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    step_id: str = Field(min_length=1, max_length=16)
    action: Literal["done", "undo"]
    day: date                                  # the day it was ticked for: a queued tick lands there
    key: str = Field(min_length=8, max_length=100)


@router.post("/today/modules/{module}/act")
async def today_module_act(module: str, body: ActBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    if module not in MODULES:
        raise HTTPException(status_code=404, detail="no such module")
    user_id = (await get_user_id(tg_id)) or ""
    today, _ = await today_user_tz(tg_id)
    try:
        return await asyncio.to_thread(
            MODULES[module]["gateway"]().today_act, user_id, item_id=body.item_id, step_id=body.step_id,
            action=body.action, day=body.day, key=body.key, today=today)
    except atelier.AtelierUnavailable:
        raise HTTPException(status_code=_SILENT, detail="Модуль не отвечает, отметка подождёт")
    except atelier.AtelierRejected as e:
        raise HTTPException(status_code=404 if e.code == "not_found" else 422, detail=e.code)
