"""Notifications of the browser on the owner's computer (ADR-0082): subscribing, and the answers of the service worker.

The worker (`miniapp/frontend/public/sw.js`) signs in with the same cookie as the page. A press goes through
`core/follow_up.press`, as a press under the Telegram message does."""
from __future__ import annotations

import logging
from typing import Any, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core import desk_push, follow_up
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.push")
router = APIRouter(prefix="/push")


class Keys(BaseModel):
    p256dh: str = Field(min_length=80, max_length=100, pattern=r"^[A-Za-z0-9_-]+=*$")
    auth: str = Field(min_length=20, max_length=30, pattern=r"^[A-Za-z0-9_-]+=*$")


class Browser(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys


class Address(BaseModel):
    endpoint: str = Field(max_length=1000)


class Mark(BaseModel):
    id: int = Field(gt=0, lt=10**18)
    card: str = Field(pattern=r"^[0-9a-f]{12}$")


class Press(BaseModel):
    id: int = Field(gt=0, lt=10**18)
    act: Literal["done", "hour"]


def _flow():
    """The reminders of Nexus: the bot runs in this same process."""
    from nexus.handlers.tasks import _flow as flow
    return flow


async def _user(tg_id: int = Depends(current_user_id)) -> tuple:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return tg_id, user_id


async def _own(task_id: int, user_id: str) -> None:
    task = await _flow().adapter.get(str(task_id))
    if task is None or task.user_id != user_id:
        raise HTTPException(status_code=404, detail="not found")


@router.get("/key")
async def key(who: tuple = Depends(_user)) -> Dict[str, Any]:
    return {"key": desk_push.public_key()}


@router.post("/subscribe")
async def subscribe(body: Browser, who: tuple = Depends(_user)) -> Dict[str, Any]:
    if not desk_push.allowed(body.endpoint):
        raise HTTPException(status_code=422, detail="unknown push service")
    desk_push.add(who[1], body.endpoint, body.keys.p256dh, body.keys.auth)
    return {"ok": True}


@router.post("/unsubscribe")
async def unsubscribe(body: Address, who: tuple = Depends(_user)) -> Dict[str, Any]:
    desk_push.remove(who[1], body.endpoint)
    return {"ok": True}


async def _mark(body: Mark, what: str, user_id: str) -> Dict[str, Any]:
    await _own(body.id, user_id)
    card = follow_up.get_card(body.card)
    if not card or str(body.id) not in {e["id"] for e in card["entries"]}:
        return {"ok": False}
    return {"ok": follow_up.desk_mark(_flow().adapter.name, body.card, what)}


@router.post("/shown")
async def shown(body: Mark, who: tuple = Depends(_user)) -> Dict[str, Any]:
    """The notification is on the screen: Telegram waits a little longer."""
    return await _mark(body, "shown", who[1])


@router.post("/seen")
async def seen(body: Mark, who: tuple = Depends(_user)) -> Dict[str, Any]:
    """She opened the card or closed the notification: Telegram does not repeat it, the next ring comes by the rules."""
    return await _mark(body, "seen", who[1])


@router.post("/act")
async def act(body: Press, who: tuple = Depends(_user)) -> Dict[str, Any]:
    from core.location import get_user_tz
    from core.owner_chat import owner_chat
    tg_id, user_id = who
    await _own(body.id, user_id)
    flow = _flow()
    if not flow.ready:
        raise HTTPException(status_code=503, detail="the bot is not running")
    if body.act == "hour" and not follow_up.get_thread(flow.adapter.name, str(body.id)):
        raise HTTPException(status_code=409, detail="already answered")
    try:
        said = await follow_up.press(flow, act="done" if body.act == "done" else "at_hour", item_id=str(body.id), tg_id=tg_id,
                                     chat_id=await owner_chat(tg_id), tz_offset=int(await get_user_tz(tg_id)))
    except Exception as e:
        logger.error("push act %s: %s", body.act, type(e).__name__, exc_info=True)
        raise HTTPException(status_code=500, detail="not saved") from None
    return {"ok": True, "said": said}
