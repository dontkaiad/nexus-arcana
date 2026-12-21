"""core/repos/pg_obraz_repo.py — storage of the wardrobe / care domain (Atelier).

Sync SQLAlchemy Core like pg_cats_repo; async callers wrap calls in asyncio.to_thread.
Every function takes the owner `user_id` first and never reads or links another owner's rows.
Raises ValueError on bad input and NotFound when a referenced row is not the owner's. No LLM here.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.db import get_engine
from core.obraz_colors import category_of
from core.repos.obraz_tables import (
    CURRENCIES,
    COLOR_CATEGORIES, ITEM_AVAILABILITY, ITEM_CONDITIONS, PALETTE_TYPES, ITEM_STATES, ITEM_TYPES, MEASURE_UNITS, PRIORITY_MAX, PRIORITY_MIN,
    PLACES, PROFILE_SECTIONS, SEASONS, TRUST_LEVELS, VERDICTS, DATE_PRECISION, ITEM_ROLES, SCHEDULE_KINDS, SERVICE_KINDS,
    SERVICE_STATUSES,
    body_measurements as measurements_t,
    obraz_guides as guides_t,
    obraz_item_analogs as analogs_t,
    obraz_item_links as links_t,
    obraz_items as items_t,
    obraz_look_items as look_items_t,
    obraz_looks as looks_t,
    obraz_measure_types as types_t,
    obraz_profile as profile_t,
    obraz_rates as rates_t,
    obraz_routines as routines_t,
    obraz_services as services_t,
    obraz_target_links as target_links_t,
    obraz_targets as targets_t,
)


class NotFound(Exception):
    """The row does not exist or belongs to someone else."""


_LINE_LIMITS = {"name": 200, "brand": 120, "color": 80, "photo_public_id": 255, "volume": 60, "usage_frequency": 120,
                "size": 60, "material": 200, "sale_where": 120}
_BLOCK_LIMITS = {"wear_notes": 2000, "care_notes": 2000, "why_this": 2000, "usage_notes": 2000, "notes": 4000,
                 "composition": 8000, "replace_when": 1000}
_ATTRS_MAX = 50_000
_PRICE_MAX = Decimal("9999999999")


def _row(r) -> Dict[str, Any]:
    return dict(r._mapping)


@contextmanager
def _tx(conn=None):
    """The caller's transaction when there is one (import commits a fragment and its status together)."""
    if conn is not None:
        yield conn
    else:
        with get_engine().begin() as c:
            yield c


def _attrs(value: Any) -> Dict[str, Any]:
    """Whatever has no column: a JSON object."""
    value = value or {}
    if not isinstance(value, dict) or len(json.dumps(value, ensure_ascii=False, default=str)) > _ATTRS_MAX:
        raise ValueError("bad attrs")
    return value


def _number(value: Any, high: int, error: str) -> Optional[int]:
    if value is None:
        return None
    if not 1 <= int(value) <= high:
        raise ValueError(error)
    return int(value)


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

_CURRENCY_SIGNS = {"₽": "RUB", "€": "EUR", "$": "USD"}
HOME_CURRENCY = CURRENCIES[0]


def _currency(value: Any) -> str:
    """A code or a sign; nothing means rubles."""
    text_value = str(value or HOME_CURRENCY).strip()
    return _choice(_CURRENCY_SIGNS.get(text_value, text_value.upper()), CURRENCIES, "currency")


def home_today() -> date:
    """Today in Moscow, for callers that do not know the owner's timezone."""
    return datetime.now(timezone(timedelta(hours=3))).date()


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
        elif key == "role":
            out[key] = _choice(value, ITEM_ROLES, "role", optional=True)
        elif key == "color_category":
            out[key] = _choice(value, COLOR_CATEGORIES, "color category", optional=True)
        elif key == "availability":
            out[key] = _choice(value, ITEM_AVAILABILITY, "availability", optional=True)
        elif key == "seasons":
            out[key] = _list(value, len(SEASONS), 20)
            if any(s not in SEASONS for s in out[key]):
                raise ValueError("bad season")
        elif key == "places":
            out[key] = _list(value, len(PLACES), 20)
            if any(p not in PLACES for p in out[key]):
                raise ValueError("bad place")
        elif key == "cat_risk":
            out[key] = _list(value, 20, 40)
        elif key == "priority":
            if value is not None and not PRIORITY_MIN <= int(value) <= PRIORITY_MAX:
                raise ValueError("bad priority")
            out[key] = value
        elif key in ("purchase_price", "sale_price"):
            out[key] = _price(value)
        elif key in ("currency", "sale_currency"):
            out[key] = _currency(value)
        elif key in ("purchased_on", "opened_on", "expires_on", "source_id"):
            out[key] = value
        elif key == "areas":
            out[key] = _list(value, 20, 40)
        elif key == "uses_per_pack":
            out[key] = _number(value, 10_000, "bad uses per pack")
        elif key == "routine_order":
            out[key] = _number(value, 999, "bad routine order")
        elif key == "purchase_no":
            out[key] = _number(value, 100_000, "bad purchase number")
        elif key == "attrs":
            out[key] = _attrs(value)
        elif key == "trust":
            out[key] = _choice(value, TRUST_LEVELS, "trust")
        else:
            raise ValueError(f"unknown field {key}")
    if "name" in out and not out["name"]:
        raise ValueError("name is empty")
    return out


def _check_purchase_no(conn, user_id: str, number: int, state: str, item_id: Optional[int] = None) -> None:
    """A number is given to a wishlist item and is the owner's only one; it stays after the item is bought."""
    q = select(items_t.c.id, items_t.c.state, items_t.c.purchase_no).where(items_t.c.user_id == user_id)
    own = conn.execute(q.where(items_t.c.id == item_id)).first() if item_id else None
    if own is not None and own.purchase_no == number:
        return
    if state != "wishlist":
        raise ValueError("purchase number is for the wishlist")
    taken = conn.execute(q.where(items_t.c.purchase_no == number)).first()
    if taken is not None and taken.id != item_id:
        raise ValueError("purchase number is taken")


