"""miniapp/backend/routes/mcp_obraz_write.py — wardrobe changes for the MCP server kai-mcp (#414).

Routes under the gate `mcp_obraz_write_gate` (Bearer required, a token of its own), everything in the body:
  • `POST /api/mcp/obraz/write/wishlist` — a wanted thing (name, type, colour, size, why, priority, shop link and price);
    the answer names similar things already there;
  • `POST /api/mcp/obraz/write/target` — quantity, spec or note of a plan target;
  • `POST /api/mcp/obraz/write/target/count` — count a thing towards a plan target;
  • `POST /api/mcp/obraz/write/target/uncount` — take a counted thing out of a plan target (#441);
  • `POST /api/mcp/obraz/write/look` — a look from her things or words;
  • `POST /api/mcp/obraz/write/condition` — an owned thing's condition (selling with price and place);
  • `POST /api/mcp/obraz/write/item` — a thing she already has (#432);
  • `POST /api/mcp/obraz/write/item/edit` — fields of a thing, set or cleared;
  • `POST /api/mcp/obraz/write/item/bought` — a wishlist thing becomes owned;
  • `POST /api/mcp/obraz/write/profile` — a profile section: entries added or removed, text replaced;
  • `POST /api/mcp/obraz/write/measurement` — a value of a known measure type;
  • `POST /api/mcp/obraz/write/target/add` — a new plan point;
  • `POST /api/mcp/obraz/write/look/edit` — a look's fields or its whole formula;
  • `POST /api/mcp/obraz/write/item/state` — archive a thing, reject a wanted one, bring one back (#443);
  • `POST /api/mcp/obraz/write/wear` — «Надела»: a thing or a whole look on a day;
  • `POST /api/mcp/obraz/write/link` and `…/link/edit` — a shop link of a thing, and its price, dates or verdict;
  • `POST /api/mcp/obraz/write/routine` and `…/routine/edit` — a care routine and its steps;
  • `POST /api/mcp/obraz/write/guide` and `…/guide/edit` — a guide: title, markdown text, tags, her thing or routine (#452);
  • `POST /api/mcp/obraz/write/service` and `…/service/edit` — a master, salon, atelier or clinic (#452);
  • `POST /api/mcp/obraz/write/undo` — undo one change of THIS token, not older than 7 days (the same function as the
    «Отменить» button in Nexus).
No deletes, no payments. No LLM. Texts of things never reach the logs or alerts: on an error only
the exception type is logged, the log group gets the action and an id. The owner gets «🪞 Claude …» with an undo button.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import obraz_write as ow
from core.bot_notify import notify_user
from core.mcp_memory import McpMemoryError
from core.mcp_tasks import DailyLimiter
from core.repos import pg_obraz_mcp_repo as writes
from core.repos.obraz_tables import (COLOR_CATEGORIES, CURRENCIES, ITEM_AVAILABILITY, ITEM_CONDITIONS, ITEM_ROLES, ITEM_STATES, ITEM_TYPES,
                                    MEASURE_UNITS, PLACES, PROFILE_SECTIONS, SCHEDULE_KINDS, SEASONS, SERVICE_KINDS,
                                    SERVICE_STATUSES, VERDICTS)
from core.user_manager import get_user_id
from miniapp.backend.atelier_page import closed_when_moved
from miniapp.backend.auth import current_user_id
from miniapp.backend.mcp_obraz_write_auth import mcp_obraz_write_gate

logger = logging.getLogger("miniapp.mcp_obraz_write")

router = APIRouter(dependencies=[Depends(closed_when_moved)])

_write_limiter = DailyLimiter(ow.WRITE_LIMIT_PER_DAY)
_undo_limiter = DailyLimiter(ow.UNDO_LIMIT_PER_DAY)

_UNDO_STATUS = {"not_found": 404, "expired": 410, "changed": 409}
_Type = Literal[tuple(ITEM_TYPES)]                         # type: ignore[valid-type]
_Currency = Literal[CURRENCIES]                            # type: ignore[valid-type]
_ColorCategory = Literal[tuple(COLOR_CATEGORIES)]          # type: ignore[valid-type]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WishlistBody(_Body):
    name: str = Field(min_length=1, max_length=200)
    type: _Type
    color: Optional[str] = Field(default=None, max_length=80)
    color_category: Optional[_ColorCategory] = None
    size: Optional[str] = Field(default=None, max_length=60)
    why_this: Optional[str] = Field(default=None, max_length=2000)
    priority: Optional[int] = Field(default=None, ge=1, le=3)
    url: Optional[str] = Field(default=None, max_length=2000)
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None


class TargetBody(_Body):
    target_id: int = Field(ge=1)
    target_qty: Optional[int] = Field(default=None, ge=1, le=1000)
    spec: Optional[str] = Field(default=None, max_length=500)
    note: Optional[str] = Field(default=None, max_length=1000)


class UncountBody(_Body):
    target_id: int = Field(ge=1)
    item_id: int = Field(ge=1)


class CountBody(_Body):
    target_id: int = Field(ge=1)
    item_id: int = Field(ge=1)
    qty: Optional[int] = Field(default=None, ge=1, le=1000)


class EntryBody(_Body):
    item_id: Optional[int] = Field(default=None, ge=1)
    free_text: Optional[str] = Field(default=None, max_length=300)


class LookBody(_Body):
    title: str = Field(min_length=1, max_length=200)
    entries: List[EntryBody] = Field(min_length=1, max_length=ow.LOOK_ENTRIES_MAX)
    scenario: Optional[str] = Field(default=None, max_length=1000)
    seasons: Optional[List[Literal[SEASONS]]] = None        # type: ignore[valid-type]
    weather: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=2000)


class ConditionBody(_Body):
    item_id: int = Field(ge=1)
    condition: Literal[ITEM_CONDITIONS]                     # type: ignore[valid-type]
    sale_price: Optional[float] = Field(default=None, ge=0)
    sale_currency: Optional[_Currency] = None
    sale_where: Optional[str] = Field(default=None, max_length=120)


_Season = Literal[SEASONS]                                 # type: ignore[valid-type]
_Place = Literal[tuple(PLACES)]                            # type: ignore[valid-type]
_Line = lambda n: Field(default=None, max_length=n)       # noqa: E731


_Tag = Annotated[str, Field(min_length=1, max_length=40)]


class ThingFields(_Body):
    brand: Optional[str] = _Line(120)
    color: Optional[str] = _Line(80)
    color_category: Optional[_ColorCategory] = None
    size: Optional[str] = _Line(60)
    material: Optional[str] = _Line(200)
    seasons: Optional[List[_Season]] = None
    places: Optional[List[_Place]] = None
    wear_notes: Optional[str] = _Line(2000)
    care_notes: Optional[str] = _Line(2000)
    usage_notes: Optional[str] = _Line(2000)
    why_this: Optional[str] = _Line(2000)
    replace_when: Optional[str] = _Line(1000)
    notes: Optional[str] = _Line(4000)
    # #443: the rest of a thing's own fields
    availability: Optional[Literal[ITEM_AVAILABILITY]] = None    # type: ignore[valid-type]
    role: Optional[Literal[ITEM_ROLES]] = None                    # type: ignore[valid-type]
    composition: Optional[str] = _Line(8000)
    volume: Optional[str] = _Line(60)
    usage_frequency: Optional[str] = _Line(120)
    opened_on: Optional[date] = None
    expires_on: Optional[date] = None
    areas: Optional[List[_Tag]] = Field(default=None, max_length=20)
    cat_risk: Optional[List[_Tag]] = Field(default=None, max_length=20)
    routine_order: Optional[int] = Field(default=None, ge=1, le=999)


class ItemBody(ThingFields):
    name: str = Field(min_length=1, max_length=200)
    type: _Type
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None
    purchased_on: Optional[date] = None


# the public name of the purchase price is `price`, as in `item` and `item/bought`
_CLEARABLE = tuple("price" if f == "purchase_price" else f for f in writes.CLEARABLE_ITEM_FIELDS)
_Clearable = Literal[_CLEARABLE]                           # type: ignore[valid-type]


class ItemEditBody(ThingFields):
    item_id: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    type: Optional[_Type] = None
    priority: Optional[int] = Field(default=None, ge=1, le=3)
    purchased_on: Optional[date] = None
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None
    purchase_no: Optional[int] = Field(default=None, ge=1, le=100_000)
    uses_per_pack: Optional[int] = Field(default=None, ge=1, le=10_000)
    clear: Optional[List[_Clearable]] = Field(default=None, max_length=len(_CLEARABLE))


class StateBody(_Body):
    item_id: int = Field(ge=1)
    state: Literal[ITEM_STATES]                             # type: ignore[valid-type]


class WearBody(_Body):
    item_id: Optional[int] = Field(default=None, ge=1)
    look_id: Optional[int] = Field(default=None, ge=1)
    worn_on: Optional[date] = None


_Verdict = Literal[VERDICTS]                               # type: ignore[valid-type]


class LinkBody(_Body):
    item_id: int = Field(ge=1)
    url: str = Field(min_length=1, max_length=2000)
    shop: Optional[str] = _Line(120)
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None
    checked_on: Optional[date] = None
    promo_until: Optional[date] = None
    verdict: Optional[_Verdict] = None
    verdict_reason: Optional[str] = _Line(1000)


class LinkEditBody(_Body):
    link_id: int = Field(ge=1)
    url: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    shop: Optional[str] = _Line(120)
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None
    checked_on: Optional[date] = None
    promo_until: Optional[date] = None
    verdict: Optional[_Verdict] = None
    verdict_reason: Optional[str] = _Line(1000)
    clear: Optional[List[Literal["shop", "price", "checked_on", "promo_until", "verdict_reason"]]] = Field(
        default=None, max_length=5)


class StepBody(_Body):
    text: str = Field(min_length=1, max_length=300)
    item_id: Optional[int] = Field(default=None, ge=1)


_Schedule = Literal[SCHEDULE_KINDS]                        # type: ignore[valid-type]


class RoutineFields(_Body):
    periodicity: Optional[str] = _Line(120)
    schedule_kind: Optional[_Schedule] = None
    every_n_days: Optional[int] = Field(default=None, ge=1, le=3650)
    condition: Optional[str] = _Line(500)
    notes: Optional[str] = _Line(4000)


class RoutineBody(RoutineFields):
    name: str = Field(min_length=1, max_length=200)
    steps: List[StepBody] = Field(min_length=1, max_length=40)


class RoutineEditBody(RoutineFields):
    routine_id: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    steps: Optional[List[StepBody]] = Field(default=None, min_length=1, max_length=40)
    clear: Optional[List[Literal["periodicity", "schedule_kind", "every_n_days", "condition", "notes"]]] = Field(
        default=None, max_length=5)


class GuideFields(_Body):
    category: Optional[str] = _Line(80)
    tags: Optional[List[Annotated[str, Field(min_length=1, max_length=60)]]] = Field(default=None, max_length=30)
    item_id: Optional[int] = Field(default=None, ge=1)
    routine_id: Optional[int] = Field(default=None, ge=1)


class GuideBody(GuideFields):
    title: str = Field(min_length=1, max_length=200)
    body_md: str = Field(min_length=1, max_length=50_000)


class GuideEditBody(GuideFields):
    guide_id: int = Field(ge=1)
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    body_md: Optional[str] = Field(default=None, min_length=1, max_length=50_000)
    clear: Optional[List[Literal["tags", "category", "item_id", "routine_id"]]] = Field(default=None, max_length=4)


class ServiceFields(_Body):
    url: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    address: Optional[str] = _Line(300)
    price_note: Optional[str] = _Line(1000)
    valid_until: Optional[date] = None
    status: Optional[Literal[SERVICE_STATUSES]] = None             # type: ignore[valid-type]
    notes: Optional[str] = _Line(4000)


class ServiceBody(ServiceFields):
    kind: Literal[SERVICE_KINDS]                                     # type: ignore[valid-type]
    name: str = Field(min_length=1, max_length=200)


class ServiceEditBody(ServiceFields):
    service_id: int = Field(ge=1)
    kind: Optional[Literal[SERVICE_KINDS]] = None                    # type: ignore[valid-type]
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    clear: Optional[List[Literal["url", "address", "price_note", "valid_until", "notes"]]] = Field(default=None,
                                                                                                    max_length=5)


class BoughtBody(_Body):
    item_id: int = Field(ge=1)
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[_Currency] = None
    purchased_on: Optional[date] = None
    size: Optional[str] = _Line(60)
    color: Optional[str] = _Line(80)
    color_category: Optional[_ColorCategory] = None


class ProfileBody(_Body):
    section: Literal[PROFILE_SECTIONS]                       # type: ignore[valid-type]
    text: Optional[str] = _Line(4000)
    add: Optional[List[str]] = Field(default=None, max_length=20)
    remove: Optional[List[str]] = Field(default=None, max_length=20)


class MeasurementBody(_Body):
    name: str = Field(min_length=1, max_length=40)
    value: float = Field(gt=0)
    measured_on: Optional[date] = None
    note: Optional[str] = _Line(300)
    unit: Optional[Literal[tuple(MEASURE_UNITS)]] = None      # type: ignore[valid-type]  # creates a missing type (#443)


class TargetAddBody(_Body):
    category: str = Field(min_length=1, max_length=80)
    need: int = Field(ge=1, le=1000)
    spec: Optional[str] = _Line(500)
    note: Optional[str] = _Line(1000)
    type: Optional[_Type] = None


class LookEditBody(_Body):
    look_id: int = Field(ge=1)
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    entries: Optional[List[EntryBody]] = Field(default=None, min_length=1, max_length=ow.LOOK_ENTRIES_MAX)
    scenario: Optional[str] = _Line(1000)
    seasons: Optional[List[_Season]] = None
    weather: Optional[str] = _Line(200)
    notes: Optional[str] = _Line(2000)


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
        logger.warning("mcp obraz write notify failed (%s)", type(e).__name__)


async def _write(action: str, tg_id: int, fn: Callable, *args: Any, **kwargs: Any) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_write_limiter)
    try:
        res = await asyncio.to_thread(fn, user_id, *args, **kwargs)
    except McpMemoryError as e:
        _write_limiter.release()
        raise HTTPException(status_code=e.status, detail=e.detail())
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values, that is her things
        _write_limiter.release()
        logger.warning("mcp obraz write %s failed: %s", action, type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "the wardrobe is unavailable"})
    await _tell_owner(tg_id, ow.chat_text(action, res["_text"]), ow.undo_keyboard(res["undo_id"]))
    await ow.send_alert(ow.alert_written(action, res["id"]))
    return ow.public(res)


@router.post("/mcp/obraz/write/wishlist", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_wishlist(body: WishlistBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("wishlist_add", tg_id, lambda u: ow.add_wishlist(u, **body.model_dump()))


@router.post("/mcp/obraz/write/target", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_target(body: TargetBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"target_id"})
    return await _write("target_change", tg_id, lambda u: ow.change_target(u, body.target_id, **values))


@router.post("/mcp/obraz/write/target/count", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_target_count(body: CountBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("target_count", tg_id, lambda u: ow.count_towards_target(u, body.target_id, body.item_id, body.qty))


@router.post("/mcp/obraz/write/target/uncount", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_target_uncount(body: UncountBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("target_uncount", tg_id, lambda u: ow.uncount_from_target(u, body.target_id, body.item_id))


@router.post("/mcp/obraz/write/look", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_look(body: LookBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"entries"})
    entries = [e.model_dump() for e in body.entries]
    return await _write("look_add", tg_id, lambda u: ow.add_look(u, entries=entries, **values))


@router.post("/mcp/obraz/write/condition", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_condition(body: ConditionBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"item_id"})
    return await _write("condition_set", tg_id, lambda u: ow.set_condition(u, body.item_id, **values))


@router.post("/mcp/obraz/write/item", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_item(body: ItemBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("item_add", tg_id, lambda u: ow.add_item(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/item/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_item_edit(body: ItemEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"item_id"}, exclude_none=True)
    return await _write("item_edit", tg_id, lambda u: ow.edit_item(u, body.item_id, **values))


@router.post("/mcp/obraz/write/item/bought", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_item_bought(body: BoughtBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"item_id"}, exclude_none=True)
    return await _write("item_bought", tg_id, lambda u: ow.mark_bought(u, body.item_id, **values))


@router.post("/mcp/obraz/write/profile", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_profile(body: ProfileBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"section"}, exclude_none=True)
    return await _write("profile_change", tg_id, lambda u: ow.change_profile(u, body.section, **values))


@router.post("/mcp/obraz/write/measurement", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_measurement(body: MeasurementBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("measurement_add", tg_id, lambda u: ow.add_measurement(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/target/add", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_target_add(body: TargetAddBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("target_add", tg_id, lambda u: ow.add_target(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/look/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_look_edit(body: LookEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"look_id", "entries"}, exclude_none=True)
    if body.entries is not None:
        values["entries"] = [e.model_dump() for e in body.entries]
    return await _write("look_change", tg_id, lambda u: ow.change_look(u, body.look_id, **values))


@router.post("/mcp/obraz/write/item/state", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_item_state(body: StateBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("item_state", tg_id, lambda u: ow.set_state(u, body.item_id, state=body.state))


@router.post("/mcp/obraz/write/wear", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_wear(body: WearBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("wear_add", tg_id, lambda u: ow.add_wear(u, **body.model_dump()))


@router.post("/mcp/obraz/write/link", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_link(body: LinkBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"item_id"})
    return await _write("link_add", tg_id, lambda u: ow.add_link(u, body.item_id, **values))


@router.post("/mcp/obraz/write/link/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_link_edit(body: LinkEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"link_id"}, exclude_none=True)
    return await _write("link_change", tg_id, lambda u: ow.change_link(u, body.link_id, **values))


@router.post("/mcp/obraz/write/routine", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_routine(body: RoutineBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("routine_add", tg_id, lambda u: ow.add_routine(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/routine/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_routine_edit(body: RoutineEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"routine_id"}, exclude_none=True)
    return await _write("routine_change", tg_id, lambda u: ow.change_routine(u, body.routine_id, **values))


@router.post("/mcp/obraz/write/guide", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_guide(body: GuideBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("guide_add", tg_id, lambda u: ow.add_guide(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/guide/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_guide_edit(body: GuideEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"guide_id"}, exclude_none=True)
    return await _write("guide_change", tg_id, lambda u: ow.change_guide(u, body.guide_id, **values))


@router.post("/mcp/obraz/write/service", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_service(body: ServiceBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    return await _write("service_add", tg_id, lambda u: ow.add_service(u, **body.model_dump(exclude_none=True)))


@router.post("/mcp/obraz/write/service/edit", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_service_edit(body: ServiceEditBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    values = body.model_dump(exclude={"service_id"}, exclude_none=True)
    return await _write("service_change", tg_id, lambda u: ow.change_service(u, body.service_id, **values))


@router.post("/mcp/obraz/write/undo", dependencies=[Depends(mcp_obraz_write_gate)])
async def mcp_undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_undo_limiter)
    try:
        res = await asyncio.to_thread(ow.undo, user_id, body.undo_id)
    except Exception as e:  # noqa: BLE001
        _undo_limiter.release()
        logger.warning("mcp obraz undo failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "undo_failed", "message": "the wardrobe is unavailable"})
    outcome = res["outcome"]
    if outcome in _UNDO_STATUS:
        _undo_limiter.release()
        raise HTTPException(status_code=_UNDO_STATUS[outcome], detail={"code": outcome, "message": ow.UNDO_WORDS[outcome]})
    if outcome == "already_undone":
        _undo_limiter.release()
        return {"status": "already_undone", "id": res["ref_id"]}
    await _tell_owner(tg_id, ow.undo_chat_text(res["action"]))
    await ow.send_alert(ow.alert_undone(res["action"], res["ref_id"]))
    return {"status": outcome, "id": res["ref_id"]}
