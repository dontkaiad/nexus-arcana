"""What the agent of Arcana may open: the places of its own map (ADR-0083), after the model of nexus/agent/look.

Read only, the owner's rows only, and little at a time: without words a place gives its latest records, shortly. It holds
clients' data, so what it returns goes to Claude only. Contacts, photos and interpretations are not given at all.
These places are Arcana's own: they are not on the map of Nexus (core/module_map.places)."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from typing import Any, Dict, List

from sqlalchemy import and_, or_, select

from arcana.repos.clients_tables import client_status, client_type, clients
from arcana.repos.grimoire_tables import grimoire_category, grimoire_entries
from arcana.repos.rituals_tables import outcome_status, rituals
from arcana.repos.sessions_tables import session_outcome, sessions
from arcana.repos.works_tables import work_status, works
from core import cash_register, llm_fallback
from core.db import get_engine
from core.module_map import Place
from core.repos import pg_nexus_lists_mcp_repo as lists

logger = logging.getLogger("arcana.look")

ROWS = 20                # records of one look
FIELD = 200              # symbols of one text
CAP = 4000               # symbols of the whole answer
FAILED = "сейчас не могу посмотреть"
NOTHING = "ничего не нашлось"
UNKNOWN = "такого места нет"
NOT_ON_BACKUP = "в запасном режиме это не открывается"
MORE = {"ещё": "есть и другие, уточни словом"}
CUT = " …обрезано, это не всё"


def _cut(value: Any) -> str:
    return str(value or "")[:FIELD]


def _day(value: Any) -> str:
    return str(value or "")[:10]


def _like(query: str) -> str:
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _rows(statement) -> List[Any]:
    with get_engine().connect() as conn:
        return conn.execute(statement.limit(ROWS + 1)).all()


def _listed(rows: List[Any], shape) -> list:
    out = [{k: v for k, v in shape(row).items() if v not in ("", None)} for row in rows[:ROWS]]
    return out + [MORE] if len(rows) > ROWS else out


def _with_client(table, user_id: str):
    """The client of a record, only a card of the same owner."""
    return table.outerjoin(clients, and_(clients.c.id == table.c.client_id, clients.c.user_id == user_id))


def _clients(user_id: str, query: str) -> list:
    stmt = (select(clients, client_type.c.label.label("type"), client_status.c.label.label("status"))
            .select_from(clients.outerjoin(client_type, client_type.c.id == clients.c.type_id)
                         .outerjoin(client_status, client_status.c.id == clients.c.status_id))
            .where(clients.c.user_id == user_id).order_by(clients.c.name))
    if query:
        stmt = stmt.where(clients.c.name.ilike(_like(query)))

    def shape(r):
        out = {"name": _cut(r.name), "type": r.type, "status": r.status}
        if query:                        # the text of a card only when this client was asked about
            out.update(request=_cut(r.request), notes=_cut(r.notes), birthday=_day(r.birthday))
        return out
    return _listed(_rows(stmt), shape)


def _readings(user_id: str, query: str) -> list:
    stmt = (select(sessions, clients.c.name.label("client"), session_outcome.c.label.label("outcome"))
            .select_from(_with_client(sessions, user_id).outerjoin(session_outcome, session_outcome.c.id == sessions.c.outcome_id))
            .where(sessions.c.user_id == user_id, sessions.c.archived.isnot(True))
            .order_by(sessions.c.occurred_at.desc().nulls_last(), sessions.c.id.desc()))
    if query:
        like = _like(query)
        stmt = stmt.where(or_(sessions.c.question.ilike(like), sessions.c.session_name.ilike(like), clients.c.name.ilike(like)))
    return _listed(_rows(stmt), lambda r: {
        "date": _day(r.occurred_at), "client": _cut(r.client), "theme": _cut(r.session_name), "question": _cut(r.question),
        "area": _cut(r.area), "deck": _cut(r.deck), "cards": _cut(r.cards), "bottom": _cut(r.bottom_card),
        "outcome": r.outcome})


def _rituals(user_id: str, query: str) -> list:
    stmt = (select(rituals, clients.c.name.label("client"), outcome_status.c.label.label("outcome"))
            .select_from(_with_client(rituals, user_id).outerjoin(outcome_status, outcome_status.c.id == rituals.c.outcome_id))
            .where(rituals.c.user_id == user_id, rituals.c.archived.isnot(True))
            .order_by(rituals.c.occurred_at.desc().nulls_last(), rituals.c.id.desc()))
    if query:
        like = _like(query)
        stmt = stmt.where(or_(rituals.c.title.ilike(like), clients.c.name.ilike(like)))
    return _listed(_rows(stmt), lambda r: {
        "date": _day(r.occurred_at), "client": _cut(r.client), "title": _cut(r.title), "outcome": r.outcome,
        "notes": _cut(r.notes) if query else ""})


def _works(user_id: str, query: str) -> list:
    """Open works by the date; with words, the done ones too."""
    stmt = (select(works, clients.c.name.label("client"), work_status.c.code.label("status"))
            .select_from(_with_client(works, user_id).outerjoin(work_status, work_status.c.id == works.c.status_id))
            .where(works.c.user_id == user_id)
            .order_by(work_status.c.code.is_not_distinct_from("done"),     # open ones first: done ones never push them out
                      works.c.deadline.asc().nulls_last(), works.c.id.desc()))
    if query:
        like = _like(query)
        stmt = stmt.where(or_(works.c.title.ilike(like), clients.c.name.ilike(like)),
                          or_(work_status.c.code.is_(None), work_status.c.code != "archived"))
    else:
        stmt = stmt.where(or_(work_status.c.code.is_(None), work_status.c.code.notin_(("done", "archived"))))
    return _listed(_rows(stmt), lambda r: {
        "title": _cut(r.title), "client": _cut(r.client), "deadline": str(r.deadline or "")[:16],
        "done": True if r.status == "done" else None, "notes": _cut(r.notes) if query else ""})


def _grimoire(user_id: str, query: str) -> list:
    g = grimoire_entries
    stmt = (select(g, grimoire_category.c.label.label("category"))
            .select_from(g.outerjoin(grimoire_category, grimoire_category.c.id == g.c.category_id))
            .where(g.c.user_id == user_id).order_by(g.c.id.desc()))
    if query:
        like = _like(query)
        stmt = stmt.where(or_(g.c.title.ilike(like), g.c.text.ilike(like), g.c.themes.ilike(like)))
    return _listed(_rows(stmt), lambda r: {
        "title": _cut(r.title), "category": r.category, "themes": _cut(r.themes), "text": _cut(r.text) if query else ""})


def _stock(user_id: str, query: str) -> list:
    a = lists.arcana_t
    stmt = select(a.c.name, a.c.category, a.c.quantity, a.c.expires_at).where(*lists._arcana_live(user_id)).order_by(a.c.name)
    if query:
        stmt = stmt.where(a.c.name.ilike(_like(query)))
    return _listed(_rows(stmt), lambda r: {
        "name": _cut(r.name), "category": _cut(r.category),
        "quantity": None if r.quantity is None else float(r.quantity), "expires": _day(r.expires_at)})


async def _money(user_id: str, query: str) -> Dict[str, Any]:
    """The practice's money of a month («2026-11»; this month without words): sums only, no names."""
    year = month = None
    if query:
        year, month = int(query[:4]), int(query[5:7])
        date(year, month, 1)              # a wrong month is «cannot look», not this month
    return await cash_register.compute_pnl(user_id, year, month)


