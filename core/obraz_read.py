"""core/obraz_read.py — one read action of the atelier for agents and bots (ADR-0055).

`wardrobe(user_id, scope, …)` returns a compact view of the wardrobe: things that are owned and wanted, the style profile, the
latest body measurements, outfit formulas, care routines, the wardrobe plan and the wear log. It only reads, through the
repos (`pg_obraz_repo`, `pg_obraz_wear_repo`), never past them.

What a caller sees is bound to its scope (`WardrobeScope`), never to what the caller asks for: a token setting can only narrow
the built-in list of topics. A closed topic is absent from the answer; the answer never says that something was hidden for this
very request. Shop links, photos, document sources and the archive are not part of the view, and a link written inside a note
is cut out of it.

Things are ordered by use: in use and most worn first, so the core of the wardrobe survives any cut. Without a query or a type
they come as one short line each (no notes); a query or a type gives full cards.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from core.repos import pg_obraz_repo as repo
from core.repos import pg_obraz_wear_repo as wears
from core.repos.obraz_tables import ITEM_TYPES, PROFILE_LABELS  # noqa: F401 — ITEM_TYPES is part of this module's contract

# items: owned things (on hand, for sale, to discard); wishlist: wanted things; prices: purchase and asking prices.
# plan: the wardrobe targets; wears: the wear log. The rest are parts of the atelier.
TOPICS = ("items", "wishlist", "prices", "profile", "measurements", "looks", "routines", "plan", "wears")
PARTS = ("items", "profile", "measurements", "looks", "routines", "plan", "wears")
# the state an agent asks for and sees: an owned thing is split by its condition
STATES = ("owned", "selling", "discard", "wishlist")
MAX_ITEMS = 150            # full cards (a query or a type)
MAX_ROWS = 400             # short lines (no query, no type)
MAX_UNWORN = 40
_NOTE_LEN = 500
# text fields of a thing that say how to wear it, care for it or why it is wanted; composition and long documents stay out
_NOTES = ("wear_notes", "care_notes", "usage_notes", "why_this", "replace_when", "notes")
_PLAIN = ("brand", "color", "material", "size", "availability", "role")
_LINK = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_SHOWN_CONDITIONS = ("repair", "keepsake")      # "in use" goes without saying; selling and discard are states here


@dataclass(frozen=True)
class WardrobeScope:
    topics: frozenset

    @classmethod
    def from_setting(cls, raw: Optional[str]) -> "WardrobeScope":
        """Empty setting → every topic. Otherwise only the named known topics; unknown names open nothing."""
        names = [n.strip().lower() for n in (raw or "").split(",") if n.strip()]
        if not names:
            return cls(frozenset(TOPICS))
        return cls(frozenset(n for n in names if n in TOPICS))

    def open(self, topic: str) -> bool:
        return topic in self.topics

    def states(self) -> List[str]:
        return [s for s in STATES if self.open("wishlist" if s == "wishlist" else "items")]


def _clean(value: Any, limit: int = _NOTE_LEN) -> Any:
    """A note as an agent may see it: links cut out, spaces squeezed, long text cut."""
    if not isinstance(value, str):
        return value
    text = " ".join(_LINK.sub("", value).split())
    if len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


def _number(value: Any) -> Any:
    """Decimal → a plain number for JSON."""
    if value is None:
        return None
    f = float(value)
    return int(f) if f.is_integer() else f


def view_state(item: Dict[str, Any]) -> str:
    """owned / selling / discard / wishlist (archived and rejected things never reach the view)."""
    if item["state"] == "owned" and item.get("condition") in ("selling", "discard"):
        return item["condition"]
    return item["state"]


def _use_key(item: Dict[str, Any], worn: Dict[int, Dict[str, Any]]):
    """In use first, then repair and keepsake, then for sale, then the wishlist by priority, then to discard;
    inside each, the most worn first, then the newest."""
    state = view_state(item)
    rank = {"owned": 0, "selling": 2, "wishlist": 3, "discard": 4}[state]
    if state == "owned" and item.get("condition") in _SHOWN_CONDITIONS:
        rank = 1
    priority = (item.get("priority") or 9) if state == "wishlist" else 0
    return (rank, priority, -(worn.get(item["id"], {}).get("count") or 0), -item["id"])


def item_view(item: Dict[str, Any], scope: WardrobeScope, worn: Optional[Dict[int, Dict[str, Any]]] = None, *,
              short: bool = False) -> Dict[str, Any]:
    state = view_state(item)
    out: Dict[str, Any] = {"id": item["id"], "type": ITEM_TYPES.get(item["type"], item["type"]), "name": item["name"],
                           "state": state}
    if item.get("condition") in _SHOWN_CONDITIONS:
        out["condition"] = item["condition"]
    if item.get("color"):
        out["color"] = item["color"]
    if state == "wishlist" and item.get("priority"):
        out["priority"] = item["priority"]
    if state == "selling":
        if item.get("sale_where"):
            out["sale_where"] = _clean(item["sale_where"], 120)
        if scope.open("prices") and item.get("sale_price") is not None:
            out["sale_price"] = _number(item["sale_price"])
            out["sale_currency"] = item.get("sale_currency") or "RUB"
    if worn is not None and scope.open("wears") and item["id"] in worn:
        out["worn"] = worn[item["id"]]["count"]
    if short:
        return out
    for key in _PLAIN:
        if item.get(key):
            out[key] = item[key]
    if item.get("seasons"):
        out["seasons"] = list(item["seasons"])
    for key in _NOTES:
        if item.get(key):
            note = _clean(item[key])
            if note:
                out[key] = note
    if scope.open("prices") and item.get("purchase_price") is not None:
        out["price"] = _number(item["purchase_price"])
        out["currency"] = item.get("currency") or "RUB"
    return out


def _items(user_id: str, scope: WardrobeScope, query: Optional[str], type_: Optional[str],
           state: Optional[str], worn: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    if state:
        states = [s for s in scope.states() if s == state]
    else:                                         # to discard only when asked for
        states = [s for s in scope.states() if s != "discard"]
    if not states:
        return {"items": [], "items_total": 0}
    found = repo.lookup(user_id, query, limit=200) if query else repo.list_items(user_id, type=type_)
    rows = [i for i in found if i["state"] in ("owned", "wishlist") and view_state(i) in states
            and (not type_ or i["type"] == type_)]
    rows.sort(key=lambda i: _use_key(i, worn))
    short = not query and not type_
    limit = MAX_ROWS if short else MAX_ITEMS
    out: Dict[str, Any] = {"items": [item_view(i, scope, worn, short=short) for i in rows[:limit]], "items_total": len(rows)}
    if short:
        out["items_short"] = True                 # one line each: a query or a type gives full cards
    return out


def _profile(user_id: str) -> List[Dict[str, Any]]:
    return [{"key": p["section"], "section": PROFILE_LABELS.get(p["section"], p["section"]),
             "text": _clean(p["content"] or "", 4000),
             "entries": [_clean(e, 500) for e in p["entries"] or []], "trust": p["trust"]} for p in repo.list_profile(user_id)]


def _measurements(user_id: str) -> List[Dict[str, Any]]:
    """The newest value of each type (the list comes newest first)."""
    seen, out = set(), []
    for m in repo.list_measurements(user_id):
        if m["type_id"] in seen:
            continue
        seen.add(m["type_id"])
        out.append({"name": m["name"], "value": _number(m["value"]), "unit": m["unit"],
                    "date": m["measured_on"].isoformat() if m["measured_on"] else ""})
    return out


def _looks(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for look in repo.list_looks(user_id):
        parts = [e["item"]["name"] if e["item"] else _clean(e["free_text"] or "", 300) for e in look["entries"]]
        view = {"id": look["id"], "title": look["title"], "items": [p for p in parts if p]}
        missing = [e["item"]["name"] for e in look["entries"] if e["item"] and e["item"]["state"] == "wishlist"]
        if missing:
            view["to_buy"] = missing
        for key in ("scenario", "weather", "notes"):
            if look.get(key):
                view[key] = _clean(look[key])
        if look.get("seasons"):
            view["seasons"] = list(look["seasons"])
        out.append(view)
    return out


def _routines(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for r in repo.list_routines(user_id):
        view = {"name": r["name"], "steps": [_clean(s["text"], 300) for s in r["steps"]]}
        for key in ("periodicity", "notes"):
            if r.get(key):
                view[key] = _clean(r[key])
        out.append(view)
    return out


def _plan(user_id: str) -> List[Dict[str, Any]]:
    """Open targets first (what is missing and what waits in the wishlist), then the met ones in one line each.
    Each carries its id: the write routes (ADR-0060) name a target by it."""
    targets = repo.list_targets(user_id)
    open_, done = [], []
    for t in targets:
        name = f"{t['category']}: {t['spec']}" if t.get("spec") else t["category"]
        if t["have"] >= t["target_qty"]:
            done.append({"id": t["id"], "target": name, "have": t["have"], "need": t["target_qty"]})
            continue
        view: Dict[str, Any] = {"id": t["id"], "target": name, "have": t["have"], "need": t["target_qty"],
                                "missing": t["target_qty"] - t["have"],
                                "counted": [i["name"] for i in t["counted"]],
                                "to_buy": [i["name"] for i in t["buy"]]}
        if t.get("type"):
            view["section"] = ITEM_TYPES.get(t["type"], t["type"])
        if t.get("note"):
            view["note"] = _clean(t["note"], 300)
        open_.append(view)
    return open_ + done


def _since(item: Dict[str, Any]) -> date:
    """Since when the thing is hers: the purchase day if known, else the day it was entered. A thing entered last week
    and never worn is not «unused for 60 days» yet."""
    if item.get("purchased_on"):
        return item["purchased_on"]
    created = item.get("created_at")
    return created.date() if isinstance(created, datetime) else date.min


def _wears(user_id: str, worn: Dict[int, Dict[str, Any]], today: date) -> Dict[str, Any]:
    """Most worn, and things in use not worn for 60+ days (never worn counts from the day the thing became hers):
    what hangs unused."""
    items = {i["id"]: i for i in repo.list_items(user_id, state="owned") if view_state(i) == "owned"}
    worn_rows = sorted(((iid, w) for iid, w in worn.items() if iid in items),
                       key=lambda pair: (-pair[1]["count"], pair[0]))
    most = [{"name": items[iid]["name"], "times": w["count"], "last": w["last"].isoformat()} for iid, w in worn_rows[:20]]
    def unused(i: Dict[str, Any]) -> bool:
        last = worn[i["id"]]["last"] if i["id"] in worn else _since(i)
        return (today - last).days >= 60

    idle = [i for i in items.values() if i["type"] in ("clothing", "shoes", "jewelry", "accessory") and unused(i)]
    idle.sort(key=lambda i: (i["id"] in worn, worn.get(i["id"], {}).get("last") or date.min, -i["id"]))
    return {
        "marked_days_total": sum(w["count"] for w in worn.values()),
        "most_worn": most,
        "not_worn_60_days": [{"name": i["name"], "last": worn[i["id"]]["last"].isoformat() if i["id"] in worn else None}
                             for i in idle[:MAX_UNWORN]],
        "not_worn_total": len(idle),
    }


def wardrobe(user_id: str, scope: WardrobeScope, *, query: Optional[str] = None, type_: Optional[str] = None,
             state: Optional[str] = None, parts: Optional[Iterable[str]] = None,
             today: Optional[date] = None) -> Dict[str, Any]:
    """→ {items, items_total, profile, measurements, looks, routines, plan, wears}, only the open topics and the asked
    parts. `query`, `type_` and `state` narrow the things only. A wrong type or state raises ValueError."""
    if type_ is not None and type_ not in ITEM_TYPES:
        raise ValueError("unknown type")
    if state is not None and state not in STATES:
        raise ValueError("unknown state")
    wanted = set(parts or PARTS)
    out: Dict[str, Any] = {}
    needs_wears = scope.open("wears") and ("wears" in wanted or "items" in wanted)
    worn = wears.wear_counts(user_id) if needs_wears else {}
    if "items" in wanted and (scope.open("items") or scope.open("wishlist")):
        out.update(_items(user_id, scope, query, type_, state, worn))
    if "profile" in wanted and scope.open("profile"):
        out["profile"] = _profile(user_id)
    if "measurements" in wanted and scope.open("measurements"):
        out["measurements"] = _measurements(user_id)
    if "looks" in wanted and scope.open("looks"):
        out["looks"] = _looks(user_id)
    if "routines" in wanted and scope.open("routines"):
        out["routines"] = _routines(user_id)
    if "plan" in wanted and scope.open("plan"):
        out["plan"] = _plan(user_id)
    if "wears" in wanted and scope.open("wears"):
        out["wears"] = _wears(user_id, worn, today or repo.home_today())
    return out
