"""miniapp/backend/routes/obraz.py — /api/obraz/*: wardrobe and care (the Atelier dashboard).

Owner only (current_user_id: initData or the shared hl_session cookie). No service-token gate is attached.
Field validation lives in core.repos.pg_obraz_repo; here ValueError → 422 and NotFound → 404.
Item photos go through core.obraz_photo; every item that goes out carries signed `photo_url` / `photo_thumb`.
"""
from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict

from core import obraz_photo, obraz_rates
from core.repos import pg_obraz_care_repo as care
from core.repos import pg_obraz_import_repo as imports
from core.repos import pg_obraz_repo as repo
from core.repos import pg_obraz_wear_repo as wears
from core.user_manager import get_user_id
from core.atelier import care_day
from miniapp.backend._helpers import today_user_tz
from miniapp.backend.atelier_page import closed_when_moved
from miniapp.backend.auth import current_user_id

router = APIRouter(dependencies=[Depends(closed_when_moved)])


async def _owner(tg_id: int = Depends(current_user_id)) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=403, detail="forbidden")
    return user_id


def _plain(value: Any) -> Any:
    """Money and measurements go out as JSON numbers (a Decimal would be serialised as a string).
    An item (a dict with `photo_public_id`) also gets the signed URLs of its photo."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        out = {k: _plain(v) for k, v in value.items()}
        if "photo_public_id" in out:
            out.update(obraz_photo.photo_urls(out["photo_public_id"]))
        return out
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


async def _run(fn: Callable, *args: Any, **kwargs: Any) -> Any:
    try:
        return _plain(await asyncio.to_thread(fn, *args, **kwargs))
    except repo.NotFound as e:
        raise HTTPException(status_code=404, detail=f"{e} not found")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _found(value: Any, what: str) -> Any:
    if not value:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return value


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def sent(self) -> Dict[str, Any]:
        """Only what the client sent: an explicit null clears a field, an absent one keeps it."""
        return self.model_dump(exclude_unset=True)


class ItemBody(_Body):
    type: Optional[str] = None
    name: Optional[str] = None
    brand: Optional[str] = None
    state: Optional[str] = None
    condition: Optional[str] = None
    color: Optional[str] = None
    color_category: Optional[str] = None
    seasons: Optional[List[str]] = None
    places: Optional[List[str]] = None
    purchase_price: Optional[float] = None
    currency: Optional[str] = None
    purchased_on: Optional[date] = None
    wear_notes: Optional[str] = None
    care_notes: Optional[str] = None
    cat_risk: Optional[List[str]] = None
    why_this: Optional[str] = None
    usage_notes: Optional[str] = None
    availability: Optional[str] = None
    priority: Optional[int] = None
    photo_public_id: Optional[str] = None
    notes: Optional[str] = None
    composition: Optional[str] = None
    volume: Optional[str] = None
    opened_on: Optional[date] = None
    expires_on: Optional[date] = None
    areas: Optional[List[str]] = None
    usage_frequency: Optional[str] = None
    routine_order: Optional[int] = None
    uses_per_pack: Optional[int] = None
    purchase_no: Optional[int] = None
    size: Optional[str] = None
    material: Optional[str] = None
    role: Optional[str] = None
    replace_when: Optional[str] = None
    sale_price: Optional[float] = None
    sale_currency: Optional[str] = None
    sale_where: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None
    trust: Optional[str] = None


class PhotoLinkBody(_Body):
    url: str


class LinkBody(_Body):
    shop: Optional[str] = None
    url: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    checked_on: Optional[date] = None
    promo_until: Optional[date] = None
    verdict: Optional[str] = None
    verdict_reason: Optional[str] = None
    trust: Optional[str] = None


class AnalogBody(_Body):
    verdict: Optional[str] = None
    verdict_reason: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    price_date: Optional[date] = None
    shop: Optional[str] = None


class TargetLinkBody(_Body):
    qty: Optional[int] = None


class TargetBody(_Body):
    category: Optional[str] = None
    spec: Optional[str] = None
    target_qty: Optional[int] = None
    note: Optional[str] = None
    links_note: Optional[str] = None            # the import's second note; null removes it
    type: Optional[str] = None


class WearBody(_Body):
    worn_on: Optional[date] = None             # the owner's today when absent


class CareMarkBody(_Body):
    routine_id: int
    step_order: int
    done_on: Optional[date] = None             # the owner's today when absent
    done: bool = True


class LookEntryBody(_Body):
    item_id: Optional[int] = None
    purchase_no: Optional[int] = None
    free_text: Optional[str] = None


class LookBody(_Body):
    title: Optional[str] = None
    scenario: Optional[str] = None
    seasons: Optional[List[str]] = None
    weather: Optional[str] = None
    notes: Optional[str] = None
    entries: Optional[List[LookEntryBody]] = None     # the whole formula, in order; absent keeps it


class RoutineBody(_Body):
    name: Optional[str] = None
    steps: Optional[List[Any]] = None          # strings or {order, text, item_id?}
    schedule_kind: Optional[str] = None
    every_n_days: Optional[int] = None
    condition: Optional[str] = None
    periodicity: Optional[str] = None
    notes: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None
    trust: Optional[str] = None


class ProfileBody(_Body):
    content: str = ""
    entries: List[str] = []
    attrs: Optional[Dict[str, Any]] = None
    trust: Optional[str] = None


class FragmentBody(_Body):
    target_type: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    trust: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    exclude_reason: Optional[str] = None


class BulkStatusBody(_Body):
    ids: List[int]
    status: str


class CommitBody(_Body):
    ids: Optional[List[int]] = None
    source_id: Optional[int] = None


class MeasureTypeBody(_Body):
    name: str
    unit: str


class MeasurementBody(_Body):
    type_id: int
    measured_on: date
    value: float
    note: Optional[str] = None
    date_precision: str = "exact"


# ── items ────────────────────────────────────────────────────────────────────

@router.get("/obraz/items")
async def items(type: Optional[str] = None, state: Optional[str] = None, condition: Optional[str] = None,
                availability: Optional[str] = None, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_items, user_id, type=type, state=state, condition=condition,
                      availability=availability)
    return {"total": len(rows), "items": rows}


@router.post("/obraz/items", status_code=201)
async def create_item(body: ItemBody, user_id: str = Depends(_owner),
                      tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    created = await _run(repo.create_item, user_id, body.sent())
    today, _ = await today_user_tz(tg_id)
    await asyncio.to_thread(obraz_rates.fix_purchase_rates, user_id, created["id"], today)
    return created


@router.get("/obraz/items/similar")
async def similar_items(name: str = Query(..., max_length=200), type: Optional[str] = None,
                        color: Optional[str] = Query(None, max_length=80), exclude: Optional[int] = None,
                        user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """Things she already has or wants that look like the one about to be added (before a second copy)."""
    rows = await _run(repo.similar_items, user_id, name, type=type, color=color, exclude_id=exclude)
    return {"total": len(rows), "items": rows}


@router.get("/obraz/items/{item_id}")
async def item_card(item_id: int, user_id: str = Depends(_owner),
                    tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    card = _found(await asyncio.to_thread(repo.item_card, user_id, item_id), "item")
    today, _ = await today_user_tz(tg_id)
    card["wears"] = await asyncio.to_thread(wears.wears_of, user_id, card, today)
    return _plain(card)


@router.patch("/obraz/items/{item_id}")
async def update_item(item_id: int, body: ItemBody, user_id: str = Depends(_owner),
                      tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    today, _ = await today_user_tz(tg_id)
    changed = _found(await _run(repo.update_item, user_id, item_id, body.sent(), today=today), "item")
    await asyncio.to_thread(obraz_rates.fix_purchase_rates, user_id, item_id, today)
    return changed


@router.delete("/obraz/items/{item_id}")
async def delete_item(item_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    gone = await asyncio.to_thread(repo.get_item, user_id, item_id)
    _found(await _run(repo.delete_item, user_id, item_id), "item")
    await obraz_photo.forget((gone or {}).get("photo_public_id"))
    return {"ok": True}


# ── item photo: a file or a direct link to an image, stored privately in Cloudinary ──────────────────────

async def _photo(call) -> Dict[str, Any]:
    try:
        return _plain(await call)
    except obraz_photo.PhotoError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    except repo.NotFound:
        raise HTTPException(status_code=404, detail="item not found")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/obraz/items/{item_id}/photo")
async def upload_photo(item_id: int, file: UploadFile = File(...), user_id: str = Depends(_owner)) -> Dict[str, Any]:
    content = await file.read(obraz_photo.MAX_BYTES + 1)
    try:
        content = obraz_photo.check_file(content, file.content_type)
    except obraz_photo.PhotoError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return await _photo(obraz_photo.attach(user_id, item_id, content, file.filename or "item.jpg"))


@router.post("/obraz/items/{item_id}/photo/url")
async def photo_from_link(item_id: int, body: PhotoLinkBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    async def run():
        return await obraz_photo.attach(user_id, item_id, obraz_photo.check_link(body.url))
    return await _photo(run())


@router.delete("/obraz/items/{item_id}/photo")
async def remove_photo(item_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _photo(obraz_photo.detach(user_id, item_id))


@router.post("/obraz/items/{item_id}/links", status_code=201)
async def add_link(item_id: int, body: LinkBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.add_link, user_id, item_id, body.sent())


@router.patch("/obraz/links/{link_id}")
async def update_link(link_id: int, body: LinkBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return _found(await _run(repo.update_link, user_id, link_id, body.sent()), "link")


@router.delete("/obraz/links/{link_id}")
async def delete_link(link_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.delete_link, user_id, link_id), "link")
    return {"ok": True}


@router.put("/obraz/items/{item_id}/analogs/{analog_id}")
async def add_analog(item_id: int, analog_id: int, body: Optional[AnalogBody] = None,
                     user_id: str = Depends(_owner)) -> Dict[str, Any]:
    await _run(repo.add_analog, user_id, item_id, analog_id, body.sent() if body else None)
    return {"ok": True}


@router.delete("/obraz/items/{item_id}/analogs/{analog_id}")
async def remove_analog(item_id: int, analog_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.remove_analog, user_id, item_id, analog_id), "analog")
    return {"ok": True}


# ── the wear log («Надела») ──────────────────────────────────────────────────

@router.post("/obraz/items/{item_id}/wears", status_code=201)
async def mark_worn(item_id: int, body: Optional[WearBody] = None, user_id: str = Depends(_owner),
                    tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    today, _ = await today_user_tz(tg_id)
    return await _run(wears.mark_worn, user_id, item_id, (body and body.worn_on) or today, today)


@router.delete("/obraz/wears/{wear_id}")
async def unmark_worn(wear_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(wears.unmark, user_id, wear_id), "wear")
    return {"ok": True}


# ── aggregates and lookup ────────────────────────────────────────────────────

@router.get("/obraz/summary")
async def summary(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.summary, user_id)


@router.get("/obraz/today")
async def today_context(user_id: str = Depends(_owner), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Her day where she is: the date in her time zone (Nexus's `tz_`) and the weather of her city, for «Сегодня»."""
    from miniapp.backend.routes.weather import weather_without_tip
    today, offset = await today_user_tz(tg_id)
    try:
        weather = await asyncio.wait_for(weather_without_tip(tg_id), timeout=8)
    except Exception:                                    # the weather is a hint: the screen works without it
        weather = None
    return {"today": today.isoformat(), "care_day": care_day.care_date(care_day.local_now(offset)).isoformat(),
            "tz_offset": offset, "weather": weather}


