"""miniapp/backend/routes/today_modules.py — what the modules have for today and for the week (ADR-0063): their items next to
the tasks, and a tick passed back to the module. Nexus keeps no state of an item, only where the owner put its card in the
plan of one day. A module is one entry of MODULES."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from core import atelier, pending_kv
from core.atelier import care_day
from core.user_manager import get_user_id
from miniapp.backend._helpers import today_user_tz
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.today_modules")
router = APIRouter()

MODULES = {"atelier": {"title": "Уход", "link_title": "Ателье", "gateway": lambda: atelier.gateway()}}
_SILENT = 424                                  # the server is alive, the module is not: the tick waits in the queue
_WEEK = 7
_AHEAD = 84                                    # the Atelier answers for 92 days around today
_MOVES_TTL = 24 * 3600                         # a card is put elsewhere for one day, never for good


def _moves(tg_id: int, module: str, day: date) -> Dict[str, str]:
    """Where she put the cards of this day: {card: "HH:MM"}. Another day starts from the usual hours."""
    kept = pending_kv.get(tg_id, f"module_moves:{module}", ttl=_MOVES_TTL) or {}
    return kept.get("at", {}) if kept.get("day") == day.isoformat() else {}


@router.get("/today/modules")
async def today_modules(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    _, tz_offset = await today_user_tz(tg_id)
    now = care_day.local_now(tz_offset)
    day = care_day.care_date(now)               # before the night ends this is yesterday, its evening open
    modules = []
    for code, module in MODULES.items():
        try:
            piece = await asyncio.to_thread(module["gateway"]().today, user_id, day)
        except Exception as e:  # noqa: BLE001 — a broken module never breaks the day
            logger.warning("today of %s failed: %s", code, type(e).__name__)
            piece = {"available": False, "generated_at": None, "url": None, "items": []}
        if piece["items"] or not piece["available"]:
            modules.append({"module": code, "title": module["title"], "link_title": module["link_title"],
                            "moves": _moves(tg_id, code, day), **piece})
    return {"day": day.isoformat(), "part": care_day.part_of(now.hour), "modules": modules}


@router.get("/week/modules")
async def week_modules(start: Optional[date] = Query(None), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """The items of the seven days of `/api/week`. Before the night ends the evening of yesterday comes first: it is still open."""
    user_id = (await get_user_id(tg_id)) or ""
    today, tz_offset = await today_user_tz(tg_id)
    day = care_day.care_date(care_day.local_now(tz_offset))
    first = max(today, start or today)
    out: Dict[str, Any] = {"day": day.isoformat(), "start": first.isoformat(), "modules": []}
    if first > today + timedelta(days=_AHEAD):
        return out
    since = day if first == today else first
    for code, module in MODULES.items():
        try:
            piece = await asyncio.to_thread(module["gateway"]().plan, user_id, since, _WEEK + (first - since).days)
        except Exception as e:  # noqa: BLE001 — a broken module never breaks the week
            logger.warning("week of %s failed: %s", code, type(e).__name__)
            continue
        if piece["days"]:
            out["modules"].append({"module": code, "title": module["title"], "link_title": module["link_title"],
                                   "moves": _moves(tg_id, code, day), **piece})
    return out


class MoveBody(BaseModel):
    card: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    time: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")      # None: back to its usual hour
    day: date


@router.post("/today/modules/{module}/move")
async def today_module_move(module: str, body: MoveBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Where a card stands today. The module hears nothing: the routine and every other day stay as they are."""
    if module not in MODULES:
        raise HTTPException(status_code=404, detail="no such module")
    _, tz_offset = await today_user_tz(tg_id)
    day = care_day.care_date(care_day.local_now(tz_offset))
    if body.day != day:
        raise HTTPException(status_code=409, detail={"code": "day_over", "message": "Этот день уже кончился, время не поменялось"})
    at = {**_moves(tg_id, module, day), body.card: body.time}
    at = {card: time for card, time in at.items() if time}
    pending_kv.save(tg_id, f"module_moves:{module}", {"day": day.isoformat(), "at": at})
    return {"ok": True, "moves": at}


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
