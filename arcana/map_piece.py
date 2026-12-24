"""Arcana on the map (core/module_map): counts of its shelves, and the client side of a person.

`client_side` is for the agent inside Nexus only (#561): the owner's own two cards of one human. It reads and copies
nothing, takes no money, and no outside agent gets it — the data of clients stays closed to them."""
from __future__ import annotations

from typing import Any, Dict

from sqlalchemy import func, select

from arcana.repos.clients_tables import clients
from arcana.repos.rituals_tables import rituals
from arcana.repos.sessions_tables import sessions
from arcana.repos.works_tables import works
from core.db import get_engine
from core.module_map import Place
from core.repos import pg_nexus_lists_mcp_repo as lists

LAST = 5
CUT = 200


def _arcana(user_id: str, shelf: str, about: str, query: str) -> Any:
    with get_engine().connect() as c:
        stock = c.execute(select(func.count()).select_from(lists.arcana_t).where(*lists._arcana_live(user_id))).scalar_one()
    return f"в инвентаре практики: {stock}"


def _cut(value: Any) -> str:
    return str(value or "")[:CUT]


def client_side(user_id: str, client_id: int) -> Dict[str, Any]:
    """What the client's card says about the work with them: the request, notes, the last readings, rituals and works."""
    with get_engine().connect() as c:
        card = c.execute(select(clients.c.request, clients.c.notes).where(
            clients.c.id == client_id, clients.c.user_id == user_id)).first()
        if card is None:
            return {}
        read = c.execute(select(sessions.c.occurred_at, sessions.c.session_name, sessions.c.question, sessions.c.area).where(
            sessions.c.user_id == user_id, sessions.c.client_id == client_id, sessions.c.archived.isnot(True))
            .order_by(sessions.c.occurred_at.desc().nulls_last(), sessions.c.id.desc()).limit(LAST)).all()
        done = c.execute(select(rituals.c.occurred_at, rituals.c.title).where(
            rituals.c.user_id == user_id, rituals.c.client_id == client_id, rituals.c.archived.isnot(True))
            .order_by(rituals.c.occurred_at.desc().nulls_last(), rituals.c.id.desc()).limit(LAST)).all()
        jobs = c.execute(select(works.c.title, works.c.notes).where(
            works.c.user_id == user_id, works.c.client_id == client_id).order_by(works.c.id.desc()).limit(LAST)).all()
    return {"request": _cut(card.request), "notes": _cut(card.notes),
            "sessions": [{"date": str(r.occurred_at or "")[:10], "name": _cut(r.session_name), "question": _cut(r.question),
                          "area": _cut(r.area)} for r in read],
            "rituals": [{"date": str(r.occurred_at or "")[:10], "title": _cut(r.title)} for r in done],
            "works": [{"title": _cut(r.title), "notes": _cut(r.notes)} for r in jobs]}

PLACES = [Place("arcana", "arcana", "магия, расклады, свечи и травы (add_note to=arcana)", _arcana)]