def create_item(user_id: str, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    vals = _item_values({"name": None, "type": None, **values})
    vals.setdefault("state", "owned")
    if vals["state"] == "owned":
        vals.setdefault("condition", "in_use")
    if not vals.get("color_category") and vals.get("color"):
        vals["color_category"] = category_of(vals["color"])
    with _tx(conn) as c:
        if vals.get("purchase_no") is not None:
            _check_purchase_no(c, user_id, vals["purchase_no"], vals["state"])
        return _row(c.execute(insert(items_t).values(user_id=user_id, **vals).returning(items_t)).one())


def get_item(user_id: str, item_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
    return _row(r) if r else None


def list_items(user_id: str, *, type: Optional[str] = None, state: Optional[str] = None,
               condition: Optional[str] = None, availability: Optional[str] = None) -> List[Dict[str, Any]]:
    """Without `state` the archive and the rejected candidates are hidden. Newest first, with shop `links`."""
    q = select(items_t).where(items_t.c.user_id == user_id)
    q = (q.where(items_t.c.state == _choice(state, ITEM_STATES, "state")) if state
         else q.where(items_t.c.state.not_in(("archived", "rejected"))))
    if type:
        q = q.where(items_t.c.type == _choice(type, ITEM_TYPES, "type"))
    if condition:
        q = q.where(items_t.c.condition == _choice(condition, ITEM_CONDITIONS, "condition"))
    if availability:
        q = q.where(items_t.c.availability == _choice(availability, ITEM_AVAILABILITY, "availability"))
    with get_engine().connect() as c:
        return _with_links(c, user_id, [_row(r) for r in c.execute(q.order_by(items_t.c.id.desc()))])


def current_rates(conn=None) -> Dict[str, tuple]:
    """{currency: (rubles per unit, date of the rate)}: the newest one kept for each."""
    q = (select(rates_t.c.currency, rates_t.c.rate, rates_t.c.on_date)
         .distinct(rates_t.c.currency).order_by(rates_t.c.currency, rates_t.c.on_date.desc()))
    with (get_engine().connect() if conn is None else _tx(conn)) as c:
        return {r.currency: (r.rate, r.on_date) for r in c.execute(q)}


def save_rates(on_date: date, rates: Dict[str, Decimal]) -> None:
    with get_engine().begin() as c:
        for currency, rate in rates.items():
            stmt = pg_insert(rates_t).values(currency=currency, on_date=on_date, rate=rate)
            c.execute(stmt.on_conflict_do_update(index_elements=[rates_t.c.currency, rates_t.c.on_date],
                                                 set_={"rate": rate, "fetched_at": func.now()}))


def items_awaiting_rate(user_id: Optional[str] = None, item_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Bought things priced in a foreign currency whose purchase-day rate is not fixed yet."""
    q = select(items_t.c.id, items_t.c.currency, items_t.c.purchased_on).where(
        items_t.c.state.in_(("owned", "archived")), items_t.c.currency != HOME_CURRENCY,
        items_t.c.purchase_price.is_not(None), items_t.c.purchase_rate.is_(None))
    if user_id is not None:
        q = q.where(items_t.c.user_id == user_id)
    if item_id is not None:
        q = q.where(items_t.c.id == item_id)
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(q.order_by(items_t.c.id))]


def fix_rate(item_id: int, rate: Decimal, rate_date: date) -> None:
    with get_engine().begin() as c:
        c.execute(update(items_t).where(items_t.c.id == item_id)
                  .values(purchase_rate=rate, purchase_rate_date=rate_date))


def _money(price: Optional[Decimal], currency: Optional[str], rate: Optional[Decimal],
           rate_date: Optional[date]) -> Dict[str, Any]:
    """A price as it is and in rubles; `rub` is None when there is no rate to convert with."""
    currency = (currency or HOME_CURRENCY) if price is not None else None
    if price is None or currency == HOME_CURRENCY:
        return {"price": price, "currency": currency, "rub": price, "rate_date": None}
    rub = None if rate is None else (price * rate).quantize(Decimal("1"))
    return {"price": price, "currency": currency, "rub": rub, "rate_date": None if rate is None else rate_date}


def cost_of(item: Dict[str, Any], rates: Dict[str, tuple]) -> Dict[str, Any]:
    """What an item costs: the paid price at the rate of the purchase day, else the cheapest shop link that was
    not rejected at today's rate. Links are compared in rubles; without a rate, rubles come first."""
    if item.get("purchase_price") is not None:
        currency = item.get("currency") or HOME_CURRENCY
        rate, rate_date = rates.get(currency, (None, None))
        if item.get("purchase_rate") is not None and item.get("state") != "wishlist":
            rate, rate_date = item["purchase_rate"], item.get("purchase_rate_date")
        return _money(item["purchase_price"], currency, rate, rate_date)
    offers = [_money(link["price"], link.get("currency"), *rates.get(link.get("currency"), (None, None)))
              for link in item.get("links") or []
              if link["price"] is not None and link.get("verdict") != "rejected"]
    if not offers:
        return _money(None, None, None, None)
    converted = [o for o in offers if o["rub"] is not None]
    if converted:
        return min(converted, key=lambda o: o["rub"])
    return min(offers, key=lambda o: (CURRENCIES.index(o["currency"]), o["price"]))


def price_of(item: Dict[str, Any]) -> Optional[Decimal]:
    return cost_of(item, {})["price"]


def _totals(costs: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Costs → the sum in rubles, whether any of it was converted, and what had no rate, by currency."""
    total, approx, other = Decimal(0), False, {}
    for cost in costs:
        if cost["price"] is None:
            continue
        if cost["rub"] is None:
            other[cost["currency"]] = other.get(cost["currency"], Decimal(0)) + cost["price"]
        else:
            total += cost["rub"]
            approx = approx or cost["currency"] != HOME_CURRENCY
    return {"cost": total, "approx": approx, "cost_other": other}


def _with_links(conn, user_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Adds the shop `links` (each with its ruble value) and the `cost` of every item."""
    by_item: Dict[int, List[Dict[str, Any]]] = {i["id"]: [] for i in items}
    if not by_item:
        return items
    rates = current_rates(conn)
    q = select(links_t).where(links_t.c.user_id == user_id, links_t.c.item_id.in_(by_item)).order_by(links_t.c.id)
    for r in conn.execute(q):
        link = _row(r)
        money = _money(link["price"], link["currency"], *rates.get(link["currency"], (None, None)))
        by_item[r.item_id].append({**link, "rub": money["rub"], "rate_date": money["rate_date"]})
    for item in items:
        item["links"] = by_item[item["id"]]
        item["cost"] = cost_of(item, rates)
    return items


def update_item(user_id: str, item_id: int, values: Dict[str, Any], conn=None,
                today: Optional[date] = None) -> Optional[Dict[str, Any]]:
    """Marking a wishlist item as owned dates the purchase `today` unless a date is given. The fixed rate is
    dropped when what it was taken for changes: the currency, the purchase day or the thing being bought at all."""
    vals = _item_values(values)
    if not vals:
        raise ValueError("nothing to change")
    if vals.get("state") == "owned" and "condition" not in vals:
        vals["condition"] = func.coalesce(items_t.c.condition, "in_use")     # bought from the wishlist
    with _tx(conn) as c:
        current = c.execute(select(items_t.c.state, items_t.c.currency, items_t.c.purchased_on, items_t.c.color,
                                   items_t.c.color_category)
                            .where(items_t.c.id == item_id, items_t.c.user_id == user_id).with_for_update()).first()
        if current is None:
            return None
        if "color" in vals or "color_category" in vals:
            # an empty category follows the colour text; a picked one is never changed by the text
            text_now = vals.get("color", current.color)
            if not vals.get("color_category", current.color_category) and text_now:
                vals["color_category"] = category_of(text_now)
        bought = current.state == "wishlist" and vals.get("state") == "owned"
        if bought and not vals.get("purchased_on", current.purchased_on):
            vals["purchased_on"] = today or home_today()
        if (vals.get("currency", current.currency) != current.currency
                or str(vals.get("purchased_on", current.purchased_on)) != str(current.purchased_on)
                or vals.get("state") in ("wishlist", "rejected")):
            vals.update(purchase_rate=None, purchase_rate_date=None)
        if vals.get("purchase_no") is not None:
            _check_purchase_no(c, user_id, vals["purchase_no"], vals.get("state", current.state), item_id)
        r = c.execute(update(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                      .values(**vals, updated_at=func.now()).returning(items_t)).first()
    return _row(r) if r else None


def delete_item(user_id: str, item_id: int, conn=None) -> bool:
    with _tx(conn) as c:
        gone = c.execute(select(items_t.c.name, items_t.c.purchase_no)
                         .where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
        if gone is None:
            return False
        # outfit formulas keep the name of what they were built with
        bound = look_items_t.c.item_id == item_id
        if gone.purchase_no is not None:
            bound = bound | (look_items_t.c.purchase_no == gone.purchase_no)
        c.execute(update(look_items_t).where(look_items_t.c.user_id == user_id, bound, look_items_t.c.free_text.is_(None))
                  .values(free_text=gone.name, updated_at=func.now()))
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
        _with_links(c, user_id, [item])
        rates = current_rates(c)
        pair_columns = [analogs_t.c[name].label(f"pair_{name}") for name in _PAIR_FIELDS]
        for key, mine, other in (("analogs", analogs_t.c.item_id, analogs_t.c.analog_item_id),
                                 ("analog_of", analogs_t.c.analog_item_id, analogs_t.c.item_id)):
            rows = [_row(r) for r in c.execute(
                select(items_t, *pair_columns).join(analogs_t, items_t.c.id == other)
                .where(mine == item_id, analogs_t.c.user_id == user_id, items_t.c.user_id == user_id)
                .order_by(items_t.c.id))]
            for row in rows:
                pair = {name: row.pop(f"pair_{name}") for name in _PAIR_FIELDS}
                money = _money(pair["price"], pair["currency"], *rates.get(pair["currency"], (None, None)))
                row["pair"] = {**pair, "rub": money["rub"], "rate_date": money["rate_date"]}
            item[key] = _with_links(c, user_id, rows)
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
        elif key == "currency":
            out[key] = _currency(value)
        elif key in ("checked_on", "promo_until", "source_id"):
            out[key] = value
        elif key == "verdict":
            out[key] = _choice(value, VERDICTS, "verdict")
        elif key == "verdict_reason":
            out[key] = _block(value, 1000)
        elif key == "trust":
            out[key] = _choice(value, TRUST_LEVELS, "trust")
        else:
            raise ValueError(f"unknown field {key}")
    return out


def add_link(user_id: str, item_id: int, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    vals = _link_values({"url": None, **values})
    with _tx(conn) as c:
        _own_item(c, user_id, item_id)
        return _row(c.execute(insert(links_t).values(user_id=user_id, item_id=item_id, **vals).returning(links_t)).one())


def links_of(user_id: str, item_ids: Iterable[int]) -> Dict[int, List[Dict[str, Any]]]:
    """Shop links of the given things, oldest first: item id → rows."""
    ids = list(dict.fromkeys(int(i) for i in item_ids))
    out: Dict[int, List[Dict[str, Any]]] = {i: [] for i in ids}
    if not ids:
        return out
    with get_engine().connect() as c:
        for r in c.execute(select(links_t).where(links_t.c.user_id == user_id, links_t.c.item_id.in_(ids))
                           .order_by(links_t.c.id)):
            out[r.item_id].append(_row(r))
    return out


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


_PAIR_FIELDS = ("verdict", "verdict_reason", "price", "currency", "price_date", "shop")


def _pair_values(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "verdict":
            out[key] = _choice(value, VERDICTS, "verdict")
        elif key == "verdict_reason":
            out[key] = _block(value, 1000)
        elif key == "price":
            out[key] = _price(value)
        elif key == "currency":
            out[key] = _currency(value)
        elif key == "price_date":
            out[key] = value
        elif key == "shop":
            out[key] = _line(value, 120)
        else:
            raise ValueError(f"unknown field {key}")
    return out


def add_analog(user_id: str, item_id: int, analog_item_id: int, values: Optional[Dict[str, Any]] = None,
               conn=None) -> None:
    """Links two items; `values` (verdict, price …) change only the fields that were passed."""
    if item_id == analog_item_id:
        raise ValueError("item cannot be its own analog")
    vals = _pair_values(values or {})
    with _tx(conn) as c:
        _own_item(c, user_id, item_id)
        _own_item(c, user_id, analog_item_id)
        stmt = pg_insert(analogs_t).values(user_id=user_id, item_id=item_id, analog_item_id=analog_item_id, **vals)
        key = [analogs_t.c.item_id, analogs_t.c.analog_item_id]
        c.execute(stmt.on_conflict_do_update(index_elements=key, set_={**vals, "updated_at": func.now()})
                  if vals else stmt.on_conflict_do_nothing())


def remove_analog(user_id: str, item_id: int, analog_item_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(analogs_t).where(
            analogs_t.c.user_id == user_id, analogs_t.c.item_id == item_id,
            analogs_t.c.analog_item_id == analog_item_id)).rowcount)


# ── routines ─────────────────────────────────────────────────────────────────

def _steps(value: Any) -> List[Dict[str, Any]]:
    """Strings or {order, text, item_id?} → ordered objects. Order matters and a step may repeat."""
    steps = []
    for position, raw in enumerate(value or [], start=1):
        if isinstance(raw, str):
            raw = {"text": raw}
            if not raw["text"].strip():
                continue
        if not isinstance(raw, dict) or set(raw) - {"order", "text", "item_id"}:
            raise ValueError("bad step")
        words = _line(raw.get("text"), 300)
        if not words:
            raise ValueError("empty step")
        step = {"order": _number(raw.get("order"), 999, "bad step") or position, "text": words}
        if raw.get("item_id") is not None:
            step["item_id"] = int(raw["item_id"])
        steps.append(step)
    if len(steps) > 40:
        raise ValueError("too many steps")
    return sorted(steps, key=lambda s: s["order"])


def _routine_values(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "name":
            out[key] = _line(value, 200)
            if not out[key]:
                raise ValueError("name is empty")
        elif key == "steps":
            out["step_list"] = _steps(value)
            out["steps"] = [s["text"] for s in out["step_list"]]
        elif key == "periodicity":
            out[key] = _line(value, 120)
        elif key == "notes":
            out[key] = _block(value, 4000)
        elif key == "schedule_kind":
            out[key] = _choice(value, SCHEDULE_KINDS, "schedule", optional=True)
        elif key == "every_n_days":
            out[key] = _number(value, 3650, "bad schedule")
        elif key == "condition":
            out[key] = _block(value, 500)
        elif key == "attrs":
            out[key] = _attrs(value)
        elif key == "trust":
            out[key] = _choice(value, TRUST_LEVELS, "trust")
        elif key == "source_id":
            out[key] = value
        else:
            raise ValueError(f"unknown field {key}")
    return out


def routine_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """`steps` are the objects. The text column wins if the previous code version changed it."""
    view = dict(row)
    structured = view.pop("step_list", None) or []
    if [s["text"] for s in structured] != view["steps"]:
        structured = [{"order": n, "text": t} for n, t in enumerate(view["steps"], start=1)]
    view["steps"] = structured
    return view


def _own_steps(conn, user_id: str, values: Dict[str, Any]) -> None:
    for step in values.get("step_list") or []:
        if "item_id" in step:
            _own_item(conn, user_id, step["item_id"])


def list_routines(user_id: str) -> List[Dict[str, Any]]:
    """Each routine carries `items`: id and name of what its steps use."""
    with get_engine().connect() as c:
        rows = [routine_view(_row(r)) for r in c.execute(
            select(routines_t).where(routines_t.c.user_id == user_id).order_by(routines_t.c.id))]
        names = dict(c.execute(select(items_t.c.id, items_t.c.name).where(items_t.c.user_id == user_id)).all())
    for row in rows:
        used = dict.fromkeys(s["item_id"] for s in row["steps"] if s.get("item_id") in names)
        row["items"] = [{"id": i, "name": names[i]} for i in used]
    return rows


def create_routine(user_id: str, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    vals = _routine_values({"name": None, **values})
    with _tx(conn) as c:
        _own_steps(c, user_id, vals)
        return routine_view(_row(c.execute(insert(routines_t).values(user_id=user_id, **vals)
                                           .returning(routines_t)).one()))


def update_routine(user_id: str, routine_id: int, values: Dict[str, Any], conn=None) -> Optional[Dict[str, Any]]:
    vals = _routine_values(values)
    if not vals:
        raise ValueError("nothing to change")
    with _tx(conn) as c:
        _own_steps(c, user_id, vals)
        r = c.execute(update(routines_t).where(routines_t.c.id == routine_id, routines_t.c.user_id == user_id)
                      .values(**vals, updated_at=func.now()).returning(routines_t)).first()
    return routine_view(_row(r)) if r else None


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


def put_profile_section(user_id: str, section: str, content: str = "", entries: Optional[List[str]] = None, *,
                        attrs: Optional[Dict[str, Any]] = None, trust: Optional[str] = None) -> Dict[str, Any]:
    """Replaces the text and the list of a section; attrs and trust change only when passed."""
    _choice(section, PROFILE_SECTIONS, "section")
    vals = {"content": _block(content, 4000) or "", "entries": _list(entries, 100, 300)}
    if attrs is not None:
        vals["attrs"] = _attrs(attrs)
    if trust is not None:
        vals["trust"] = _choice(trust, TRUST_LEVELS, "trust")
    stmt = pg_insert(profile_t).values(user_id=user_id, section=section, **vals)
    stmt = stmt.on_conflict_do_update(constraint="uq_obraz_profile_section", set_={**vals, "updated_at": func.now()})
    with get_engine().begin() as c:
        return _row(c.execute(stmt.returning(profile_t)).one())


def merge_attrs(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """Adds without overwriting: a differing value is kept under a numbered key."""
    merged = dict(old)
    for key, value in new.items():
        name, n = key, 2
        while name in merged and merged[name] != value:
            name, n = f"{key} ({n})", n + 1
        merged[name] = value
    return merged


def extend_profile_section(user_id: str, section: str, content: str = "", entries: Optional[List[str]] = None, *,
                           attrs: Optional[Dict[str, Any]] = None, trust: str = "needs_check",
                           source_id: Optional[int] = None, conn=None) -> Dict[str, Any]:
    """Adds to a section without removing anything: text goes after the existing one, new list entries are
    appended, and the least reliable trust of the two stays."""
    _choice(section, PROFILE_SECTIONS, "section")
    _choice(trust, TRUST_LEVELS, "trust")
    with _tx(conn) as c:
        row = c.execute(select(profile_t).where(profile_t.c.user_id == user_id, profile_t.c.section == section)
                        .with_for_update()).first()
        old = _row(row) if row else {"content": "", "entries": [], "attrs": {}, "trust": "stated", "source_id": None}
        added = (content or "").strip()
        merged = old["content"] if added in old["content"] else "\n\n".join(p for p in (old["content"], added) if p)
        vals = {
            "content": _block(merged, 4000) or "",
            "entries": _list([*old["entries"], *(entries or [])], 100, 300),
            "attrs": _attrs(merge_attrs(old["attrs"], attrs or {})),
            "trust": max(old["trust"], trust, key=TRUST_LEVELS.index) if row else trust,
            "source_id": source_id or old["source_id"],
        }
        stmt = pg_insert(profile_t).values(user_id=user_id, section=section, **vals)
        stmt = stmt.on_conflict_do_update(constraint="uq_obraz_profile_section", set_={**vals, "updated_at": func.now()})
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


def add_measure_type(user_id: str, name: str, unit: str, conn=None) -> Dict[str, Any]:
    """The owner's own type. A name already in the dictionary (any case) is refused: one name, one unit."""
    name = _line(name, 40)
    if not name:
        raise ValueError("name is empty")
    if unit not in MEASURE_UNITS:
        raise ValueError("unknown unit")
    with _tx(conn) as c:
        known = c.execute(_visible_types(user_id)).all()
        if any(_fold(r.name) == _fold(name) for r in known):
            raise ValueError("type already exists")
        position = max((r.position for r in known), default=0) + 10
        row = c.execute(insert(types_t).values(user_id=user_id, name=name, unit=unit, position=position)
                        .returning(types_t)).one()
        return _type_view(row)


def import_measurement(user_id: str, name: str, measured_on: date, value: Any, *, unit: Optional[str] = None,
                       note: Optional[str] = None, date_precision: str = "exact", trust: str, source_id: int,
                       conn) -> int:
    """A measurement from a document. Unlike add_measurement it never replaces a recorded value."""
    wanted = _fold(" ".join(name.split()))
    kind = next((r for r in conn.execute(_visible_types(user_id)) if _fold(r.name) == wanted), None)
    if kind is None:
        if not unit:
            raise ValueError("unknown measure type: add a unit to create it")
        kind_id, kind_unit = add_measure_type(user_id, name, unit, conn=conn)["id"], unit
    else:
        kind_id, kind_unit = kind.id, kind.unit
        if unit and unit != kind_unit:
            raise ValueError(f"unit differs from the dictionary ({kind_unit})")
    number = _measure_value(value, kind_unit)
    m = measurements_t
    old = conn.execute(select(m.c.id, m.c.value).where(m.c.user_id == user_id, m.c.type_id == kind_id,
                                                       m.c.measured_on == measured_on)).first()
    if old:
        if old.value != number:
            raise ValueError("another value is already recorded for this date")
        return old.id
    return conn.execute(insert(m).values(
        user_id=user_id, type_id=kind_id, measured_on=measured_on, value=number, note=_line(note, 300),
        date_precision=_choice(date_precision, DATE_PRECISION, "date precision"),
        trust=_choice(trust, TRUST_LEVELS, "trust"), source_id=source_id).returning(m.c.id)).scalar_one()


def _measure_value(value: Any, unit: str) -> Decimal:
    low, high, step = MEASURE_UNITS[unit]
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0 or not low <= number <= high:
        raise ValueError("value out of range")
    if number != number.quantize(Decimal("0.01")) or (step and number % Decimal(step)):
        raise ValueError("bad value step")
    return number


def add_measurement(user_id: str, type_id: int, measured_on: date, value: Any, *,
                    note: Optional[str] = None, date_precision: str = "exact") -> Dict[str, Any]:
    """A second entry for the same day and type replaces the first one."""
    with get_engine().begin() as c:
        kind = c.execute(_visible_types(user_id).where(types_t.c.id == type_id)).first()
        if kind is None:
            raise NotFound("measure type")
        vals = {"value": _measure_value(value, kind.unit), "note": _line(note, 300),
                "date_precision": _choice(date_precision, DATE_PRECISION, "date precision")}
        stmt = pg_insert(measurements_t).values(user_id=user_id, type_id=type_id, measured_on=measured_on, **vals)
        stmt = stmt.on_conflict_do_update(constraint="uq_body_measurements_type_day",
                                          set_={**vals, "updated_at": func.now()})
        row = c.execute(stmt.returning(measurements_t.c.id)).one()
    return next(m for m in list_measurements(user_id, type_id) if m["id"] == row.id)


def list_measurements(user_id: str, type_id: Optional[int] = None, limit: int = 2000) -> List[Dict[str, Any]]:
    """Newest first; every row carries the name and unit of its type."""
    m = measurements_t
    q = (select(m.c.id, m.c.type_id, types_t.c.name, types_t.c.unit, m.c.measured_on, m.c.value, m.c.note,
                m.c.date_precision)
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


# ── outfit formulas (looks) ──────────────────────────────────────────────────

def look_values(values: Dict[str, Any]) -> Dict[str, Any]:
    title = _line(values.get("title"), 200)
    if not title:
        raise ValueError("name is empty")
    seasons = _list(values.get("seasons"), len(SEASONS), 20)
    if any(s not in SEASONS for s in seasons):
        raise ValueError("bad season")
    return {
        "title": title, "seasons": seasons,
        "scenario": _block(values.get("scenario"), 1000), "weather": _line(values.get("weather"), 200),
        "notes": _block(values.get("notes"), 8000), "attrs": _attrs(values.get("attrs")),
        "trust": _choice(values.get("trust") or "stated", TRUST_LEVELS, "trust"), "source_id": values.get("source_id"),
    }


def set_look_entries(conn, user_id: str, look_id: int, entries: List[Dict[str, Any]]) -> None:
    """`entries`: {item_id?, purchase_no?, free_text?} in the order of the formula."""
    if len(entries) > 60:
        raise ValueError("too many list entries")
    conn.execute(delete(look_items_t).where(look_items_t.c.look_id == look_id, look_items_t.c.user_id == user_id))
    for position, entry in enumerate(entries, start=1):
        item_id = entry.get("item_id")
        number = _number(entry.get("purchase_no"), 100_000, "bad purchase number")
        free_text = _line(entry.get("free_text"), 300)
        if item_id is None and number is None and free_text is None:
            raise ValueError("empty entry in the formula")
        if item_id is not None:
            _own_item(conn, user_id, item_id)
        conn.execute(insert(look_items_t).values(user_id=user_id, look_id=look_id, item_id=item_id,
                                                 purchase_no=number, free_text=free_text, position=position))


def create_look(user_id: str, values: Dict[str, Any], entries: List[Dict[str, Any]], conn=None) -> Dict[str, Any]:
    vals = look_values(values)
    with _tx(conn) as c:
        look = _row(c.execute(insert(looks_t).values(user_id=user_id, **vals).returning(looks_t)).one())
        set_look_entries(c, user_id, look["id"], entries)
    return look


_LOOK_PATCHABLE = ("title", "scenario", "seasons", "weather", "notes")
_LOOK_OWNED = ("title", "entries")              # a change to these makes the look the owner's


def update_look(user_id: str, look_id: int, values: Dict[str, Any], conn=None, *,
                trust: str = "stated") -> Optional[Dict[str, Any]]:
    """Only the keys passed change. `entries` replaces the formula. A new title or formula takes the look off its
    source, so a later import does not take it back; `trust` is who made that change (an agent passes ai_generated)."""
    values = dict(values)
    entries = values.pop("entries", None)
    has_entries = entries is not None
    if (not values and not has_entries) or set(values) - set(_LOOK_PATCHABLE):
        raise ValueError("nothing to change")
    own = (looks_t.c.id == look_id, looks_t.c.user_id == user_id)
    with _tx(conn) as c:
        current = c.execute(select(looks_t).where(*own).with_for_update()).first()
        if current is None:
            return None
        checked = look_values({**current._mapping, **values})
        change = {k: checked[k] for k in values}
        if has_entries or "title" in values:
            change.update(source_id=None, trust=_choice(trust, TRUST_LEVELS, "trust"))
        if has_entries:
            set_look_entries(c, user_id, look_id, entries)
        return _row(c.execute(update(looks_t).where(*own).values(
            **change, updated_at=func.now()).returning(looks_t)).one())


def delete_look(user_id: str, look_id: int) -> bool:
    """The look and its formula go; things stay, and wears marked through it keep their days."""
    with get_engine().begin() as c:
        return bool(c.execute(delete(looks_t).where(looks_t.c.id == look_id, looks_t.c.user_id == user_id)).rowcount)


def list_looks(user_id: str) -> List[Dict[str, Any]]:
    """Formulas with their entries; an entry's `item` is found by item_id, else by purchase number, else None."""
    with get_engine().connect() as c:
        looks = [_row(r) for r in c.execute(select(looks_t).where(looks_t.c.user_id == user_id)
                                            .order_by(looks_t.c.title, looks_t.c.id))]
        entries = [_row(r) for r in c.execute(select(look_items_t).where(look_items_t.c.user_id == user_id)
                                              .order_by(look_items_t.c.look_id, look_items_t.c.position))]
        items = _with_links(c, user_id, [_row(r) for r in c.execute(select(items_t).where(items_t.c.user_id == user_id))])
    by_id = {i["id"]: i for i in items}
    by_number = {i["purchase_no"]: i for i in items if i["purchase_no"] is not None}
    by_look: Dict[int, List[Dict[str, Any]]] = {look["id"]: [] for look in looks}
    for entry in entries:
        item = by_id.get(entry["item_id"]) or by_number.get(entry["purchase_no"])
        by_look[entry["look_id"]].append({
            "position": entry["position"], "purchase_no": entry["purchase_no"], "free_text": entry["free_text"],
            "item": None if item is None else {
                "id": item["id"], "name": item["name"], "type": item["type"], "state": item["state"],
                "color": item["color"], "purchase_no": item["purchase_no"], "photo_public_id": item["photo_public_id"],
                **{k: item["cost"][k] for k in ("price", "currency", "rub")}},
        })
    for look in looks:
        look["entries"] = by_look[look["id"]]
    return looks


def guide_values(values: Dict[str, Any]) -> Dict[str, Any]:
    title = _line(values.get("title"), 200)
    if not title:
        raise ValueError("name is empty")
    body = _block(values.get("body_md"), 200_000)
    if not body:
        raise ValueError("guide text is empty")
    return {
        "title": title, "body_md": body, "tags": _list(values.get("tags"), 30, 60),
        "category": _line(values.get("category"), 80), "item_id": values.get("item_id"),
        "routine_id": values.get("routine_id"), "attrs": _attrs(values.get("attrs")),
        "trust": _choice(values.get("trust") or "stated", TRUST_LEVELS, "trust"), "source_id": values.get("source_id"),
    }


def create_guide(user_id: str, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    vals = guide_values(values)
    with _tx(conn) as c:
        return _row(c.execute(insert(guides_t).values(user_id=user_id, **vals).returning(guides_t)).one())


def list_guides(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        return [_row(r) for r in c.execute(select(guides_t).where(guides_t.c.user_id == user_id)
                                           .order_by(guides_t.c.title, guides_t.c.id))]


# ── wardrobe targets (the plan) and services ─────────────────────────────────
# Targets come from the import or are kept by the owner in the Atelier. A change by hand makes the target the
# owner's (no source, so no import outranks it); a removed one stays as a row with `removed_at`, so a reload of the
# import neither brings it back nor creates it again under its old name (see _commit_target in the import).

def target_key(category: Optional[str], spec: Optional[str]) -> str:
    """How the import recognises a target: name and spec, case, ё/е and spacing ignored."""
    return "\n".join(" ".join(_fold(part or "").split()) for part in (category, spec))


def target_values(values: Dict[str, Any]) -> Dict[str, Any]:
    category = _line(values.get("category"), 80)
    if not category:
        raise ValueError("name is empty")
    quantity = _number(values.get("target_qty"), 1000, "bad quantity")
    if quantity is None:
        raise ValueError("bad quantity")
    return {
        "category": category, "target_qty": quantity, "spec": _block(values.get("spec"), 500),
        "note": _block(values.get("note"), 1000), "type": _choice(values.get("type"), ITEM_TYPES, "type", optional=True),
        "attrs": _attrs(values.get("attrs")),
        "trust": _choice(values.get("trust") or "stated", TRUST_LEVELS, "trust"), "source_id": values.get("source_id"),
    }


def _target_change(values: Dict[str, Any]) -> Dict[str, Any]:
    """What the owner changes in a target: only the fields sent; a name cannot be emptied, a quantity is 1..1000."""
    out: Dict[str, Any] = {}
    if "category" in values:
        out["category"] = _line(values["category"], 80)
        if not out["category"]:
            raise ValueError("name is empty")
    if "spec" in values:
        out["spec"] = _block(values["spec"], 500)
    if "target_qty" in values:
        out["target_qty"] = _number(values["target_qty"], 1000, "bad quantity")
        if out["target_qty"] is None:
            raise ValueError("bad quantity")
    if "note" in values:
        out["note"] = _block(values["note"], 1000)
    if "type" in values:
        out["type"] = _choice(values["type"], ITEM_TYPES, "type", optional=True)
    if "links_note" in values:                  # lives in attrs; update_target merges it there
        out["links_note"] = _block(values["links_note"], 1000)
    if not out:
        raise ValueError("nothing to change")
    return out


def _check_target_free(conn, user_id: str, category: str, spec: Optional[str], target_id: Optional[int] = None) -> None:
    """Two live targets of one name and spec would be one plan point counted twice."""
    key = target_key(category, spec)
    rows = conn.execute(select(targets_t.c.id, targets_t.c.category, targets_t.c.spec).where(
        targets_t.c.user_id == user_id, targets_t.c.removed_at.is_(None)))
    if any(r.id != target_id and target_key(r.category, r.spec) == key for r in rows):
        raise ValueError("target exists")


def create_target(user_id: str, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    """`import_key` is set by the import only; a target made in the Atelier has none."""
    vals = {**target_values(values), "import_key": values.get("import_key")}
    with _tx(conn) as c:
        _check_target_free(c, user_id, vals["category"], vals["spec"])
        return _row(c.execute(insert(targets_t).values(user_id=user_id, **vals).returning(targets_t)).one())


def _frozen_key(row) -> Optional[str]:
    """The name the import knows an imported target by, kept from its first change by hand on."""
    if row.import_key is None and row.source_id is not None:
        return target_key(row.category, row.spec)
    return row.import_key


def update_target(user_id: str, target_id: int, values: Dict[str, Any], conn=None) -> Optional[Dict[str, Any]]:
    """The owner changes a target. From now on it is the owner's: no import changes it, and a rename does not make the
    import create the old name again. None when there is no such live target of the owner."""
    vals = _target_change(values)
    with _tx(conn) as c:
        row = c.execute(select(targets_t).where(targets_t.c.id == target_id, targets_t.c.user_id == user_id,
                                                targets_t.c.removed_at.is_(None))).first()
        if not row:
            return None
        if "category" in vals or "spec" in vals:
            _check_target_free(c, user_id, vals.get("category", row.category), vals.get("spec", row.spec), target_id)
        if "links_note" in vals:
            attrs = dict(row.attrs or {})
            note = vals.pop("links_note")
            if note:
                attrs["links_note"] = note
            else:
                attrs.pop("links_note", None)
            vals["attrs"] = attrs
        return _row(c.execute(update(targets_t).where(targets_t.c.id == target_id).values(
            **vals, import_key=_frozen_key(row), source_id=None, trust="stated", updated_at=func.now(),
        ).returning(targets_t)).one())


def remove_target(user_id: str, target_id: int) -> bool:
    """The owner removes a target from the plan. Its things stay where they are, only their counting towards it
    goes; the row stays as removed, so a reload of the import does not bring the target back."""
    with get_engine().begin() as c:
        row = c.execute(select(targets_t).where(targets_t.c.id == target_id, targets_t.c.user_id == user_id,
                                                targets_t.c.removed_at.is_(None))).first()
        if not row:
            return False
        c.execute(delete(target_links_t).where(target_links_t.c.user_id == user_id,
                                               target_links_t.c.target_id == target_id))
        c.execute(update(targets_t).where(targets_t.c.id == target_id).values(
            import_key=_frozen_key(row), removed_at=func.now(), updated_at=func.now()))
        return True


def _on_hand(item: Dict[str, Any]) -> bool:
    """There to be used: owned, not run out, not to be thrown away or sold and not to be avoided."""
    return item["state"] == "owned" and item["availability"] != "out" and item["condition"] not in ("discard", "selling") \
        and item["role"] != "avoid"


_PACK = re.compile(r"набор\s+(\d+)\s*(?:шт|пар)", re.IGNORECASE)


def purchase_qty(item: Dict[str, Any]) -> int:
    """How many pieces a thing brings to a target: the size of a pack named in the title, else its own `qty`
    (attrs), else one."""
    pack = _PACK.search(item["name"])
    if pack:
        return int(pack.group(1))
    qty = (item.get("attrs") or {}).get("qty")
    return qty if isinstance(qty, int) and not isinstance(qty, bool) and qty > 0 else 1


def list_targets(user_id: str) -> List[Dict[str, Any]]:
    """Targets with what is there. A target names its things (obraz_target_links): `counted` are those at hand,
    `have` is the sum of their quantities, `buy` is what still waits in the wishlist, so a purchase starts to
    count the moment it is marked as owned. A target that names nothing has nothing; a thing the owner took out
    by hand (`excluded`) is not named. `manual` marks a link the owner set in the Atelier."""
    linked = (select(target_links_t.c.target_id, target_links_t.c.qty, target_links_t.c.manual, items_t.c.id,
                     items_t.c.name, items_t.c.state, items_t.c.availability, items_t.c.condition, items_t.c.role,
                     items_t.c.purchase_no)
              .join(items_t, items_t.c.id == target_links_t.c.item_id)
              .where(target_links_t.c.user_id == user_id, items_t.c.user_id == user_id, ~target_links_t.c.excluded)
              .order_by(target_links_t.c.position, target_links_t.c.id))
    with get_engine().connect() as c:
        rows = [_row(r) for r in c.execute(select(targets_t).where(targets_t.c.user_id == user_id,
                                                                   targets_t.c.removed_at.is_(None))
                                           .order_by(targets_t.c.category, targets_t.c.id))]
        by_target: Dict[int, List[Dict[str, Any]]] = {}
        for r in c.execute(linked):
            by_target.setdefault(r.target_id, []).append(dict(r._mapping))
    for row in rows:
        mine = by_target.get(row["id"], [])
        row["counted"] = [{"id": i["id"], "name": i["name"], "qty": i["qty"], "manual": i["manual"]}
                          for i in mine if _on_hand(i)]
        row["have"] = sum(i["qty"] for i in row["counted"])
        row["buy"] = [{"id": i["id"], "name": i["name"], "qty": i["qty"], "purchase_no": i["purchase_no"],
                       "manual": i["manual"]} for i in mine if i["state"] == "wishlist"]
    return rows


def _own_target(conn, user_id: str, target_id: int) -> None:
    if not conn.execute(select(targets_t.c.id).where(targets_t.c.id == target_id, targets_t.c.user_id == user_id,
                                                     targets_t.c.removed_at.is_(None))).first():
        raise NotFound("target")


def link_target_item(user_id: str, target_id: int, item_id: int, qty: Optional[int] = None, conn=None) -> None:
    """The owner counts a thing towards a target by hand. Without `qty` the thing brings what its title or attrs
    say (a pack of four brings four), else one; a link that was there keeps its own quantity. A hand link wins
    over the links file (see load_target_links) and brings back a thing that was taken out."""
    quantity = _number(qty, 1000, "bad quantity")
    with _tx(conn) as c:
        _own_target(c, user_id, target_id)
        item = c.execute(select(items_t.c.name, items_t.c.attrs).where(
            items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
        if not item:
            raise NotFound("item")
        where = (target_links_t.c.user_id == user_id, target_links_t.c.target_id == target_id,
                 target_links_t.c.item_id == item_id)
        current = c.execute(select(target_links_t.c.id).where(*where)).first()
        if current:
            c.execute(update(target_links_t).where(*where).values(
                manual=True, excluded=False, updated_at=func.now(), **({"qty": quantity} if quantity else {})))
            return
        last = c.execute(select(func.max(target_links_t.c.position)).where(
            target_links_t.c.user_id == user_id, target_links_t.c.target_id == target_id)).scalar()
        c.execute(insert(target_links_t).values(
            user_id=user_id, target_id=target_id, item_id=item_id, manual=True,
            qty=quantity or purchase_qty(dict(item._mapping)), position=0 if last is None else last + 1))


def unlink_target_item(user_id: str, target_id: int, item_id: int) -> bool:
    """The owner takes a thing out of a target. The row stays as `excluded`, so a reload of the links file does not
    bring the thing back. False when the thing was not counted there."""
    with get_engine().begin() as c:
        return bool(c.execute(update(target_links_t).where(
            target_links_t.c.user_id == user_id, target_links_t.c.target_id == target_id,
            target_links_t.c.item_id == item_id, ~target_links_t.c.excluded,
        ).values(manual=True, excluded=True, updated_at=func.now())).rowcount)


def service_values(values: Dict[str, Any]) -> Dict[str, Any]:
    name = _line(values.get("name"), 200)
    if not name:
        raise ValueError("name is empty")
    status = values.get("status")
    return {
        "kind": _choice(values.get("kind"), SERVICE_KINDS, "kind"), "name": name,
        "url": _url(values["url"]) if values.get("url") else None,
        "address": _line(values.get("address"), 300), "price_note": _block(values.get("price_note"), 1000),
        "valid_until": values.get("valid_until"), "notes": _block(values.get("notes"), 4000),
        # no status given: a new row is "found", an existing one keeps its own
        "status": _choice(status, SERVICE_STATUSES, "status") if status else None,
        "attrs": _attrs(values.get("attrs")),
        "trust": _choice(values.get("trust") or "stated", TRUST_LEVELS, "trust"), "source_id": values.get("source_id"),
    }


def create_service(user_id: str, values: Dict[str, Any], conn=None) -> Dict[str, Any]:
    vals = {k: v for k, v in service_values(values).items() if v is not None}
    with _tx(conn) as c:
        return _row(c.execute(insert(services_t).values(user_id=user_id, **vals).returning(services_t)).one())


def list_services(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        return [_row(r) for r in c.execute(select(services_t).where(services_t.c.user_id == user_id)
                                           .order_by(services_t.c.kind, services_t.c.name, services_t.c.id))]


# ── aggregates and lookup ────────────────────────────────────────────────────

def _analogs_of(user_id: str, item_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """item_id → brief cards of its analogs (what could replace it)."""
    found: Dict[int, List[Dict[str, Any]]] = {i: [] for i in item_ids}
    if not found:
        return found
    with get_engine().connect() as c:
        pairs = c.execute(select(analogs_t.c.item_id, analogs_t.c.analog_item_id)
                          .where(analogs_t.c.user_id == user_id, analogs_t.c.item_id.in_(found),
                                 analogs_t.c.verdict != "rejected")
                          .order_by(analogs_t.c.analog_item_id)).all()
        wanted = {p.analog_item_id for p in pairs}
        rows = [_row(r) for r in c.execute(select(items_t).where(
            items_t.c.user_id == user_id, items_t.c.id.in_(wanted), items_t.c.state != "rejected"))] if wanted else []
        by_id = {i["id"]: i for i in _with_links(c, user_id, rows)}
    for pair in pairs:
        analog = by_id.get(pair.analog_item_id)
        if analog:
            found[pair.item_id].append({"id": analog["id"], "name": analog["name"], "state": analog["state"],
                                        **{k: analog["cost"][k] for k in ("price", "currency", "rub")}})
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


def palette(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Colour categories of what is worn and still hers: owned, not on discard or for sale, of PALETTE_TYPES. Most
    frequent first, the list order on a tie. A coloured thing with no category is counted apart (`code` None), so that
    it can be found and given one."""
    counts: Dict[Optional[str], int] = {}
    for item in items:
        if (item["state"] != "owned" or item["condition"] in ("discard", "selling")
                or item["type"] not in PALETTE_TYPES):
            continue
        code = item.get("color_category")
        if code or item.get("color"):
            counts[code] = counts.get(code, 0) + 1
    order = list(COLOR_CATEGORIES)
    out = [{"code": code, "label": COLOR_CATEGORIES[code][0], "hex": COLOR_CATEGORIES[code][1], "count": n}
           for code, n in sorted(((k, v) for k, v in counts.items() if k), key=lambda kv: (-kv[1], order.index(kv[0])))]
    if counts.get(None):
        out.append({"code": None, "label": "без категории", "hex": None, "count": counts[None]})
    return out


def _going(item: Dict[str, Any]) -> bool:
    """An owned thing on its way out: marked for discard or for sale. It is still hers, but not her wardrobe (#451)."""
    return item["condition"] in ("discard", "selling")


def summary(user_id: str) -> Dict[str, Any]:
    """Everything the overview screen shows. The archive is only counted (`archived`), never summed. The count, the cost,
    the categories and the cat risk are over what she keeps: a thing marked for discard or for sale is counted apart, under
    its condition (#451)."""
    items = list_items(user_id)
    owned = [i for i in items if i["state"] == "owned"]
    kept = [i for i in owned if not _going(i)]
    targets = list_targets(user_id)
    # what an unmet plan point waits for in the wishlist: within one priority it comes before the rest (#451)
    awaited = {b["id"] for t in targets if t["have"] < t["target_qty"] for b in t["buy"]}
    # high, middle, then the not ranked, then low: a priority set to «low» means «later», an empty one means «not decided»;
    # then what the plan waits for, then the purchase number, then the newest
    wishlist = sorted((i for i in items if i["state"] == "wishlist"),
                      key=lambda i: (PRIORITY_MAX - 0.5 if i["priority"] is None else i["priority"],
                                     i["id"] not in awaited,
                                     i["purchase_no"] if i["purchase_no"] is not None else float("inf"), -i["id"]))
    by_type = []
    for code, label in ITEM_TYPES.items():
        of_type = [i for i in kept if i["type"] == code]
        by_type.append({
            "type": code, "label": label,
            "have": sum(1 for i in of_type if i["availability"] != "out"),
            "wishlist": sum(1 for i in wishlist if i["type"] == code),
            **_totals(i["cost"] for i in of_type if i["purchase_price"] is not None),
        })
    out = [i for i in kept if i["availability"] == "out"]
    running_low = [i for i in kept if i["availability"] == "running_low"]
    analogs = _analogs_of(user_id, [i["id"] for i in out + running_low])
    for item in out + running_low:
        item["analogs"] = analogs[item["id"]]
    paid = [i["cost"] for i in kept if i["purchase_price"] is not None]
    wanted = [i["cost"] for i in wishlist]
    with get_engine().connect() as c:
        archived = c.execute(select(func.count()).select_from(items_t).where(
            items_t.c.user_id == user_id, items_t.c.state == "archived")).scalar_one()
    return {
        "total": len(items),
        "archived": archived,
        "owned": {
            # `priced` goes with `cost`: the average of the screen is over what was summed
            "count": len(kept), **_totals(paid), "priced": sum(1 for c in paid if c["rub"] is not None),
            # an owned item without a condition counts as in use
            **{code: sum(1 for i in owned if (i["condition"] or "in_use") == code) for code in ITEM_CONDITIONS},
        },
        "wishlist": {
            "count": len(wishlist),
            **_totals(wanted),
            "unpriced": sum(1 for c in wanted if c["price"] is None),
            "top_priority": sum(1 for i in wishlist if i["priority"] == PRIORITY_MIN),
        },
        "by_type": by_type,
        "palette": palette(owned),
        "cat_risk": [{"tag": name, "count": n} for name, n in _counted(t for i in kept for t in i["cat_risk"])],
        "missing": {"out": out, "running_low": running_low, "wishlist": wishlist},
        "targets": targets,
    }


def look_cost(user_id: str, item_ids: List[int]) -> Dict[str, Any]:
    """Price of a chosen set. `total` is paid purchase prices; for items without one the cheapest shop
    link goes to `from_links` (kept apart: it is an estimate); the rest are listed in `unpriced`."""
    ids = list(dict.fromkeys(item_ids))
    if not ids or len(ids) > 100:
        raise ValueError("pick 1 to 100 items")
    with get_engine().connect() as c:
        rows = [_row(r) for r in c.execute(select(items_t).where(items_t.c.user_id == user_id, items_t.c.id.in_(ids)))]
        if len(rows) != len(ids):
            raise NotFound("item")
        items = {i["id"]: i for i in _with_links(c, user_id, rows)}
    paid, estimated, unpriced = [], [], []
    for item_id in ids:
        item = items[item_id]
        if item["purchase_price"] is not None:
            paid.append(item["cost"])
        elif item["cost"]["price"] is not None:
            estimated.append(item["cost"])
        else:
            unpriced.append(item_id)
    total, from_links = _totals(paid), _totals(estimated)
    return {"count": len(ids), "total": total["cost"], "total_approx": total["approx"],
            "total_other": total["cost_other"], "from_links": from_links["cost"],
            "from_links_approx": from_links["approx"], "from_links_other": from_links["cost_other"],
            "unpriced": unpriced}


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


# ── similar things: a warning before a second copy is added ──────────────────
# Things come from the Atelier form, the import and the Nexus photo flow; each asks here before it adds one.

_WORD = re.compile(r"\w+")
_STOP = frozenset({"и", "с", "со", "на", "в", "во", "из", "для", "без", "по", "под", "от"})
_SIMILAR_STATES = ("owned", "wishlist")


def _stems(name: Optional[str]) -> set:
    """The words of a name cut to five letters, so «кожаная куртка» meets «кожаную куртку»."""
    return {w[:5] for w in _WORD.findall(_fold(name or "")) if len(w) > 1 and w not in _STOP}


def _similar_score(name: str, stems: set, color: Optional[str], row: Dict[str, Any]) -> Optional[float]:
    theirs = _stems(row["name"])
    if not stems or not theirs:
        return None
    share = len(stems & theirs) / min(len(stems), len(theirs))
    contains = _fold(name) in _fold(row["name"]) or _fold(row["name"]) in _fold(name)
    same_color = bool(color and row.get("color")) and _fold(color.strip()) == _fold(row["color"].strip())
    other_color = bool(color and row.get("color")) and not same_color
    # two colours named and different: only one name inside the other still counts (a black and a white tee differ)
    if other_color and share < 1 and not contains:
        return None
    if share < 0.5 and not contains:
        return None
    return share + (0.5 if same_color else 0) + (0.25 if contains else 0)


def similar_in(rows: Iterable[Dict[str, Any]], name: Optional[str], *, type: Optional[str] = None,
               color: Optional[str] = None, exclude_id: Optional[int] = None, limit: int = 3) -> List[Dict[str, Any]]:
    """Owned and wishlist things among `rows` that look like the one described, closest first, as brief cards.
    The type must be the same when it is given."""
    name = " ".join((name or "").split())
    stems = _stems(name)
    scored = []
    for row in rows:
        if row["state"] not in _SIMILAR_STATES or row["id"] == exclude_id or (type and row["type"] != type):
            continue
        score = _similar_score(name, stems, color, row)
        if score is not None:
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], -pair[1]["id"]))
    return [{k: row[k] for k in ("id", "name", "type", "state", "color", "brand")} for _, row in scored[:max(0, limit)]]


def similar_items(user_id: str, name: Optional[str], *, type: Optional[str] = None, color: Optional[str] = None,
                  exclude_id: Optional[int] = None, limit: int = 3, conn=None) -> List[Dict[str, Any]]:
    if type is not None:
        _choice(type, ITEM_TYPES, "type")
    if not _stems(name):
        return []
    q = select(items_t).where(items_t.c.user_id == user_id, items_t.c.state.in_(_SIMILAR_STATES))
    if type:
        q = q.where(items_t.c.type == type)
    with _tx(conn) as c:
        rows = [_row(r) for r in c.execute(q)]
    return similar_in(rows, name, type=type, color=color, exclude_id=exclude_id, limit=limit)
