"""The place of the Atelier on the map (core/module_map), through its gateway (ADR-0076) only."""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional

from core import module_map
from core.atelier.answer import _found, stem
from core.atelier.vocab import ITEM_TYPES
from core.module_map import Listing, Place, query_stems

# a word that names a kind of thing means its types, not letters of a name
GROUPS = {"одежд": ("clothing",), "обув": ("shoes",), "украшен": ("jewelry",), "космет": ("care",),
          "уход": ("care", "hygiene"), "гигиен": ("hygiene",), "аксессуар": ("accessory",), "парфюм": ("perfume",),
          "дух": ("perfume",)}
STATES = {"owned": "Свои вещи", "wishlist": "Вишлист", "archived": "Архив"}
_STATE_WORDS = {"вишлист", "виш-лист", "wishlist", "архив", "архиве", "хочу", "купить", "свои", "своих", "things"}
_OPENS = ("things", "wishlist", "profile")


def _state(shelf: str, said: str) -> str:
    """The wishlist and the archive only when they are named; the shelf asked for does not override her own words."""
    low = f"{said} {shelf}".casefold()
    if "архив" in low or "archive" in low:
        return "archived"
    return "wishlist" if re.search(r"виш-?лист|wish|хочу купить", low) else "owned"


def asked_wishlist(text: str) -> Optional[Dict[str, str]]:
    """The look at the wishlist when her words name it, with the kinds of things she named; None when they do not."""
    words = re.findall(r"[\w-]+", (text or "").casefold().replace("ё", "е"))
    if not any(re.match(r"виш-?лист|wish-?list", w) for w in words):
        return None
    kinds = [w for w in words if any(w.startswith(key) for key in GROUPS)]
    return {"place": "atelier", "shelf": "wishlist", "query": " ".join(kinds)}


def _things(rows: List[Dict[str, Any]], state: str, query: str) -> Listing:
    words = [w for w in re.findall(r"[\w-]+", query.casefold().replace("ё", "е")) if w not in _STATE_WORDS]
    stems, types = [], set()
    for word in words:
        group = next((t for key, t in GROUPS.items() if word.startswith(key)), None)
        if group:
            types.update(group)
        else:
            stems += query_stems(word)
    shelf = [r for r in rows if r["state"] == state]
    of_kind = [r for r in shelf if not types or r.get("type") in types]
    found = [r for r in of_kind if _found(r, stems)] if stems else of_kind
    head = f"{STATES[state]}: всего {len(shelf)}"
    if types:
        head += f", из них {', '.join(ITEM_TYPES[t] for t in ITEM_TYPES if t in types)} — {len(of_kind)}"
    if stems and not found:
        missed = [w for w in words if query_stems(w) and not any(_found(r, [stem(w)]) for r in of_kind)]
        head += f". Не подошло: «{' '.join(missed or words)}», поэтому показано всё из этого набора"
        found = of_kind
    elif stems:
        head += f". По словам «{' '.join(words)}» — {len(found)}"
    counts = [f"{ITEM_TYPES[t]} {n}" for t in ITEM_TYPES if (n := sum(r.get("type") == t for r in found))]
    if len(counts) > 1:
        head += f". По типам: {', '.join(counts)}"
    order = list(ITEM_TYPES)
    found = sorted(found, key=lambda r: (order.index(r["type"]) if r.get("type") in order else 99, r["name"]))
    lines = [r["name"] + (f" · {r['brand']}" if r.get("brand") and r["brand"].casefold() not in r["name"].casefold()
                          else "") for r in found]
    return Listing(lines, head + ":" if lines else head + ". Ничего нет")


async def _atelier(user_id: str, shelf: str, about: str, query: str) -> Any:
    from core import atelier
    gateway = atelier.gateway()
    said, _now = module_map.asked()
    name = shelf.casefold()
    if name.startswith(("thing", "вещ", "wish", "виш", "arch", "архив")) or (not shelf and query):
        rows = await asyncio.to_thread(gateway.find_things, user_id)
        return _things(rows, _state(shelf, said), query)
    if name in ("profile", "стиль", "профиль"):
        return await asyncio.to_thread(gateway.search_appearance, user_id, query or None, 100)
    piece = await asyncio.to_thread(gateway.map, user_id)
    if not piece.get("available", True):
        return "сейчас не могу посмотреть в ателье"
    opens = [f"{s['title']} {s['count']}" for s in piece["shelves"] if s["code"] in _OPENS]
    closed = [f"{s['title']} {s['count']}" for s in piece["shelves"] if s["code"] not in _OPENS]
    return (f"открываются: {', '.join(opens)} — shelf=things (свои вещи), shelf=wishlist (вишлист), shelf=profile (стиль)"
            + (f". Отсюда не открываются, смотреть в приложении Ателье: {', '.join(closed)}" if closed else ""))


PLACES = [Place("atelier", "atelier", "одежда, косметика, уход, вишлист (add_note to=atelier)", _atelier)]