@router.get("/obraz/look-cost")
async def look_cost(ids: List[int] = Query(...), user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.look_cost, user_id, ids)


@router.get("/obraz/lookup")
async def lookup(q: str = Query(..., max_length=200), limit: int = 50,
                 user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.lookup, user_id, q, limit)
    return {"total": len(rows), "items": rows}


# ── routines ─────────────────────────────────────────────────────────────────

@router.get("/obraz/routines")
async def routines(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_routines, user_id)
    return {"total": len(rows), "routines": rows}


@router.post("/obraz/routines", status_code=201)
async def create_routine(body: RoutineBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.create_routine, user_id, body.sent())


@router.patch("/obraz/routines/{routine_id}")
async def update_routine(routine_id: int, body: RoutineBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return _found(await _run(repo.update_routine, user_id, routine_id, body.sent()), "routine")


@router.get("/obraz/care-marks")
async def care_marks(start: date = Query(..., alias="from"), end: date = Query(..., alias="to"),
                     user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """The care history: which steps were done on which day."""
    return {"marks": await _run(care.list_marks, user_id, start, end), "uses": await _run(care.uses, user_id)}


@router.put("/obraz/care-marks")
async def care_mark(body: CareMarkBody, user_id: str = Depends(_owner),
                    tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    today, _ = await today_user_tz(tg_id)
    return await _run(care.set_mark, user_id, body.routine_id, body.step_order, body.done_on or today, body.done, today)


@router.delete("/obraz/routines/{routine_id}")
async def delete_routine(routine_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.delete_routine, user_id, routine_id), "routine")
    return {"ok": True}


# ── style profile ────────────────────────────────────────────────────────────

@router.get("/obraz/profile")
async def profile(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_profile, user_id)
    return {"total": len(rows), "sections": rows}


@router.put("/obraz/profile/{section}")
async def put_profile(section: str, body: ProfileBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.put_profile_section, user_id, section, body.content, body.entries,
                      attrs=body.attrs, trust=body.trust)


@router.delete("/obraz/profile/{section}")
async def delete_profile(section: str, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.delete_profile_section, user_id, section), "section")
    return {"ok": True}


# ── body measurements ────────────────────────────────────────────────────────

@router.get("/obraz/measure-types")
async def measure_types(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_measure_types, user_id)
    return {"total": len(rows), "types": rows}


@router.post("/obraz/measure-types", status_code=201)
async def add_measure_type(body: MeasureTypeBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.add_measure_type, user_id, body.name, body.unit)


@router.get("/obraz/measurements")
async def measurements(type_id: Optional[int] = None, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_measurements, user_id, type_id)
    return {"total": len(rows), "measurements": rows}


@router.post("/obraz/measurements", status_code=201)
async def add_measurement(body: MeasurementBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(repo.add_measurement, user_id, body.type_id, body.measured_on, body.value, note=body.note,
                      date_precision=body.date_precision)


@router.delete("/obraz/measurements/{measurement_id}")
async def delete_measurement(measurement_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.delete_measurement, user_id, measurement_id), "measurement")
    return {"ok": True}


# ── outfit formulas (from the import or by hand) and guides (from the import) ─

@router.get("/obraz/looks")
async def looks(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_looks, user_id)
    return {"total": len(rows), "looks": rows}


@router.post("/obraz/looks", status_code=201)
async def create_look(body: LookBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """A look made by hand: it is the owner's, no import changes it."""
    values = body.sent()
    entries = values.pop("entries", None) or []
    return await _run(repo.create_look, user_id, values, entries)


@router.get("/obraz/looks/random")
async def random_look(scenario: Optional[str] = Query(None, max_length=200), season: Optional[str] = None,
                      weather: Optional[str] = None, gap: Optional[int] = None, temp: Optional[float] = None,
                      user_id: str = Depends(_owner), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """A look to wear by occasion, season, weather and degrees; things worn within `gap` days rest (see the repo)."""
    today, _ = await today_user_tz(tg_id)
    return await _run(wears.random_look, user_id, today, scenario=scenario, season=season, weather=weather, gap=gap,
                      temp=temp)


@router.post("/obraz/looks/{look_id}/wears", status_code=201)
async def mark_look_worn(look_id: int, body: Optional[WearBody] = None, user_id: str = Depends(_owner),
                         tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    today, _ = await today_user_tz(tg_id)
    return await _run(wears.mark_look_worn, user_id, look_id, (body and body.worn_on) or today, today)


@router.patch("/obraz/looks/{look_id}")
async def update_look(look_id: int, body: LookBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return _found(await _run(repo.update_look, user_id, look_id, body.sent()), "look")


@router.delete("/obraz/looks/{look_id}")
async def delete_look(look_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.delete_look, user_id, look_id), "look")
    return {"ok": True}


@router.get("/obraz/guides")
async def guides(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_guides, user_id)
    return {"total": len(rows), "guides": rows}


@router.get("/obraz/targets")
async def targets(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_targets, user_id)
    return {"total": len(rows), "targets": rows}


@router.post("/obraz/targets", status_code=201)
async def create_target(body: TargetBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """A point of the wardrobe plan made in the Atelier."""
    return await _run(repo.create_target, user_id, body.sent())


@router.patch("/obraz/targets/{target_id}")
async def update_target(target_id: int, body: TargetBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """A change by hand: the import no longer changes this target or brings back its old name."""
    return _found(await _run(repo.update_target, user_id, target_id, body.sent()), "target")


@router.delete("/obraz/targets/{target_id}")
async def remove_target(target_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """The target leaves the plan; its things stay, only their counting towards it goes."""
    _found(await _run(repo.remove_target, user_id, target_id), "target")
    return {"ok": True}


@router.put("/obraz/targets/{target_id}/items/{item_id}")
async def count_towards_target(target_id: int, item_id: int, body: Optional[TargetLinkBody] = None,
                               user_id: str = Depends(_owner)) -> Dict[str, Any]:
    """The owner counts a thing towards a wardrobe target by hand; it wins over the links file."""
    await _run(repo.link_target_item, user_id, target_id, item_id, body.qty if body else None)
    return {"ok": True}


@router.delete("/obraz/targets/{target_id}/items/{item_id}")
async def take_out_of_target(target_id: int, item_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    _found(await _run(repo.unlink_target_item, user_id, target_id, item_id), "link")
    return {"ok": True}


@router.get("/obraz/services")
async def services(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(repo.list_services, user_id)
    return {"total": len(rows), "services": rows}


# ── import: drafts are loaded by scripts/obraz_import.py and reviewed here ───

@router.get("/obraz/sources")
async def sources(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(imports.list_sources, user_id)
    return {"total": len(rows), "sources": rows}


@router.get("/obraz/sources/{source_id}")
async def source(source_id: int, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return _found(await _run(imports.get_source, user_id, source_id), "source")


@router.get("/obraz/import/staging")
async def staging(source_id: Optional[int] = None, target_type: Optional[str] = None, status: Optional[str] = None,
                  user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(imports.list_staging, user_id, source_id=source_id, target_type=target_type, status=status)
    return {"total": len(rows), "rows": rows}


@router.patch("/obraz/import/staging/{fragment_id}")
async def update_fragment(fragment_id: int, body: FragmentBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return _found(await _run(imports.update_fragment, user_id, fragment_id, body.sent()), "draft")


@router.post("/obraz/import/status")
async def bulk_status(body: BulkStatusBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(imports.set_status, user_id, body.ids, body.status)


@router.post("/obraz/import/commit")
async def commit(body: CommitBody, user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(imports.commit, user_id, ids=body.ids, source_id=body.source_id)


@router.get("/obraz/import/coverage")
async def coverage(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    return await _run(imports.coverage, user_id)


@router.get("/obraz/import/conflicts")
async def conflicts(user_id: str = Depends(_owner)) -> Dict[str, Any]:
    rows = await _run(imports.conflicts, user_id)
    return {"total": len(rows), "conflicts": rows}
