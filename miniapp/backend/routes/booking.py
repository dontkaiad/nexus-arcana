"""miniapp/backend/routes/booking.py — heylark Booking API (#23 / ADR-0026).

- `feed_router` (no /api prefix): `GET /feed/<token>.ics` — the outbound
  subscription feed for Apple Calendar. Token is an HMAC of the owner's
  user_id under SESSION_SECRET; no login needed (Apple can't send cookies).
- `feed_router`: `GET /feed/nexus/<token>.ics` — a SECOND, separate feed with Nexus tasks only (ADR-0047):
  its own token (another HMAC label, so the booking token opens nothing here and vice versa), no Arcana, no bookings.
- `router` (/api prefix): `GET /api/booking/feed-url` (owner) hands Kai her
  feed URL; `GET /api/booking/nexus-feed-url` her tasks-feed `webcal://` link.
  Slots / public / booking endpoints land in later phases (B5).
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator

from core.auth_grants import booking_role
from core.booking.busy import BusyInterval, busy_intervals, merge_intervals
from core.booking.ics import IcsEvent, build_ics
from core.booking import repo as bkrepo
from core.booking.repo import (
    Booking, create_booking, get_booking, list_bookings, list_bookings_all_owners, reschedule_booking,
    set_booking_status,
)
from core.booking.slots import covers, free_slots
from core.config import config
from core.mcp_tasks import DailyLimiter
from core.owner_chat import owner_chats
from miniapp.backend import tg_auth
from miniapp.backend.auth import current_user_id, verify_init_data
from miniapp.backend.cats_read_auth import client_ip

logger = logging.getLogger("miniapp.booking")

router = APIRouter()
feed_router = APIRouter(include_in_schema=False)

_FEED_WINDOW_BACK = timedelta(days=7)
_FEED_WINDOW_FWD = timedelta(days=120)
_CONTEXTS = ("friends", "arcana")
_UTC = timezone.utc

_owner_uid_cache: Optional[str] = None

ANON_PER_DAY = 5                            # requests and moves without signing in, per address
_anon: dict = {}


def reserve_anon(request: Request) -> DailyLimiter:
    """A place in the day's limit of this address, or 429. `release()` gives it back if nothing was written."""
    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    if len(_anon) > 1000:
        for key in [k for k, v in _anon.items() if not v.used()]:
            del _anon[key]
    limiter = _anon.setdefault(ip, DailyLimiter(ANON_PER_DAY))
    wait = limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="too many requests today", headers={"Retry-After": str(wait)})
    return limiter


async def meeting_kind(meeting_type_id: Optional[int]) -> str:
    """The title of the chosen meeting type, "" if there is none."""
    if not meeting_type_id:
        return ""
    uid = await _owner_user_id()
    rows = await bkrepo.list_meeting_types(uid) if uid else []
    return next((m.get("title") or "" for m in rows if m.get("id") == meeting_type_id), "")


async def requester_view(b: Booking) -> dict:
    return {**_booking_view(b), "kind": await meeting_kind(b.meeting_type_id)}


async def _owner_user_id() -> Optional[str]:
    """The single owner's user_id (booking data is owner-scoped)."""
    global _owner_uid_cache
    if _owner_uid_cache:
        return _owner_uid_cache
    from core.user_manager import get_user_id
    for tg_id in config.allowed_ids:
        try:
            uid = await get_user_id(tg_id)
        except Exception:
            uid = None
        if uid:
            _owner_uid_cache = uid
            return uid
    return None


@dataclass
class Principal:
    role: str  # 'admin' | 'friend' | 'guest'
    tg_id: Optional[int] = None


async def _known(who: Principal) -> Principal:
    """The owner's side of the calendar needs a user record, as every route of the app does (auth.current_user_id)."""
    from miniapp.backend import auth
    if who.role == "admin" and not await auth.has_account(who.tg_id):
        raise HTTPException(status_code=403, detail="forbidden")
    return who


