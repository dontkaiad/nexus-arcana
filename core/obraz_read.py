"""core/obraz_read.py — one read action of the atelier for agents and bots (ADR-0055).

`wardrobe(user_id, scope, …)` returns a compact view of the wardrobe: things that are owned and wanted, the style profile, the
latest body measurements, outfit formulas and care routines. It only reads, through the repo (`pg_obraz_repo`), never past it.

What a caller sees is bound to its scope (`WardrobeScope`), never to what the caller asks for: a token setting can only narrow
the built-in list of topics. A closed topic is absent from the answer; the answer never says that something was hidden for this
very request. Shop links, photos, document sources and the archive are not part of the view.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import ITEM_TYPES, PROFILE_LABELS  # noqa: F401 — ITEM_TYPES is part of this module's contract

# items: owned things; wishlist: wanted things; prices: purchase prices of either. The rest are parts of the atelier.
TOPICS = ("items", "wishlist", "prices", "profile", "measurements", "looks", "routines")
PARTS = ("items", "profile", "measurements", "looks", "routines")
MAX_ITEMS = 150
_NOTE_LEN = 500
# text fields of a thing that say how to wear it, care for it or why it is wanted; composition and long documents stay out
_NOTES = ("wear_notes", "care_notes", "usage_notes", "why_this", "replace_when", "notes")
_PLAIN = ("brand", "color", "material", "size", "condition", "availability", "role")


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
        return [s for s, t in (("owned", "items"), ("wishlist", "wishlist")) if t in self.topics]


def _cut(value: Any, limit: int = _NOTE_LEN) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit].rstrip() + "…"
    return value


def _number(value: Any) -> Any:
    """Decimal → a plain number for JSON."""
    if value is None:
        return None
    f = float(value)
    return int(f) if f.is_integer() else f


def item_view(item: Dict[str, Any], scope: WardrobeScope) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": item["id"], "type": ITEM_TYPES.get(item["type"], item["type"]), "name": item["name"],
                           "state": item["state"]}
    for key in _PLAIN:
        if item.get(key):
            out[key] = item[key]
    if item.get("seasons"):
        out["seasons"] = list(item["seasons"])
    if item["state"] == "wishlist" and item.get("priority"):
        out["priority"] = item["priority"]
    for key in _NOTES:
        if item.get(key):
            out[key] = _cut(item[key])
    if scope.open("prices") and item.get("purchase_price") is not None:
        out["price"] = _number(item["purchase_price"])
        out["currency"] = item.get("currency") or "RUB"
    return out


def _items(user_id: str, scope: WardrobeScope, query: Optional[str], type_: Optional[str],
           state: Optional[str]) -> Dict[str, Any]:
    states = scope.states()
    if state:
        states = [s for s in states if s == state]
    if not states:
        return {"items": [], "items_total": 0}
    if query:
        found = repo.lookup(user_id, query, limit=200)
    else:
        found = repo.list_items(user_id, type=type_)
    rows = [i for i in found if i["state"] in states and (not type_ or i["type"] == type_)]
    return {"items": [item_view(i, scope) for i in rows[:MAX_ITEMS]], "items_total": len(rows)}


def _profile(user_id: str) -> List[Dict[str, Any]]:
    return [{"section": PROFILE_LABELS.get(p["section"], p["section"]), "text": p["content"] or "",
             "entries": list(p["entries"] or []), "trust": p["trust"]} for p in repo.list_profile(user_id)]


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
        parts = [e["item"]["name"] if e["item"] else (e["free_text"] or "") for e in look["entries"]]
        view = {"title": look["title"], "items": [p for p in parts if p]}
        for key in ("scenario", "weather", "notes"):
            if look.get(key):
                view[key] = _cut(look[key])
        if look.get("seasons"):
            view["seasons"] = list(look["seasons"])
        out.append(view)
    return out


def _routines(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for r in repo.list_routines(user_id):
        view = {"name": r["name"], "steps": [s["text"] for s in r["steps"]]}
        for key in ("periodicity", "notes"):
            if r.get(key):
                view[key] = _cut(r[key])
        out.append(view)
    return out


def wardrobe(user_id: str, scope: WardrobeScope, *, query: Optional[str] = None, type_: Optional[str] = None,
             state: Optional[str] = None, parts: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """→ {items, items_total, profile, measurements, looks, routines}, only the open topics and the asked parts.
    `query`, `type_` and `state` narrow the things only. A wrong type or state raises ValueError."""
    if type_ is not None and type_ not in ITEM_TYPES:
        raise ValueError("unknown type")
    if state is not None and state not in ("owned", "wishlist"):
        raise ValueError("unknown state")
    wanted = set(parts or PARTS)
    out: Dict[str, Any] = {}
    if "items" in wanted and (scope.open("items") or scope.open("wishlist")):
        out.update(_items(user_id, scope, query, type_, state))
    if "profile" in wanted and scope.open("profile"):
        out["profile"] = _profile(user_id)
    if "measurements" in wanted and scope.open("measurements"):
        out["measurements"] = _measurements(user_id)
    if "looks" in wanted and scope.open("looks"):
        out["looks"] = _looks(user_id)
    if "routines" in wanted and scope.open("routines"):
        out["routines"] = _routines(user_id)
    return out
