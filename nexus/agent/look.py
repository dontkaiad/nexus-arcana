"""What the agent may open: the places of the map (core/module_map) and, inside Nexus only, the client side of a person."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
from typing import Any, Dict

from core import llm_fallback, memory_look, module_map

logger = logging.getLogger("nexus.agent")


def _client(user_id: str, name: str) -> Any:
    """By the linked card only, never by the name of a client: namesakes stay apart, each with its own card."""
    from arcana.map_piece import client_side
    from core.repos import pg_client_links, pg_people_repo
    people, _offered = pg_people_repo.resolve_mention(user_id, name)
    linked = pg_client_links.clients_by_person(user_id, [p["id"] for p in people])
    out = [{"from": "из Арканы", "card": p["id"], "person": p["name"], "relation": p.get("relation") or "",
            **client_side(user_id, linked[p["id"]])} for p in people if p["id"] in linked]
    return out or NO_CLIENT


async def _open(user_id: str, name: str, args: Dict[str, Any]) -> Any:
    if not user_id:
        raise ValueError("no owner")
    if name == "look_client":
        return await asyncio.to_thread(_client, user_id, str(args.get("name") or ""))
    place = next((p for p in module_map.places() if p.code == args.get("place") and p.open), None)
    if place is None:
        return "такого места нет"
    words = (str(args.get(k) or "").strip() for k in ("shelf", "about", "query"))
    if inspect.iscoroutinefunction(place.open):
        return await place.open(user_id, *words)
    return await asyncio.to_thread(place.open, user_id, *words)


FAILED = "сейчас не могу посмотреть"
NO_CLIENT = "стороны клиента нет"
CUT = " …обрезано, это не всё"
# Where a client's data lives. It never goes to a backup provider (ADR-0078).
CLIENT_PLACES = ("arcana", "booking")
CLIENT_MARK = "есть сторона клиента"
NOT_ON_BACKUP = "в запасном режиме это не открывается"


def has_client_side(result: str) -> bool:
    """True when `look_client` really returned a client's card: «нет» and a failed look are not the client side."""
    return result.startswith('[{"from"')


async def run(user_id: str, name: str, args: Dict[str, Any], *, cap: int) -> str:
    """The result of a look as text for the model. A failure says «cannot look», never «there is nothing»."""
    if name == "look_client" or args.get("place") in CLIENT_PLACES:
        if llm_fallback.on_backup():
            return NOT_ON_BACKUP
        llm_fallback.keep_home()
    try:
        out = await _open(user_id, name, args)
    except memory_look.SearchRefused as e:
        out = e.detail
    except Exception as e:  # noqa: BLE001 — only the class: the text of an error may carry her words
        logger.warning("look %s failed (%s)", name, type(e).__name__)
        out = FAILED
    if isinstance(out, list) and any(isinstance(x, dict) and CLIENT_MARK in x for x in out):
        if llm_fallback.on_backup():
            out = [{k: v for k, v in x.items() if k != CLIENT_MARK} for x in out]
        else:
            llm_fallback.keep_home()
    if isinstance(out, module_map.Listing):
        return out.text(cap)
    if out == []:
        out = "ничего не нашлось"
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
    if args.get("place") in ("limits", "talk") or len(text) <= cap:   # an allergy and how to talk are never cut
        return text
    return text[:max(0, cap - len(CUT))] + CUT
