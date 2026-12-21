"""core/obraz_read.py — one read action of the atelier for agents and bots (ADR-0055).

`wardrobe(user_id, scope, …)` returns a compact view of the wardrobe: things that are owned and wanted, the style profile, the
body measurements, outfit formulas, care routines, the wardrobe plan, the wear log, guides and services (#443: every field
of a thing and every part of the atelier). It only reads, through the
repos (`pg_obraz_repo`, `pg_obraz_wear_repo`), never past them.

What a caller sees is bound to its scope (`WardrobeScope`), never to what the caller asks for: a token setting can only narrow
the built-in list of topics. A closed topic is absent from the answer; the answer never says that something was hidden for this
very request. URLs (of shop links and inside any text), photos and document sources are not part of the view: a shop offer comes
as shop, price and verdict, a photo as a yes. The archive and the rejected candidates come only when asked for.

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
TOPICS = ("items", "wishlist", "prices", "profile", "measurements", "looks", "routines", "plan", "wears", "guides",
          "services")
PARTS = ("items", "profile", "measurements", "looks", "routines", "plan", "wears", "guides", "services")
# the state an agent asks for and sees: an owned thing is split by its condition; discard, archived and rejected come only
# when asked for
STATES = ("owned", "selling", "discard", "wishlist", "archived", "rejected")
_ON_REQUEST = ("discard", "archived", "rejected")
MAX_EARLIER = 5            # earlier values of one measure
_GUIDE_LEN = 1500
MAX_ITEMS = 150            # full cards (a query or a type)
MAX_ROWS = 400             # short lines (no query, no type)
MAX_UNWORN = 40
_NOTE_LEN = 500
# text fields of a thing that say how to wear it, care for it or why it is wanted; composition and long documents stay out
_NOTES = ("wear_notes", "care_notes", "usage_notes", "why_this", "replace_when", "notes", "composition")
_PLAIN = ("brand", "color", "material", "size", "availability", "role", "volume", "usage_frequency", "routine_order",
          "purchase_no", "uses_per_pack")
_DATES = ("purchased_on", "opened_on", "expires_on")
_LISTS = ("seasons", "places", "areas", "cat_risk")
_OFFER_VERDICTS = ("fits", "backup", "rejected")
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
        return [s for s in STATES if self.open("wishlist" if s in ("wishlist", "rejected") else "items")]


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
    """owned / selling / discard / wishlist / archived / rejected."""
    if item["state"] == "owned" and item.get("condition") in ("selling", "discard"):
        return item["condition"]
    return item["state"]


def _use_key(item: Dict[str, Any], worn: Dict[int, Dict[str, Any]]):
    """In use first, then repair and keepsake, then for sale, then the wishlist by priority, then to discard;
    inside each, the most worn first, then the newest."""
    state = view_state(item)
    rank = {"owned": 0, "selling": 2, "wishlist": 3, "discard": 4, "archived": 5, "rejected": 6}[state]
    if state == "owned" and item.get("condition") in _SHOWN_CONDITIONS:
        rank = 1
    priority = (item.get("priority") or 9) if state == "wishlist" else 0
    return (rank, priority, -(worn.get(item["id"], {}).get("count") or 0), -item["id"])


def _offer(link: Dict[str, Any], scope: WardrobeScope) -> Dict[str, Any]:
    """A shop link without its URL: what the agent needs to name it and change it."""
    out: Dict[str, Any] = {"id": link["id"]}
    if link.get("shop"):
        out["shop"] = _clean(link["shop"], 120)
    if scope.open("prices") and link.get("price") is not None:
        out["price"] = _number(link["price"])
        out["currency"] = link.get("currency") or "RUB"
    for key in ("checked_on", "promo_until"):
        if link.get(key):
            out[key] = link[key].isoformat()
    if link.get("verdict") in _OFFER_VERDICTS:
        out["verdict"] = link["verdict"]
    if link.get("verdict_reason"):
        out["verdict_reason"] = _clean(link["verdict_reason"], 300)
    return out


def item_view(item: Dict[str, Any], scope: WardrobeScope, worn: Optional[Dict[int, Dict[str, Any]]] = None, *,
              short: bool = False, links: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    state = view_state(item)
    out: Dict[str, Any] = {"id": item["id"], "type": ITEM_TYPES.get(item["type"], item["type"]), "name": item["name"],
                           "state": state}
    if item.get("condition") in _SHOWN_CONDITIONS:
        out["condition"] = item["condition"]
    if item.get("color_category"):            # the code: the write tools take it
        out["color_category"] = item["color_category"]
    if item.get("color"):
        out["color"] = item["color"]
    if state == "wishlist" and item.get("priority"):
        out["priority"] = item["priority"]
    if item.get("availability"):              # in the short line too: the state of supplies is read at a glance
        out["availability"] = item["availability"]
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
    for key in _LISTS:
        if item.get(key):
            out[key] = list(item[key])
    for key in _DATES:
        if item.get(key):
            out[key] = item[key].isoformat()
    if item.get("photo_public_id"):
        out["photo"] = True
    if item.get("trust") and item["trust"] != "stated":
        out["trust"] = item["trust"]
    for key in _NOTES:
        if item.get(key):
            note = _clean(item[key])
            if note:
                out[key] = note
    if scope.open("prices") and item.get("purchase_price") is not None:
        out["price"] = _number(item["purchase_price"])
        out["currency"] = item.get("currency") or "RUB"
    if links:
        out["offers"] = [_offer(link, scope) for link in links]
    return out


def _items(user_id: str, scope: WardrobeScope, query: Optional[str], type_: Optional[str],
           state: Optional[str], worn: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    if state:
        states = [s for s in scope.states() if s == state]
    else:                                         # to discard, the archive and rejected only when asked for
        states = [s for s in scope.states() if s not in _ON_REQUEST]
    if not states:
        return {"items": [], "items_total": 0}
    if query:
        found = repo.lookup(user_id, query, limit=200)
    elif state in ("archived", "rejected"):
        found = repo.list_items(user_id, type=type_, state=state)
    else:
        found = repo.list_items(user_id, type=type_)
    rows = [i for i in found if view_state(i) in states and (not type_ or i["type"] == type_)]
    rows.sort(key=lambda i: _use_key(i, worn))
    short = not query and not type_
    limit = MAX_ROWS if short else MAX_ITEMS
    rows_shown = rows[:limit]
    links = {} if short else repo.links_of(user_id, [i["id"] for i in rows_shown])
    out: Dict[str, Any] = {"items": [item_view(i, scope, worn, short=short, links=links.get(i["id"])) for i in rows_shown],
                           "items_total": len(rows)}
    if short:
        out["items_short"] = True                 # one line each: a query or a type gives full cards
    return out


def _profile(user_id: str) -> List[Dict[str, Any]]:
    return [{"key": p["section"], "section": PROFILE_LABELS.get(p["section"], p["section"]),
             "text": _clean(p["content"] or "", 4000),
             "entries": [_clean(e, 500) for e in p["entries"] or []], "trust": p["trust"]} for p in repo.list_profile(user_id)]


def _measurements(user_id: str) -> List[Dict[str, Any]]:
    """The newest value of each type with its note, and up to MAX_EARLIER earlier values (the list comes newest first)."""
    by_type: Dict[int, Dict[str, Any]] = {}
    for m in repo.list_measurements(user_id):
        day = m["measured_on"].isoformat() if m["measured_on"] else ""
        view = by_type.get(m["type_id"])
        if view is None:
            view = {"name": m["name"], "value": _number(m["value"]), "unit": m["unit"], "date": day}
            if m.get("note"):
                view["note"] = _clean(m["note"], 300)
            by_type[m["type_id"]] = view
        elif len(view.setdefault("earlier", [])) < MAX_EARLIER:
            view["earlier"].append({"value": _number(m["value"]), "date": day})
    return list(by_type.values())


def _looks(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for look in repo.list_looks(user_id):
        parts = [(e["item"]["name"], e["item"]["id"]) if e["item"] else (_clean(e["free_text"] or "", 300), None)
                 for e in look["entries"]]
        parts = [p for p in parts if p[0]]
        view = {"id": look["id"], "title": look["title"], "items": [name for name, _ in parts]}
        if any(item_id for _, item_id in parts):           # parallel to items: the thing's id, null for words
            view["item_ids"] = [item_id for _, item_id in parts]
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
        view: Dict[str, Any] = {"id": r["id"], "name": r["name"], "steps": [_clean(s["text"], 300) for s in r["steps"]]}
        if any(s.get("item_id") for s in r["steps"]):        # parallel to steps: the thing a step uses, null for none
            view["step_item_ids"] = [s.get("item_id") for s in r["steps"]]
        for key in ("periodicity", "notes", "condition"):
            if r.get(key):
                view[key] = _clean(r[key])
        if r.get("schedule_kind"):
            view["schedule_kind"] = r["schedule_kind"]
        if r.get("every_n_days"):
            view["every_n_days"] = r["every_n_days"]
        if r.get("trust") and r["trust"] != "stated":
            view["trust"] = r["trust"]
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
        if t["counted"]:                          # parallel to counted and to_buy: the things' ids
            view["counted_ids"] = [i["id"] for i in t["counted"]]
        if t["buy"]:
            view["to_buy_ids"] = [i["id"] for i in t["buy"]]
        if t.get("type"):
            view["section"] = ITEM_TYPES.get(t["type"], t["type"])
        if t.get("note"):
            view["note"] = _clean(t["note"], 300)
        open_.append(view)
    return open_ + done


def _guides(user_id: str) -> List[Dict[str, Any]]:
    """Guides (how to wear, care, fit): the text cut to _GUIDE_LEN, the thing or routine it is about by name."""
    names = {i["id"]: i["name"] for i in repo.list_items(user_id)}
    routines = {r["id"]: r["name"] for r in repo.list_routines(user_id)}
    out = []
    for g in repo.list_guides(user_id):
        view: Dict[str, Any] = {"id": g["id"], "title": g["title"], "text": _clean(g["body_md"] or "", _GUIDE_LEN)}
        if g.get("category"):
            view["category"] = g["category"]
        if g.get("tags"):
            view["tags"] = list(g["tags"])
        if g.get("item_id") in names:
            view["item"] = names[g["item_id"]]
        if g.get("routine_id") in routines:
            view["routine"] = routines[g["routine_id"]]
        out.append(view)
    return out


def _services(user_id: str) -> List[Dict[str, Any]]:
    """Salons, masters, ateliers and clinics she found or used; no web address."""
    out = []
    for s_ in repo.list_services(user_id):
        view: Dict[str, Any] = {"id": s_["id"], "kind": s_["kind"], "name": s_["name"], "status": s_["status"]}
        for key in ("address", "price_note", "notes"):
            if s_.get(key):
                view[key] = _clean(s_[key], 300)
        if s_.get("valid_until"):
            view["valid_until"] = s_["valid_until"].isoformat()
        out.append(view)
    return out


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
    """→ {items, items_total, profile, measurements, looks, routines, plan, wears, guides, services}, only the open topics and the asked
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
    if "guides" in wanted and scope.open("guides"):
        out["guides"] = _guides(user_id)
    if "services" in wanted and scope.open("services"):
        out["services"] = _services(user_id)
    return out