async def booking_principal(
    request: Request,
    x_telegram_init_data: Optional[str] = Header(None, alias="X-Telegram-Init-Data"),
    hl_session: Optional[str] = Cookie(None),
    x_booking_service_token: Optional[str] = Header(None, alias="X-Booking-Service-Token"),
    x_booking_as_tg: Optional[int] = Header(None, alias="X-Booking-As-Tg"),
) -> Principal:
    """Resolve the caller's booking role. A missing/invalid session is a
    valid `guest`, never a 401 — the public view needs no auth.

    Service path: the Zarya bot sends `X-Booking-Service-Token` (matches
    `BOOKING_SERVICE_TOKEN`) plus `X-Booking-As-Tg` — it has already checked
    `grants` itself; the API re-resolves the role and trusts it.
    """
    svc = config.booking_service_token
    if x_booking_service_token and svc and hmac.compare_digest(x_booking_service_token, svc):
        tg = x_booking_as_tg or 0
        role = await booking_role(tg) if tg else "guest"
        return await _known(Principal(role=role, tg_id=(tg or None)))

    tg_id: Optional[int] = None
    if x_telegram_init_data:
        try:
            tg_id = verify_init_data(x_telegram_init_data)
        except ValueError:
            tg_id = None
    if tg_id is None and hl_session and config.session_secret:
        tg_id = tg_auth.read_session(hl_session, secret=config.session_secret)
    if tg_id is None:
        return Principal(role="guest")
    return await _known(Principal(role=await booking_role(tg_id), tg_id=tg_id))


def feed_token(user_id: str) -> str:
    secret = (config.session_secret or "dev-only-secret").encode("utf-8")
    return hmac.new(secret, f"booking-feed:{user_id}".encode("utf-8"),
                    hashlib.sha256).hexdigest()[:40]


async def _owner_for_token(token: str) -> Optional[str]:
    from core.user_manager import get_user_id
    for tg_id in config.allowed_ids:
        try:
            uid = await get_user_id(tg_id)
        except Exception:
            uid = None
        if uid and hmac.compare_digest(feed_token(uid), token):
            return uid
    return None


def tasks_feed_token(user_id: str) -> str:
    """Token of the Nexus tasks feed (ADR-0047). A different HMAC label from `feed_token`, so the two feeds never open
    each other. No SESSION_SECRET → no token at all (the booking feed's dev fallback is NOT inherited): '' = off."""
    if not config.session_secret:
        return ""
    return hmac.new(config.session_secret.encode("utf-8"), f"nexus-tasks-feed:{user_id}".encode("utf-8"),
                    hashlib.sha256).hexdigest()[:40]


async def _tasks_feed_owner(token: str) -> Optional[tuple]:
    """(user_id, tg_id) whose tasks-feed token this is; None if nobody's. tg_id is only for the time zone."""
    from core.user_manager import get_user_id
    if not token:
        return None
    for tg_id in config.allowed_ids:
        try:
            uid = await get_user_id(tg_id)
        except Exception:
            uid = None
        expected = tasks_feed_token(uid) if uid else ""
        if expected and hmac.compare_digest(expected, token):
            return uid, tg_id
    return None


def _summary(iv: BusyInterval) -> str:
    if iv.source == "work":
        return f"🔮 {iv.label}" if iv.label else "🔮 Работа"
    if iv.source == "booking":
        return f"🗓 {iv.label}" if iv.label else "🗓 Бронь"
    if iv.source == "block":
        return iv.label or "Занято"
    return iv.label or "Задача"


@feed_router.get("/feed/{token}.ics")
async def booking_feed(token: str) -> Response:
    uid = await _owner_for_token(token)
    if not uid:
        raise HTTPException(status_code=404, detail="not found")
    now = datetime.now(timezone.utc)
    ivs = await busy_intervals(uid, now - _FEED_WINDOW_BACK, now + _FEED_WINDOW_FWD, include_all_day=True)
    events = [
        IcsEvent(
            uid=f"booking-{iv.source}-{iv.ref_id or id(iv)}@heylark",
            start=iv.start,
            end=iv.end,
            summary=_summary(iv),
            all_day=iv.all_day,
        )
        for iv in ivs
    ]
    body = build_ics(events, cal_name="heylark Booking — Заря")
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="booking.ics"',
            "Cache-Control": "no-cache",
        },
    )


