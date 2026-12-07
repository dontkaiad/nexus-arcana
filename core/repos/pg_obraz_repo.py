"""core/repos/pg_obraz_repo.py — storage of the wardrobe / care domain (Atelier).

Sync SQLAlchemy Core like pg_cats_repo; async callers wrap calls in asyncio.to_thread.
Every function takes the owner `user_id` first and never reads or links another owner's rows.
Raises ValueError on bad input and NotFound when a referenced row is not the owner's. No LLM here.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.db import get_engine
from core.repos.obraz_tables import (
    ITEM_AVAILABILITY, ITEM_CONDITIONS, ITEM_STATES, ITEM_TYPES, MEASURE_UNITS, PRIORITY_MAX, PRIORITY_MIN,
    PROFILE_SECTIONS, SEASONS,
    body_measurements as measurements_t,
    obraz_item_analogs as analogs_t,
    obraz_item_links as links_t,
    obraz_items as items_t,
    obraz_measure_types as types_t,
    obraz_profile as profile_t,
    obraz_routines as routines_t,
)


class NotFound(Exception):
    """The row does not exist or belongs to someone else."""


_LINE_LIMITS = {"name": 200, "brand": 120, "color": 80, "photo_public_id": 255}
_BLOCK_LIMITS = {"wear_notes": 2000, "care_notes": 2000, "why_this": 2000, "usage_notes": 2000, "notes": 4000}
_PRICE_MAX = Decimal("9999999999")


def _row(r) -> Dict[str, Any]:
    return dict(r._mapping)


def _line(value: Optional[str], limit: int) -> Optional[str]:
    """One-line text: collapsed whitespace; empty → None."""
    value = " ".join((value or "").split())
    if len(value) > limit:
        raise ValueError("text too long")
    return value or None


def _block(value: Optional[str], limit: int) -> Optional[str]:
    """Multi-line text: line breaks are kept; empty → None."""
    value = (value or "").strip()
    if len(value) > limit:
        raise ValueError("text too long")
    return value or None


def _list(values: Optional[Iterable[str]], max_items: int, max_len: int) -> List[str]:
    """List of short strings: no blanks, no case-insensitive repeats, order kept."""
    seen, out = set(), []
    for raw in values or []:
        value = _line(raw, max_len)
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            out.append(value)
    if len(out) > max_items:
        raise ValueError("too many list entries")
    return out


def _price(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    price = Decimal(str(value))
    if not price.is_finite() or not 0 <= price <= _PRICE_MAX:
        raise ValueError("price out of range")
    return price


def _url(value: Optional[str]) -> str:
    url = (value or "").strip()
    if len(url) > 2000 or not url.lower().startswith(("http://", "https://")) or any(c.isspace() for c in url):
        raise ValueError("bad url")
    return url


def _choice(value: Any, allowed, field: str, *, optional: bool = False) -> Any:
    if value is None and optional:
        return None
    if value not in allowed:
        raise ValueError(f"bad {field}")
    return value


# ── items ────────────────────────────────────────────────────────────────────

def _item_values(values: Dict[str, Any]) -> Dict[str, Any]:
    """Validates and normalises only the keys that were passed (PATCH-friendly)."""
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key in _LINE_LIMITS:
            out[key] = _line(value, _LINE_LIMITS[key])
        elif key in _BLOCK_LIMITS:
            out[key] = _block(value, _BLOCK_LIMITS[key])
        elif key == "type":
            out[key] = _choice(value, ITEM_TYPES, "type")
        elif key == "state":
            out[key] = _choice(value, ITEM_STATES, "state")
        elif key == "condition":
            out[key] = _choice(value, ITEM_CONDITIONS, "condition", optional=True)
        elif key == "availability":
            out[key] = _choice(value, ITEM_AVAILABILITY, "availability", optional=True)
        elif key == "seasons":
            out[key] = _list(value, len(SEASONS), 20)
            if any(s not in SEASONS for s in out[key]):
                raise ValueError("bad season")
        elif key == "cat_risk":
            out[key] = _list(value, 20, 40)
        elif key == "priority":
            if value is not None and not PRIORITY_MIN <= int(value) <= PRIORITY_MAX:
                raise ValueError("bad priority")
            out[key] = value
        elif key == "purchase_price":
            out[key] = _price(value)
        elif key == "purchased_on":
            out[key] = value
        else:
            raise ValueError(f"unknown field {key}")
    if "name" in out and not out["name"]:
        raise ValueError("name is empty")
    return out


def create_item(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    vals = _item_values({"name": None, "type": None, **values})
    vals.setdefault("state", "owned")
    if vals["state"] == "owned":
        vals.setdefault("condition", "in_use")
    with get_engine().begin() as c:
        return _row(c.execute(insert(items_t).values(user_id=user_id, **vals).returning(items_t)).one())


def get_item(user_id: str, item_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
    return _row(r) if r else None


def list_items(user_id: str, *, type: Optional[str] = None, state: Optional[str] = None,
               condition: Optional[str] = None, availability: Optional[str] = None) -> List[Dict[str, Any]]:
    """Without `state` the archive is hidden. Newest first. Every item carries its shop `links`."""
    q = select(items_t).where(items_t.c.user_id == user_id)
    q = q.where(items_t.c.state == _choice(state, ITEM_STATES, "state")) if state else q.where(items_t.c.state != "archived")
    if type:
        q = q.where(items_t.c.type == _choice(type, ITEM_TYPES, "type"))
    if condition:
        q = q.where(items_t.c.condition == _choice(condition, ITEM_CONDITIONS, "condition"))
    if availability:
        q = q.where(items_t.c.availability == _choice(availability, ITEM_AVAILABILITY, "availability"))
    with get_engine().connect() as c:
        return _with_links(c, user_id, [_row(r) for r in c.execute(q.order_by(items_t.c.id.desc()))])


def _with_links(conn, user_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_item: Dict[int, List[Dict[str, Any]]] = {i["id"]: [] for i in items}
    if by_item:
        q = select(links_t).where(links_t.c.user_id == user_id, links_t.c.item_id.in_(by_item)).order_by(links_t.c.id)
        for r in conn.execute(q):
            by_item[r.item_id].append(_row(r))
    for item in items:
        item["links"] = by_item[item["id"]]
    return items


def price_of(item: Dict[str, Any]) -> Optional[Decimal]:
    """What an item costs: the paid price, else the cheapest shop link. Same rule as look_cost."""
    if item.get("purchase_price") is not None:
        return item["purchase_price"]
    prices = [link["price"] for link in item.get("links") or [] if link["price"] is not None]
    return min(prices) if prices else None


def update_item(user_id: str, item_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    vals = _item_values(values)
    if not vals:
        raise ValueError("nothing to change")
    if vals.get("state") == "owned" and "condition" not in vals:
        vals["condition"] = func.coalesce(items_t.c.condition, "in_use")     # bought from the wishlist
    with get_engine().begin() as c:
        r = c.execute(update(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                      .values(**vals, updated_at=func.now()).returning(items_t)).first()
    return _row(r) if r else None


def delete_item(user_id: str, item_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).rowcount)


def _own_item(conn, user_id: str, item_id: int) -> None:
    if not conn.execute(select(items_t.c.id).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first():
        raise NotFound("item")


def item_card(user_id: str, item_id: int) -> Optional[Dict[str, Any]]:
    """Item with its shop links, its analogs and the items it is an analog of."""
    item = get_item(user_id, item_id)
    if not item:
        return None
    with get_engine().connect() as c:
        item["links"] = [_row(r) for r in c.execute(
            select(links_t).where(links_t.c.item_id == item_id, links_t.c.user_id == user_id).order_by(links_t.c.id))]
        for key, mine, other in (("analogs", analogs_t.c.item_id, analogs_t.c.analog_item_id),
                                 ("analog_of", analogs_t.c.analog_item_id, analogs_t.c.item_id)):
            item[key] = [_row(r) for r in c.execute(
                select(items_t).join(analogs_t, items_t.c.id == other)
                .where(mine == item_id, analogs_t.c.user_id == user_id, items_t.c.user_id == user_id)
                .order_by(items_t.c.id))]
    return item


# ── shop links and analogs ───────────────────────────────────────────────────

def _link_values(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "shop":
            out[key] = _line(value, 120)
        elif key == "url":
            out[key] = _url(value)
        elif key == "price":
            out[key] = _price(value)
        elif key == "checked_on":
            out[key] = value
        else:
            raise ValueError(f"unknown field {key}")
    return out


def add_link(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    vals = _link_values({"url": None, **values})
    with get_engine().begin() as c:
        _own_item(c, user_id, item_id)
        return _row(c.execute(insert(links_t).values(user_id=user_id, item_id=item_id, **vals).returning(links_t)).one())


def update_link(user_id: str, link_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    vals = _link_values(values)
    if not vals:
        raise ValueError("nothing to change")
    with get_engine().begin() as c:
        r = c.execute(update(links_t).where(links_t.c.id == link_id, links_t.c.user_id == user_id)
                      .values(**vals, updated_at=func.now()).returning(links_t)).first()
    return _row(r) if r else None


def delete_link(user_id: str, link_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(links_t).where(links_t.c.id == link_id, links_t.c.user_id == user_id)).rowcount)


def add_analog(user_id: str, item_id: int, analog_item_id: int) -> None:
    if item_id == analog_item_id:
        raise ValueError("item cannot be its own analog")
    with get_engine().begin() as c:
        _own_item(c, user_id, item_id)
        _own_item(c, user_id, analog_item_id)
        c.execute(pg_insert(analogs_t).values(user_id=user_id, item_id=item_id, analog_item_id=analog_item_id)
                  .on_conflict_do_nothing())


def remove_analog(user_id: str, item_id: int, analog_item_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(analogs_t).where(
            analogs_t.c.user_id == user_id, analogs_t.c.item_id == item_id,
            analogs_t.c.analog_item_id == analog_item_id)).rowcount)


# ── routines ─────────────────────────────────────────────────────────────────

def _routine_values(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "name":
            out[key] = _line(value, 200)
            if not out[key]:
                raise ValueError("name is empty")
        elif key == "steps":                      # order matters and a step may repeat: no de-duplication
            steps = [s for s in (_line(v, 300) for v in value or []) if s]
            if len(steps) > 40:
                raise ValueError("too many steps")
            out[key] = steps
        elif key == "periodicity":
            out[key] = _line(value, 120)
        elif key == "notes":
            out[key] = _block(value, 4000)
        else:
            raise ValueError(f"unknown field {key}")
    return out


def list_routines(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        return [_row(r) for r in c.execute(
            select(routines_t).where(routines_t.c.user_id == user_id).order_by(routines_t.c.id))]


def create_routine(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    vals = _routine_values({"name": None, **values})
    with get_engine().begin() as c:
        return _row(c.execute(insert(routines_t).values(user_id=user_id, **vals).returning(routines_t)).one())


def update_routine(user_id: str, routine_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    vals = _routine_values(values)
    if not vals:
        raise ValueError("nothing to change")
    with get_engine().begin() as c:
        r = c.execute(update(routines_t).where(routines_t.c.id == routine_id, routines_t.c.user_id == user_id)
                      .values(**vals, updated_at=func.now()).returning(routines_t)).first()
    return _row(r) if r else None


def delete_routine(user_id: str, routine_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(routines_t).where(
            routines_t.c.id == routine_id, routines_t.c.user_id == user_id)).rowcount)


# ── style profile ────────────────────────────────────────────────────────────

def list_profile(user_id: str) -> List[Dict[str, Any]]:
    """Only the filled sections, in the PROFILE_SECTIONS order."""
    with get_engine().connect() as c:
        rows = [_row(r) for r in c.execute(select(profile_t).where(profile_t.c.user_id == user_id))]
    return sorted(rows, key=lambda r: PROFILE_SECTIONS.index(r["section"]))


def put_profile_section(user_id: str, section: str, content: str = "",
                        entries: Optional[List[str]] = None) -> Dict[str, Any]:
    """Replaces the whole section."""
    _choice(section, PROFILE_SECTIONS, "section")
    vals = {"content": _block(content, 4000) or "", "entries": _list(entries, 100, 300)}
    stmt = pg_insert(profile_t).values(user_id=user_id, section=section, **vals)
    stmt = stmt.on_conflict_do_update(constraint="uq_obraz_profile_section", set_={**vals, "updated_at": func.now()})
    with get_engine().begin() as c:
        return _row(c.execute(stmt.returning(profile_t)).one())


def delete_profile_section(user_id: str, section: str) -> bool:
    _choice(section, PROFILE_SECTIONS, "section")
    with get_engine().begin() as c:
        return bool(c.execute(delete(profile_t).where(
            profile_t.c.user_id == user_id, profile_t.c.section == section)).rowcount)


# ── body measurements: a dictionary of types and a history by date ───────────

def _visible_types(user_id: str):
    return select(types_t).where(types_t.c.user_id.is_(None) | (types_t.c.user_id == user_id))


def _type_view(r) -> Dict[str, Any]:
    return {"id": r.id, "name": r.name, "unit": r.unit, "position": r.position, "common": r.user_id is None}


def list_measure_types(user_id: str) -> List[Dict[str, Any]]:
    """Common types and the owner's own ones, in dictionary order."""
    with get_engine().connect() as c:
        return [_type_view(r) for r in c.execute(_visible_types(user_id).order_by(types_t.c.position, types_t.c.id))]


