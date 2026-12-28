"""What the cat app asks of Nexus under its own token (ADR-0080, `miniapp/backend/cat_deeds_auth.py`): its reminders,
PUT / DELETE /api/module/v1/cat-reminders/{key}, and the owner's time zone, GET /api/module/v1/cat-owner.

The key is the cat app's; the same request again changes nothing. 503 means «not written, send it again».
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, model_validator

from core import cat_reminders
from core.location import get_user_tz
from core.user_manager import get_user_id
from miniapp.backend.cat_deeds_auth import cat_deeds_gate

router = APIRouter()
Key = Path(..., pattern=r"^[A-Za-z0-9:_-]{1,64}$")


class ReminderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["visit", "course"]
    cat_id: int = Field(..., ge=1, le=2**62)
    title: str = Field(..., min_length=1, max_length=200)
    on: Optional[date] = None
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    note: str = Field("", max_length=500)

    @model_validator(mode="after")
    def _dates(self) -> "ReminderIn":
        if not self.title.strip():
            raise ValueError("empty title")
        if self.kind == "visit" and (self.on is None or self.starts_on or self.ends_on):
            raise ValueError("a visit has `on` only")
        if self.kind == "course" and (self.starts_on is None or self.on):
            raise ValueError("a course has `starts_on` and maybe `ends_on`")
        if self.ends_on and self.starts_on and self.ends_on < self.starts_on:
            raise ValueError("ends before it starts")
        return self


async def _owner(owner_tg: int) -> str:
    user_id = (await get_user_id(owner_tg)) or ""
    if not user_id:
        raise HTTPException(status_code=404, detail="not found")
    return user_id


def _ports() -> None:
    from miniapp.backend.routes.writes import _register_deed_ports
    _register_deed_ports()


@router.get("/module/v1/cat-owner")
async def cat_owner(owner_tg: int = Depends(cat_deeds_gate)) -> Dict[str, Any]:
    """Where her day begins and ends: the cat app counts «today» of weights and courses by it. No city, no name."""
    return {"tz_offset": await get_user_tz(owner_tg)}


@router.put("/module/v1/cat-reminders/{key}")
async def put_reminder(body: ReminderIn, key: str = Key, owner_tg: int = Depends(cat_deeds_gate)) -> Dict[str, Any]:
    user_id = await _owner(owner_tg)
    _ports()
    reminder = cat_reminders.Reminder(**{**body.model_dump(), "title": body.title.strip()})
    try:
        task_id = await cat_reminders.put(owner_tg, user_id, key, reminder)
    except cat_reminders.Unavailable:
        raise HTTPException(status_code=503, detail="not written")
    return {"ok": True, "task_id": task_id}


@router.delete("/module/v1/cat-reminders/{key}")
async def delete_reminder(key: str = Key, done: bool = False, owner_tg: int = Depends(cat_deeds_gate)) -> Dict[str, Any]:
    user_id = await _owner(owner_tg)
    _ports()
    try:
        await cat_reminders.drop(user_id, key, done=done)
    except cat_reminders.Unavailable:
        raise HTTPException(status_code=503, detail="not written")
    return {"ok": True}
