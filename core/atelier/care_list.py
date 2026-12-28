"""Cosmetics, hygiene and hair named for a list of Nexus live in the Atelier: what to buy goes to its wishlist, what is at
home to its things. Nothing is lost: what the Atelier did not take comes back to the caller, who keeps it in the list."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from core import atelier

logger = logging.getLogger("atelier.care_list")

PRIORITY = {"🔴": 1, "🟡": 2, "⚪": 3}
NAME_MAX = 200


@dataclass(frozen=True)
class Placed:
    name: str
    undo_id: Optional[int]                # None: the same thing was there already, nothing is written


def _key(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def _number(value: Any) -> str:
    try:
        return f"{float(value):g}" if value else ""
    except (TypeError, ValueError):
        return ""


def _note(item: Dict[str, Any]) -> str:
    """What she said about the thing and the Atelier has no field for."""
    qty, shop, group = _number(item.get("qty") or item.get("quantity")), item.get("source"), item.get("group")
    return " · ".join(filter(None, [f"{qty} шт." if qty not in ("", "1") else "", f"магазин: {shop}" if shop else "",
                                    f"для: {group}" if group else "",
                                    str(item.get("note") or "").strip()]))


def place(user_id: str, items: List[Dict[str, Any]], *, have: bool) -> Tuple[List[Placed], List[Dict[str, Any]]]:
    """→ (what is in the Atelier now, what stays with the caller). After a timeout the outcome is unknown, so the thing
    stays with the caller too: seen twice is better than lost."""
    gate, placed = atelier.gateway(), []
    left: List[Dict[str, Any]] = []
    try:
        there = {_key(t["name"]) for t in gate.find_things(user_id) if t["state"] == ("owned" if have else "wishlist")}
    except atelier.AtelierUnavailable:
        return [], list(items)
    for n, item in enumerate(items):
        name = " ".join(str(item.get("name") or "").split())[:NAME_MAX]
        if _key(name) in there:
            placed.append(Placed(name, None))
            continue
        try:
            undo_id = gate.add_care(user_id, name, have=have, note=_note(item), price=item.get("price_plan"),
                                    priority=PRIORITY.get(str(item.get("priority") or "")[:1]),
                                    expires_on=str(item.get("expires") or item.get("expiry") or "")[:10])
        except atelier.AtelierRejected as e:
            logger.warning("a care thing is refused: %s", e.code)
            left.append(item)
            continue
        except atelier.AtelierUnavailable:      # silent: the rest does not wait for one more timeout each
            left += items[n:]
            break
        there.add(_key(name))
        placed.append(Placed(name, undo_id))
    return placed, left