def add_measure_type(user_id: str, name: str, unit: str) -> Dict[str, Any]:
    """The owner's own type. A name already in the dictionary (any case) is refused: one name, one unit."""
    name = _line(name, 40)
    if not name:
        raise ValueError("name is empty")
    if unit not in MEASURE_UNITS:
        raise ValueError("unknown unit")
    with get_engine().begin() as c:
        known = c.execute(_visible_types(user_id)).all()
        if any(_fold(r.name) == _fold(name) for r in known):
            raise ValueError("type already exists")
        position = max((r.position for r in known), default=0) + 10
        row = c.execute(insert(types_t).values(user_id=user_id, name=name, unit=unit, position=position)
                        .returning(types_t)).one()
        return _type_view(row)


def _measure_value(value: Any, unit: str) -> Decimal:
    low, high, step = MEASURE_UNITS[unit]
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0 or not low <= number <= high:
        raise ValueError("value out of range")
    if number != number.quantize(Decimal("0.01")) or (step and number % Decimal(step)):
        raise ValueError("bad value step")
    return number


def add_measurement(user_id: str, type_id: int, measured_on: date, value: Any, *,
                    note: Optional[str] = None) -> Dict[str, Any]:
    """A second entry for the same day and type replaces the first one."""
    with get_engine().begin() as c:
        kind = c.execute(_visible_types(user_id).where(types_t.c.id == type_id)).first()
        if kind is None:
            raise NotFound("measure type")
        vals = {"value": _measure_value(value, kind.unit), "note": _line(note, 300)}
        stmt = pg_insert(measurements_t).values(user_id=user_id, type_id=type_id, measured_on=measured_on, **vals)
        stmt = stmt.on_conflict_do_update(constraint="uq_body_measurements_type_day",
                                          set_={**vals, "updated_at": func.now()})
        row = c.execute(stmt.returning(measurements_t.c.id)).one()
    return next(m for m in list_measurements(user_id, type_id) if m["id"] == row.id)