PLACES = [
    Place("clients", "arcana", "клиенты практики: имя, тип; по имени — запрос и заметки", _clients),
    Place("readings", "arcana", "расклады: дата, клиент, вопрос, карты, сбылось ли", _readings),
    Place("rituals", "arcana", "ритуалы: дата, клиент, название, сработал ли", _rituals),
    Place("works", "arcana", "работы практики: что сделать и к какому сроку", _works),
    Place("grimoire", "arcana", "гримуар: заговоры, рецепты, комбинации, заметки", _grimoire),
    Place("stock", "arcana", "запасы практики: что есть и сколько", _stock),
    Place("money", "arcana", "деньги практики за месяц (ГГГГ-ММ): доход, расход, касса, долги", _money),
]


async def run(user_id: str, place: str, query: str = "", *, cap: int = CAP) -> str:
    """One look as text for the model. A failure says «cannot look», never «there is nothing»."""
    found = next((p for p in PLACES if p.code == place), None)
    if found is None:
        return UNKNOWN
    if llm_fallback.on_backup():          # clients' data never leaves Claude (ADR-0078, ADR-0083)
        return NOT_ON_BACKUP
    llm_fallback.keep_home()
    try:
        if not user_id:
            raise ValueError("no owner")
        words = (query or "").strip()
        out = await found.open(user_id, words) if found.code == "money" else await asyncio.to_thread(found.open, user_id, words)
    except Exception as e:  # noqa: BLE001 — only the class: the text of an error may carry her words
        logger.warning("look %s failed (%s)", place, type(e).__name__)
        return FAILED
    if out == []:
        return NOTHING
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
    return text if len(text) <= cap else text[:max(0, cap - len(CUT))] + CUT
