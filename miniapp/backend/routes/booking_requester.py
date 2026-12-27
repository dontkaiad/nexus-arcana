"""What the one who booked does with their booking (#578): move it, change what it is for, take it to a calendar.

Who may: `booking.is_requester` — the signed-in account that booked, or, for a booking made without signing in,
whoever holds its token.
"""
from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from core.booking import repo as bkrepo
from core.booking.ics import IcsEvent, build_ics
from core.booking.slots import covers, free_slots
from core.config import config
from core.owner_chat import owner_chats
from miniapp.backend.routes import booking as bk

logger = logging.getLogger("miniapp.booking")
router = APIRouter()
_MSK = timezone(timedelta(hours=3))


async def _mine(token: str, p: bk.Principal):
    b = await bkrepo.get_booking(token=token)
    if not b or b.status not in ("pending", "confirmed") or b.end_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=404, detail="not found")
    if not bk.is_requester(b, p):
        raise HTTPException(status_code=403 if p.tg_id else 401, detail="not your booking")
    return b


async def _tell_owner(text: str) -> None:
    try:
        from core.bot_notify import notify_booking_log_background, notify_user
        notify_booking_log_background(text)
        for owner in await owner_chats(config.allowed_ids):
            await notify_user(owner, text, bot="zarya")
    except Exception as e:  # noqa: BLE001
        logger.warning("booking notify failed: %s", type(e).__name__)


class MoveBody(BaseModel):
    start: str


@router.post("/booking/request/{token}/move")
async def booking_move(token: str, body: MoveBody, request: Request,
                       p: bk.Principal = Depends(bk.booking_principal)) -> dict:
    """To a free slot of the same context, the length kept. A practice waits for the owner's yes again."""
    b = await _mine(token, p)
    if b.context == "friends" and p.role not in ("admin", "friend"):
        raise HTTPException(status_code=403, detail="friends only")
    try:
        start = bk._parse_dt(body.start)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad start datetime")
    end = start + (b.end_at - b.start_at)
    uid = await bk._owner_user_id()
    if not uid:
        raise HTTPException(status_code=503, detail="owner not resolved")
    own = (("booking", str(b.id)),) + ((("work", str(b.arcana_work_id)),) if b.arcana_work_id else ())
    day = start.astimezone(_MSK).date()
    slots = await free_slots(uid, b.context, day_from=day - timedelta(days=1), day_to=day + timedelta(days=1), ignore=own)
    if not covers(slots, start, end):
        raise HTTPException(status_code=409, detail="slot taken")

    limiter = None if p.tg_id else bk.reserve_anon(request)
    moved = await bkrepo.reschedule_booking(b.id, start, end, user_id=b.user_id)
    if not moved:
        if limiter:
            limiter.release()
        raise HTTPException(status_code=404, detail="not found")
    try:
        if moved.context == "arcana":
            from core.booking.linkage import unlink_booking
            await unlink_booking(moved)
            await bkrepo.clear_booking_work(moved.id, user_id=moved.user_id)
            moved = await bkrepo.set_booking_status(moved.id, "pending", user_id=moved.user_id)
        else:
            from core.booking.linkage import update_linked_time
            await update_linked_time(moved)
    except Exception as e:  # noqa: BLE001
        logger.warning("move relink failed: %s", type(e).__name__)
    when = start.astimezone(_MSK).strftime("%d.%m %H:%M")
    what = "Заявка перенесена и снова ждёт ответа" if moved.context == "arcana" else "Встреча перенесена"
    await _tell_owner(f"🔄 {what} · {html.escape(moved.requester_name)} · {when} (МСК)")
    return await bk.requester_view(moved)


class NoteBody(BaseModel):
    note: str = Field(max_length=500)


@router.post("/booking/request/{token}/note")
async def booking_note(token: str, body: NoteBody, p: bk.Principal = Depends(bk.booking_principal)) -> dict:
    b = await _mine(token, p)
    note = body.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="what the meeting is for is required")
    updated = await bkrepo.set_booking_note(b.id, note, user_id=b.user_id)
    if not updated:
        raise HTTPException(status_code=404, detail="not found")
    from core.booking.linkage import update_linked_title
    await update_linked_title(updated)
    return await bk.requester_view(updated)


@router.get("/booking/request/{token}/event.ics")
async def booking_event(token: str, p: bk.Principal = Depends(bk.booking_principal)) -> Response:
    """One confirmed booking as a calendar file."""
    b = await _mine(token, p)
    if b.status != "confirmed":
        raise HTTPException(status_code=404, detail="not found")
    summary = "Встреча с Кай" if b.context == "friends" else "Практика у Кай"
    ics = build_ics([IcsEvent(uid=f"booking-{b.id}@heylark", start=b.start_at, end=b.end_at, summary=summary,
                              description=b.note)], cal_name="Заря")
    return Response(content=ics, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="zarya.ics"', "Cache-Control": "no-store"})