def list_measurements(user_id: str, type_id: Optional[int] = None, limit: int = 2000) -> List[Dict[str, Any]]:
    """Newest first; every row carries the name and unit of its type."""
    m = measurements_t
    q = (select(m.c.id, m.c.type_id, types_t.c.name, types_t.c.unit, m.c.measured_on, m.c.value, m.c.note)
         .select_from(m.join(types_t, m.c.type_id == types_t.c.id))
         .where(m.c.user_id == user_id))
    if type_id is not None:
        q = q.where(m.c.type_id == type_id)
    q = q.order_by(m.c.measured_on.desc(), types_t.c.position, m.c.id).limit(max(1, min(int(limit), 5000)))
    with get_engine().connect() as c:
        return [_row(r) for r in c.execute(q)]


def delete_measurement(user_id: str, measurement_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(measurements_t).where(
            measurements_t.c.id == measurement_id, measurements_t.c.user_id == user_id)).rowcount)


# ── aggregates and lookup ────────────────────────────────────────────────────

def _analogs_of(user_id: str, item_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """item_id → brief cards of its analogs (what could replace it)."""
    found: Dict[int, List[Dict[str, Any]]] = {i: [] for i in item_ids}
    if not found:
        return found
    with get_engine().connect() as c:
        pairs = c.execute(select(analogs_t.c.item_id, analogs_t.c.analog_item_id)
                          .where(analogs_t.c.user_id == user_id, analogs_t.c.item_id.in_(found))
                          .order_by(analogs_t.c.analog_item_id)).all()
        wanted = {p.analog_item_id for p in pairs}
        rows = [_row(r) for r in c.execute(select(items_t).where(items_t.c.user_id == user_id,
                                                                 items_t.c.id.in_(wanted)))] if wanted else []
        by_id = {i["id"]: i for i in _with_links(c, user_id, rows)}
    for pair in pairs:
        analog = by_id.get(pair.analog_item_id)
        if analog:
            found[pair.item_id].append({"id": analog["id"], "name": analog["name"], "state": analog["state"],
                                        "price": price_of(analog)})
    return found


def _counted(values: Iterable[str]) -> List[tuple]:
    """(first spelling, count), case-insensitive, most frequent first."""
    names: Dict[str, str] = {}
    counts: Dict[str, int] = {}
    for value in values:
        key = _fold(value)
        names.setdefault(key, value)
        counts[key] = counts.get(key, 0) + 1
    return [(names[k], n) for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def summary(user_id: str) -> Dict[str, Any]:
    """Everything the overview screen shows. The archive is only counted (`archived`), never summed."""
    items = list_items(user_id)
    owned = [i for i in items if i["state"] == "owned"]
    wishlist = sorted((i for i in items if i["state"] == "wishlist"),
                      key=lambda i: (i["priority"] or PRIORITY_MAX + 1, -i["id"]))
    by_type = []
    for code, label in ITEM_TYPES.items():
        of_type = [i for i in owned if i["type"] == code]
        by_type.append({
            "type": code, "label": label,
            "have": sum(1 for i in of_type if i["availability"] != "out"),
            "wishlist": sum(1 for i in wishlist if i["type"] == code),
            "cost": sum((i["purchase_price"] for i in of_type if i["purchase_price"] is not None), Decimal(0)),
        })
    out = [i for i in owned if i["availability"] == "out"]
    running_low = [i for i in owned if i["availability"] == "running_low"]
    analogs = _analogs_of(user_id, [i["id"] for i in out + running_low])
    for item in out + running_low:
        item["analogs"] = analogs[item["id"]]
    paid = [i["purchase_price"] for i in owned if i["purchase_price"] is not None]
    wanted_prices = [price_of(i) for i in wishlist]
    with get_engine().connect() as c:
        archived = c.execute(select(func.count()).select_from(items_t).where(
            items_t.c.user_id == user_id, items_t.c.state == "archived")).scalar_one()
    return {
        "total": len(items),
        "archived": archived,
        "owned": {
            "count": len(owned), "cost": sum(paid, Decimal(0)), "priced": len(paid),
            # an owned item without a condition counts as in use
            **{code: sum(1 for i in owned if (i["condition"] or "in_use") == code) for code in ITEM_CONDITIONS},
        },
        "wishlist": {
            "count": len(wishlist),
            "cost": sum((p for p in wanted_prices if p is not None), Decimal(0)),
            "unpriced": sum(1 for p in wanted_prices if p is None),
            "top_priority": sum(1 for i in wishlist if i["priority"] == PRIORITY_MIN),
        },
        "by_type": by_type,
        "palette": [{"color": name, "count": n} for name, n in _counted(i["color"] for i in owned if i["color"])],
        "cat_risk": [{"tag": name, "count": n} for name, n in _counted(t for i in owned for t in i["cat_risk"])],
        "missing": {"out": out, "running_low": running_low, "wishlist": wishlist},
    }


def look_cost(user_id: str, item_ids: List[int]) -> Dict[str, Any]:
    """Price of a chosen set. `total` is paid purchase prices; for items without one the cheapest shop
    link goes to `from_links` (kept apart: it is an estimate); the rest are listed in `unpriced`."""
    ids = list(dict.fromkeys(item_ids))
    if not ids or len(ids) > 100:
        raise ValueError("pick 1 to 100 items")
    with get_engine().connect() as c:
        prices = dict(c.execute(select(items_t.c.id, items_t.c.purchase_price)
                                .where(items_t.c.user_id == user_id, items_t.c.id.in_(ids))).all())
        if len(prices) != len(ids):
            raise NotFound("item")
        cheapest = dict(c.execute(select(links_t.c.item_id, func.min(links_t.c.price))
                                  .where(links_t.c.user_id == user_id, links_t.c.item_id.in_(ids))
                                  .group_by(links_t.c.item_id)).all())
    total, from_links, unpriced = Decimal(0), Decimal(0), []
    for item_id in ids:
        if prices[item_id] is not None:
            total += prices[item_id]
        elif cheapest.get(item_id) is not None:
            from_links += cheapest[item_id]
        else:
            unpriced.append(item_id)
    return {"count": len(ids), "total": total, "from_links": from_links, "unpriced": unpriced}


def _fold(value: str) -> str:
    return value.casefold().replace("ё", "е")


def lookup(user_id: str, query: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Deterministic search over name, brand, type and notes; every word of the query must be found.
    Case and ё/е are ignored, LIKE wildcards in the query are literal. The archive is included."""
    words = _fold(query or "").split()[:8]
    if not words:
        return []
    clauses, params = [], {"u": user_id, "l": max(1, min(int(limit), 200))}
    haystack = "translate(lower(concat_ws(' ', name, brand, notes)), 'ё', 'е')"
    for n, word in enumerate(words):
        params[f"w{n}"] = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params[f"t{n}"] = [code for code, label in ITEM_TYPES.items()
                           if len(word) >= 3 and (_fold(label).startswith(word) or code.startswith(word))]
        clauses.append(f"({haystack} LIKE :w{n} OR type = ANY(CAST(:t{n} AS text[])))")
    sql = text(f"SELECT * FROM obraz_items WHERE user_id = :u AND {' AND '.join(clauses)} ORDER BY id DESC LIMIT :l")
    with get_engine().connect() as c:
        return [_row(r) for r in c.execute(sql, params)]