@feed_router.get("/feed/nexus/{token}.ics")
async def nexus_tasks_feed(token: str) -> Response:
    """Tasks-only feed for Apple Calendar notifications. The URL is a secret: nothing here logs it, and the
    access-log filter in `miniapp/backend/server.py` blanks it in uvicorn's line."""
    from core import desk_push
    from core.booking.tasks_feed import tasks_feed_events
    from core.location import get_user_tz
    from miniapp.backend.routes.tasks import hidden_from_mcp
    owner = await _tasks_feed_owner(token)
    if not owner:
        raise HTTPException(status_code=404, detail="not found")
    uid, tg_id = owner
    events = await tasks_feed_events(uid, await get_user_tz(tg_id), hide_category=hidden_from_mcp,
                                     alarms=not desk_push.is_on(uid))
    return Response(
        content=build_ics(events, cal_name="Nexus — задачи"),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="nexus-tasks.ics"', "Cache-Control": "no-store"},
    )


_KIND = {"task": "nexus", "work": "arcana", "booking": "booking", "block": "block"}


@router.get("/booking/me")
async def booking_me(p: Principal = Depends(booking_principal)) -> dict:
    return {"role": p.role, "tg_id": p.tg_id, "name": await _name_for(p)}


_tg_names: dict = {}                        # tg_id → first name in Telegram, asked once while the process lives


async def _name_for(p: Principal) -> str:
    """How Zarya calls the visitor: the name the owner wrote; for a friend without one, the name in Telegram. The page
    asks who it is every few seconds, so Telegram is asked once."""
    from core.auth_grants import call_name, get_display_name
    if not p.tg_id or p.role == "admin":
        return ""
    name = call_name(await get_display_name(p.tg_id))
    if name or p.role != "friend":
        return name
    if p.tg_id not in _tg_names:
        from core.bot_notify import telegram_person
        _tg_names[p.tg_id] = call_name((await telegram_person(p.tg_id))[0])
    return _tg_names[p.tg_id]


@router.get("/booking/calendar")
async def booking_calendar(
    days: int = Query(45, ge=7, le=120),
    back: int = Query(7, ge=0, le=31),
    p: Principal = Depends(booking_principal),
) -> dict:
    """Role-aware events for the month grid.
    guest → {start,end} only · friend → +kind (nexus/arcana/…) · admin → +title."""
    # the site shows its owner's busy time to everyone; an admin sees their own calendar, with the titles
    uid = await _caller_uid(p.tg_id) if p.role == "admin" else await _owner_user_id()
    if not uid:
        return {"role": p.role, "events": []}
    now = datetime.now(_UTC)
    start = now - timedelta(days=back)
    ivs = await busy_intervals(uid, start, now + timedelta(days=days), include_all_day=True)
    out = []
    for iv in ivs:
        if iv.light and p.role != "admin":      # a chore of hers holds no slot: others would see a busy hour that is free
            continue
        e = {"start": iv.start.isoformat(), "end": iv.end.isoformat()}
        if iv.all_day:
            e["allDay"] = True
        if p.role in ("friend", "admin"):
            e["kind"] = _KIND.get(iv.source, "busy")
        if p.role == "admin":
            e["title"] = iv.label
            # which side of her life it is: the other side's screen shows it as «занято», without a name
            e["side"] = iv.context or {"work": "arcana", "task": "friends"}.get(iv.source, "")
        out.append(e)
    return {"role": p.role, "events": out}


@router.get("/booking/tip")
async def booking_tip(context: str = Query("friends")) -> dict:
    from core.booking.tips import compute_tip
    uid = await _owner_user_id()
    windows = await bkrepo.list_availability(uid or "") if uid else []
    return {"tip": compute_tip(windows, context=context if context in _CONTEXTS else "friends")}


@router.get("/booking/public")
async def booking_public(
    context: str = Query("friends"),
    days: int = Query(21, ge=1, le=90),
    p: Principal = Depends(booking_principal),
) -> dict:
    """Merged busy blocks (opaque — start/end only), for anyone."""
    if context not in _CONTEXTS:
        raise HTTPException(status_code=400, detail="bad context")
    uid = await _owner_user_id()
    if not uid:
        return {"busy": [], "role": p.role}
    now = datetime.now(_UTC)
    ivs = await busy_intervals(uid, now, now + timedelta(days=days))
    merged = merge_intervals(ivs)
    return {
        "busy": [{"start": s.isoformat(), "end": e.isoformat()} for s, e in merged],
        "role": p.role,
    }


