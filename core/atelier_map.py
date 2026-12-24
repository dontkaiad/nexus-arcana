"""The place of the Atelier on the map (core/module_map), through its gateway (ADR-0076) only."""
from __future__ import annotations

import asyncio
from typing import Any

from core.module_map import Place

LIMIT = 20


async def _atelier(user_id: str, shelf: str, about: str, query: str) -> Any:
    from core import atelier
    gateway = atelier.gateway()
    if shelf == "things":
        rows = await asyncio.to_thread(gateway.find_things, user_id)
        words = query.lower().split()
        return [{"name": r["name"], "type": r.get("type"), "state": r.get("state")} for r in rows
                if all(w in str(r["name"]).lower() for w in words)][:LIMIT]
    if shelf == "profile":
        return await asyncio.to_thread(gateway.search_appearance, user_id, query or None, LIMIT)
    piece = await asyncio.to_thread(gateway.map, user_id)
    if not piece.get("available", True):
        return "сейчас не могу посмотреть в ателье"
    return ("полки: " + ", ".join(f"{s['title']} {s['count']}" for s in piece["shelves"])
            + "; открыть: shelf=things (вещи и вишлист), shelf=profile (стиль)")


PLACES = [Place("atelier", "atelier", "одежда, косметика, уход (add_note to=atelier)", _atelier)]