@router.get("/booking/slots")
async def booking_slots(
    context: str = Query("friends"),
    days: int = Query(21, ge=1, le=90),
    p: Principal = Depends(booking_principal),
) -> dict:
    """Bookable slots. `friends` context needs a friend/admin role; `arcana`
    is public (esoteric clients aren't in `grants`)."""
    if context not in _CONTEXTS:
        raise HTTPException(status_code=400, detail="bad context")
    if context == "friends" and p.role not in ("friend", "admin"):
        raise HTTPException(status_code=403, detail="need a booking grant")
    uid = await _owner_user_id()
    if not uid:
        return {"slots": [], "role": p.role, "context": context}
    from datetime import date as _date
    today = _date.today()
    slots = await free_slots(uid, context, day_from=today, day_to=today + timedelta(days=days))
    return {
        "slots": [s.as_dict() for s in slots],
        "role": p.role,
        "context": context,
    }


class BookBody(BaseModel):
    context: str = "friends"
    start: str  # ISO datetime (a slot start)
    hours: float = Field(1.0, gt=0, le=12)
    meeting_type_id: Optional[int] = None
    requester_name: str = Field("", max_length=80)
    requester_contact: str = Field("", max_length=120)
    note: str = Field("", max_length=500)

    @model_validator(mode="after")
    def _a_purpose_is_required(self) -> "BookBody":
        # #239: "не просто встреча с тем-то, а НА ЧТО" — и для друзей, и для
        # записи к практике: тип сеанса не говорит, с чем человек идёт.
        if not self.note.strip():
            raise ValueError("на что бронируешь? опиши коротко (note)")
        return self


def _parse_dt(s: str) -> datetime:
    v = (s or "").strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def _booking_view(b: Booking, *, zarya_dm_sent: Optional[bool] = None) -> dict:
    v = {
        "id": b.id, "token": b.token, "status": b.status, "context": b.context,
        "start": b.start_at.isoformat(), "end": b.end_at.isoformat(),
        "requester_name": b.requester_name, "note": b.note,
        "hours": b.hours,
    }
    if zarya_dm_sent is not None:
        # False → the web should nudge: «открой @heylark_booking_bot и /start» —
        # Telegram bots can't message a user who never started them.
        v["zarya_dm_sent"] = zarya_dm_sent
    return v


def _owner_view(b: Booking) -> dict:
    """The owner's lists also say how to answer and which meeting type was chosen; a guest's answers do not."""
    return {**_booking_view(b), "contact": b.requester_contact, "meeting_type_id": b.meeting_type_id}


async def _zarya_dm(tg_id: Optional[int], text: str) -> Optional[bool]:
    if not tg_id:
        return None
    try:
        from core.bot_notify import notify_user
        return await notify_user(tg_id, text, bot="zarya")
    except Exception as e:  # noqa: BLE001
        logger.warning("zarya dm failed: %s", e)
        return False


@router.post("/booking/book")
async def booking_book(body: BookBody, request: Request, p: Principal = Depends(booking_principal)) -> dict:
    if body.context not in _CONTEXTS:
        raise HTTPException(status_code=400, detail="bad context")
    if body.context == "friends" and p.role not in ("friend", "admin"):
        raise HTTPException(status_code=403, detail="need a booking grant")

    try:
        start = _parse_dt(body.start)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad start datetime")
    now = datetime.now(_UTC)
    if start <= now:
        raise HTTPException(status_code=400, detail="start is in the past")
    end = start + timedelta(hours=body.hours)

    uid = await _owner_user_id()
    if not uid:
        raise HTTPException(status_code=503, detail="owner not resolved")

    if body.meeting_type_id is not None:
        types = await bkrepo.list_meeting_types(uid)
        if not any(m["id"] == body.meeting_type_id and m["context"] == body.context and m.get("active") for m in types):
            raise HTTPException(status_code=400, detail="bad meeting type")
    # without signing in there is no chat to answer in: a name and where to answer are asked
    if not p.tg_id and not (body.requester_name.strip() and body.requester_contact.strip()):
        raise HTTPException(status_code=422, detail="name and contact are required")

    # conflict check — a holding booking is itself counted, so a repeat POST
    # for the same slot will 409 on the second call.
    ivs = await busy_intervals(uid, start, end)
    if any(iv.overlaps(start, end) for iv in ivs):
        raise HTTPException(status_code=409, detail="slot taken")
    # only inside an open window, the whole length of it; the owner books any time
    if p.role != "admin":
        day = start.astimezone(timezone(timedelta(hours=3))).date()
        slots = await free_slots(uid, body.context, day_from=day - timedelta(days=1), day_to=day + timedelta(days=1))
        if not covers(slots, start, end):
            raise HTTPException(status_code=409, detail="outside the open hours")

    status = "confirmed" if body.context == "friends" else "pending"
    # #238: имя, вписанное Кай в people (тот же грант, что даёт доступ) —
    # приоритет над формой/тегом, иначе видно только "tg:<id>".
    override_name = None
    if p.tg_id:
        try:
            from core.auth_grants import get_display_name
            override_name = await get_display_name(p.tg_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("display name lookup failed: %s", e)
    # one who has signed in did it through Zarya: she has a chat with them and asks Telegram, not the guest
    contact = body.requester_contact.strip()
    name = override_name or ""
    if p.tg_id and p.role != "admin":
        from core.bot_notify import telegram_person
        tg_name, nick = await telegram_person(p.tg_id)
        name, contact = name or tg_name, contact or nick
    name = name or (body.requester_name or "").strip()
    if not name and p.tg_id:
        name = f"tg:{p.tg_id}"
    limiter = None if p.tg_id else reserve_anon(request)
    try:
        b = await create_booking(
            user_id=uid, context=body.context, start_at=start, end_at=end,
            status=status, hours=body.hours, meeting_type_id=body.meeting_type_id,
            requester_tg_id=p.tg_id, requester_name=name or "гость",
            requester_contact=contact, note=body.note.strip(),
            source="web",
        )
    except Exception:
        if limiter:
            limiter.release()
        raise

    zarya_dm_sent = None
    if status == "confirmed":
        # B6: link to a Nexus task / 🔮 Work. Zarya's reminder sweep picks the
        # new confirmed row up within ~5 min and arms the T-24h / T-2h pings.
        try:
            from core.booking.linkage import link_booking
            b = await link_booking(b)
        except Exception as e:  # noqa: BLE001
            logger.warning("booking link failed: %s", e)
        when_msk = start.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
        zarya_dm_sent = await _zarya_dm(
            p.tg_id,
            f"✅ Заря подтверждает: встреча {when_msk} (МСК).\n"
            f"Напомню за сутки и за 2 часа 💫",
        )

    try:
        from core.bot_notify import notify_booking_log_background, notify_user
        from core.config import config
        when = start.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
        note = f"\n💬 {html.escape(body.note)}" if body.note else ""
        if status == "confirmed":
            owner_text = f"⭐ <b>{html.escape(name)}</b> записался · {when} ({body.hours:g}ч)" + note
        else:
            owner_text = f"🃏 <b>Заявка</b> на консультацию · {html.escape(name or 'гость')} · {when}" + note
        notify_booking_log_background(owner_text)
        # #238: раньше веб-бронь шла ТОЛЬКО в лог-топик — Кай видела запись
        # только в логах, ни разу лично. Теперь дублируем личкой каждому
        # owner tg_id, как это уже делает бот-флоу Зари (_notify_owner).
        dm = owner_text + (f"\n✉️ {html.escape(contact)}" if contact else "")   # the log topic gets no contact
        for owner in await owner_chats(config.allowed_ids):
            await notify_user(owner, dm, bot="zarya")
    except Exception as e:
        logger.warning("booking notify failed: %s", e)

    return _booking_view(b, zarya_dm_sent=zarya_dm_sent)


@router.get("/booking/request/{token}")
async def booking_request_status(token: str, p: Principal = Depends(booking_principal)) -> dict:
    b = await get_booking(token=token)
    if not b:
        raise HTTPException(status_code=404, detail="not found")
    return {**await requester_view(b), "can_change": is_requester(b, p)}


@router.get("/booking/history")
async def booking_history(tg_id: int = Depends(current_user_id)) -> dict:
    """#220 (B7): admin — история броней, любой статус, прошлые и будущие."""
    items = await list_bookings(await _caller_uid(tg_id), statuses=None, upcoming_only=False)
    items.sort(key=lambda b: b.start_at, reverse=True)
    return {"bookings": [_owner_view(b) for b in items[:50]]}


class RescheduleBody(BaseModel):
    start: str
    hours: Optional[float] = Field(None, gt=0, le=72)      # the owner's: a meeting of hers may take days


@router.post("/booking/{booking_id}/reschedule")
async def booking_reschedule(
    booking_id: int, body: RescheduleBody, tg_id: int = Depends(current_user_id),
) -> dict:
    """#220 (B7): admin переносит бронь на другое время — обновляет саму бронь
    и (если уже связана) дедлайн Nexus-задачи / scheduled_at 🔮 Работы."""
    b = await get_booking(booking_id=booking_id, user_id=await _caller_uid(tg_id))
    if not b:
        raise HTTPException(status_code=404, detail="not found")
    try:
        start = _parse_dt(body.start)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad start datetime")
    hours = body.hours or b.hours or 1.0
    end = start + timedelta(hours=hours)

    uid = await _owner_user_id()
    ivs = await busy_intervals(uid, start, end)
    if any(iv.overlaps(start, end) for iv in ivs if not (iv.source == "booking" and iv.ref_id == str(booking_id))):
        raise HTTPException(status_code=409, detail="slot taken")

    updated = await reschedule_booking(booking_id, start, end, user_id=b.user_id)
    if not updated:
        raise HTTPException(status_code=404, detail="not found")

    try:
        from core.booking.linkage import update_linked_time
        await update_linked_time(updated)
    except Exception as e:  # noqa: BLE001
        logger.warning("reschedule relink failed: %s", e)

    when_msk = start.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
    await _zarya_dm(
        updated.requester_tg_id,
        f"🔄 Кай перенесла встречу на {when_msk} (МСК). Если не подходит — напиши ей.",
    )
    return _booking_view(updated)


@router.get("/booking/requests")
async def booking_requests(
    status: str = Query("open"),
    tg_id: int = Depends(current_user_id),
) -> dict:
    uid = await _caller_uid(tg_id)
    statuses = {"open": ("pending", "confirmed"), "pending": ("pending",),
               "all": None}.get(status, ("pending", "confirmed"))
    items = await list_bookings(uid, statuses=statuses, upcoming_only=True)
    return {"requests": [_owner_view(b) for b in items]}


async def _caller_uid(tg_id: int) -> str:
    """The calendar of the signed-in account, never «whichever owner comes first»."""
    from core.user_manager import get_user_id
    uid = await get_user_id(tg_id)
    if not uid:
        raise HTTPException(status_code=404, detail="not found")
    return uid


async def _require_my_booking(booking_id: int, tg_id: int) -> str:
    """The caller's user_id when the booking is theirs, else 404."""
    uid = await _caller_uid(tg_id)
    if not await get_booking(booking_id=booking_id, user_id=uid):
        raise HTTPException(status_code=404, detail="not found")
    return uid


async def _decide(booking_id: int, new_status: str, user_id: str) -> dict:
    b = await set_booking_status(booking_id, new_status, user_id=user_id)
    if not b:
        raise HTTPException(status_code=404, detail="not found")
    zarya_dm_sent = None
    try:
        if new_status == "confirmed":
            from core.booking.linkage import link_booking
            b = await link_booking(b)
            when_msk = b.start_at.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
            zarya_dm_sent = await _zarya_dm(
                b.requester_tg_id,
                f"✅ Кай подтвердила: {when_msk} (МСК).\nНапомню за сутки и за 2 часа 💫",
            )
        elif new_status in ("declined", "cancelled_by_owner", "cancelled_by_requester"):
            from core.booking.linkage import unlink_booking
            await unlink_booking(b)
            if new_status == "declined":
                when_msk = b.start_at.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
                await _zarya_dm(b.requester_tg_id, f"К сожалению, {when_msk} не выйдет 🙏 /slots за другим временем")
            elif new_status == "cancelled_by_owner":
                when_msk = b.start_at.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
                await _zarya_dm(b.requester_tg_id, f"❌ Кай отменила встречу {when_msk} (МСК). Извини!")
            elif new_status == "cancelled_by_requester":
                when_msk = b.start_at.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")
                for owner in await owner_chats(config.allowed_ids):
                    await _zarya_dm(owner, f"❌ <b>{html.escape(b.requester_name)}</b> отменил(а) бронь · {when_msk} (МСК)")
    except Exception as e:  # noqa: BLE001
        logger.warning("decide link/unlink failed: %s", e)
    try:
        from core.bot_notify import notify_booking_log_background
        verb = {"confirmed": "подтверждена", "declined": "отклонена"}.get(new_status, "отменена")
        notify_booking_log_background(f"🃏 Заявка #{b.id} ({b.requester_name}) — {verb}")
    except Exception as e:
        logger.warning("decide notify failed: %s", e)
    return _booking_view(b, zarya_dm_sent=zarya_dm_sent)


@router.post("/booking/requests/{booking_id}/confirm")
async def booking_confirm(booking_id: int, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _require_my_booking(booking_id, tg_id)
    return await _decide(booking_id, "confirmed", uid)


@router.post("/booking/requests/{booking_id}/decline")
async def booking_decline(booking_id: int, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _require_my_booking(booking_id, tg_id)
    return await _decide(booking_id, "declined", uid)


@router.get("/booking/mine")
async def booking_mine(p: Principal = Depends(booking_principal)) -> dict:
    """The caller's own upcoming bookings (pending + confirmed). Any signed-in account: a friend and a guest
    have no user record, and what they see is only what was booked from their own telegram account."""
    if not p.tg_id:
        raise HTTPException(status_code=401, detail="missing or invalid auth")
    rows = await list_bookings_all_owners(statuses=("pending", "confirmed"), upcoming_only=True)
    return {"bookings": [await requester_view(b) for b in rows if b.requester_tg_id == p.tg_id]}


def is_requester(b: Booking, p: Principal) -> bool:
    """A booking made while signed in is changed by that account; one made without — by whoever holds its token."""
    return p.tg_id == b.requester_tg_id if b.requester_tg_id else True


@router.post("/booking/{token}/cancel")
async def booking_cancel(token: str, p: Principal = Depends(booking_principal)) -> dict:
    """Cancel a booking by its token: the requester (`is_requester`) or the owner of the calendar; Zarya's
    reminder guard no-ops the armed jobs afterwards."""
    b = await get_booking(token=token)
    if not b or b.status not in ("pending", "confirmed"):
        raise HTTPException(status_code=404, detail="not found")
    is_owner = bool(p.tg_id) and p.tg_id in config.allowed_ids and b.user_id == await _caller_uid(p.tg_id)
    if not (is_owner or is_requester(b, p)):
        raise HTTPException(status_code=403 if p.tg_id else 401, detail="not your booking")
    new_status = "cancelled_by_owner" if is_owner else "cancelled_by_requester"
    return await _decide(b.id, new_status, b.user_id)


# ── owner config: availability windows / meeting types / manual blocks ──────

class AvailBody(BaseModel):
    context: str = "friends"
    # #232: ровно одно из двух — weekday (повторяется каждую неделю) или
    # specific_date (разовое окно на конкретную дату, "YYYY-MM-DD").
    weekday: Optional[int] = Field(default=None, ge=0, le=6)
    specific_date: Optional[str] = None
    start_time: str          # "HH:MM"
    end_time: str
    tz: str = "Europe/Moscow"
    slot_minutes: int = 60
    min_notice_hours: int = 12
    max_advance_days: int = 60
    buffer_before_min: int = 0
    buffer_after_min: int = 0
    active: bool = True

    @model_validator(mode="after")
    def _exactly_one_day_kind(self) -> "AvailBody":
        if (self.weekday is None) == (self.specific_date is None):
            raise ValueError("укажи ровно одно: weekday или specific_date")
        return self


class MeetingTypeBody(BaseModel):
    context: str = "friends"
    slug: str
    title: str = ""
    duration_min: int = 60
    location_kind: str = "call"
    location_value: str = ""
    requires_approval: bool = False
    description: str = ""
    color: str = ""
    active: bool = True


class BlockBody(BaseModel):
    start: str
    end: str
    reason: str = ""


class BlockEditBody(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None
    reason: Optional[str] = None


async def _owner_uid_or_404(tg_id: int) -> str:
    from core.user_manager import get_user_id
    uid = await get_user_id(tg_id)
    if not uid:
        raise HTTPException(status_code=404, detail="no user")
    return uid


@router.get("/booking/availability")
async def avail_list(tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    return {"windows": await bkrepo.list_availability(uid)}


@router.post("/booking/availability")
async def avail_add(body: AvailBody, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    if body.context not in _CONTEXTS:
        raise HTTPException(status_code=400, detail="bad context")
    return await bkrepo.add_availability(uid, body.model_dump())


@router.patch("/booking/availability/{row_id}")
async def avail_edit(row_id: int, body: dict, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    row = await bkrepo.edit_availability(row_id, uid, body)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return row


@router.delete("/booking/availability/{row_id}")
async def avail_del(row_id: int, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    return {"deleted": await bkrepo.del_availability(row_id, uid)}


@router.get("/booking/meeting-types")
async def mt_list(context: str = Query(""), p: Principal = Depends(booking_principal)) -> dict:
    uid = await _owner_user_id()
    if context == "arcana" and uid:
        await bkrepo.ensure_practice_kinds(uid)
    items = await bkrepo.list_meeting_types(uid) if uid else []
    if context:
        items = [m for m in items if m.get("context") == context]
    if p.role not in ("admin",):
        items = [{k: v for k, v in m.items() if k != "user_id"} for m in items if m.get("active")]
    return {"types": items}


@router.post("/booking/meeting-types")
async def mt_add(body: MeetingTypeBody, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    if body.context not in _CONTEXTS:
        raise HTTPException(status_code=400, detail="bad context")
    return await bkrepo.add_meeting_type(uid, body.model_dump())


@router.patch("/booking/meeting-types/{row_id}")
async def mt_edit(row_id: int, body: dict, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    row = await bkrepo.edit_meeting_type(row_id, uid, body)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return row


@router.delete("/booking/meeting-types/{row_id}")
async def mt_del(row_id: int, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    return {"deleted": await bkrepo.del_meeting_type(row_id, uid)}


@router.get("/booking/blocks")
async def block_list(tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    return {"blocks": await bkrepo.list_blocks(uid)}


@router.post("/booking/blocks")
async def block_add(body: BlockBody, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    try:
        s, e = _parse_dt(body.start), _parse_dt(body.end)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad datetime")
    if e <= s:
        raise HTTPException(status_code=400, detail="end before start")
    return await bkrepo.add_block(uid, s, e, body.reason.strip())


@router.patch("/booking/blocks/{row_id}")
async def block_edit(row_id: int, body: BlockEditBody, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    try:
        s = _parse_dt(body.start) if body.start else None
        e = _parse_dt(body.end) if body.end else None
    except ValueError:
        raise HTTPException(status_code=400, detail="bad datetime")
    if s and e and e <= s:
        raise HTTPException(status_code=400, detail="end before start")
    row = await bkrepo.edit_block(row_id, uid, start_at=s, end_at=e, reason=body.reason)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return row


@router.delete("/booking/blocks/{row_id}")
async def block_del(row_id: int, tg_id: int = Depends(current_user_id)) -> dict:
    uid = await _owner_uid_or_404(tg_id)
    return {"deleted": await bkrepo.del_block(row_id, uid)}


@router.get("/booking/feed-url")
async def booking_feed_url(request: Request, tg_id: int = Depends(current_user_id)) -> dict:
    from core.user_manager import get_user_id
    uid = await get_user_id(tg_id)
    if not uid:
        raise HTTPException(status_code=404, detail="no user")
    base = str(request.base_url).rstrip("/")
    return {"url": f"{base}/feed/{feed_token(uid)}.ics"}


@router.get("/booking/nexus-feed-url")
async def nexus_feed_url(request: Request, tg_id: int = Depends(current_user_id)) -> Response:
    """The `webcal://` link for the tasks-only feed (the Mini App button «Подключить Apple Календарь»).
    A secret: not logged here, not cached."""
    from core.user_manager import get_user_id
    uid = await get_user_id(tg_id)
    if not uid:
        raise HTTPException(status_code=404, detail="no user")
    token = tasks_feed_token(uid)
    if not token:
        raise HTTPException(status_code=503, detail="feed is off")
    body = json.dumps({"url": f"webcal://{request.base_url.netloc}/feed/nexus/{token}.ics"})
    return Response(content=body, media_type="application/json", headers={"Cache-Control": "no-store"})
