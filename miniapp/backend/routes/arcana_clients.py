"""miniapp/backend/routes/arcana_clients.py — GET /api/arcana/clients, /{id}.

Clients — чтение через PG (vertical slice). ID-контракт: PG int as str.
sessions/rituals агрегируются из PG repos по client_id.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from arcana.repos import client_sort_repo as sorting
from arcana.repos.clients_repo import ClientsRepo
from arcana.repos.pg_clients_repo import TYPE_CODE_TO_FULL, STATUS_CODE_TO_LABEL
from arcana.repos.pg_rituals_repo import PgRitualsRepo
from arcana.repos.pg_sessions_repo import PgSessionsRepo
from arcana.repos.pg_works_repo import PgWorksRepo
from core.repos import pg_client_links as client_links
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id
from miniapp.backend.routes._owned import require_identity, require_own

logger = logging.getLogger("miniapp.arcana.clients")

router = APIRouter()

_clients_repo = ClientsRepo()
_rituals_repo = PgRitualsRepo()
_sessions_repo = PgSessionsRepo()
_works_repo = PgWorksRepo()

_WORK_TERMINAL = ("done", "archived")


def _initial(name: str) -> str:
    return name.strip()[:1].upper() if name else "?"


def _type_icon(type_full: str) -> str:
    s = (type_full or "").strip()
    return s.split()[0] if s else ""


@router.get("/arcana/clients")
async def list_clients(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)

    await asyncio.to_thread(client_links.ensure_self_link, user_id)   # self-клиент ↔ «Я», без вопросов
    clients_list = await _clients_repo.list_all(user_id)
    links = await asyncio.to_thread(client_links.person_ids_by_client, user_id)
    all_sessions = await _sessions_repo.list_all(user_id)
    all_rituals = await _rituals_repo.list_all(user_id)

    # Aggregate stats by PG client_id (str)
    agg: dict = {}
    for s in all_sessions:
        cid = s.client_id or ""
        b = agg.setdefault(cid, {"sessions": set(), "rituals": 0, "debt": 0.0, "paid": 0.0})
        # Считаем СЕССИИ, не триплеты: триплеты одной сессии = один сеанс (#164).
        b["sessions"].add(
            s.session_name.strip().lower() if s.session_name else f"solo:{s.id}"
        )
        amt = float(s.amount or 0)
        pd = float(s.paid or 0)
        b["paid"] += pd
        if amt > pd:
            b["debt"] += amt - pd
    for r in all_rituals:
        cid = r.client_id or ""
        b = agg.setdefault(cid, {"sessions": set(), "rituals": 0, "debt": 0.0, "paid": 0.0})
        b["rituals"] += 1
        price = float(r.price or 0)
        pd = float(r.paid or 0)
        b["paid"] += pd
        if price > pd:
            b["debt"] += price - pd

    out = []
    total_debt = 0.0
    total_paid_all = 0.0
    for c in clients_list:
        b = agg.get(c.id, {"sessions": set(), "rituals": 0, "debt": 0.0, "paid": 0.0})
        type_full = TYPE_CODE_TO_FULL.get(c.type_code or "", "")
        debt = int(round(b["debt"]))
        total_debt += debt
        total_paid_all += b["paid"]
        out.append({
            "id": c.id,
            "name": c.name,
            "initial": _initial(c.name),
            "status": STATUS_CODE_TO_LABEL.get(c.status_code or "", ""),
            "type": _type_icon(type_full),
            "type_full": type_full,
            "sessions_count": len(b["sessions"]),
            "rituals_count": b["rituals"],
            "debt": debt,
            "barter_count": 0,
            "total_paid": int(round(b["paid"])),
            "photo_url": c.photo_url,
            "person_id": links.get(str(c.id)),
        })
    out.sort(key=lambda x: x["name"])
    return {
        "total": len(out),
        "total_debt": int(round(total_debt)),
        "total_paid_all": int(round(total_paid_all)),
        "clients": out,
    }


@router.get("/arcana/clients/{client_id}")
async def client_dossier(
    client_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)

    await asyncio.to_thread(client_links.ensure_self_link, user_id)
    c = await _clients_repo.find_by_id(client_id, user_id=user_id)
    if not c:
        raise HTTPException(status_code=404, detail="client not found")
    person_link = await asyncio.to_thread(client_links.person_block, user_id, client_id)

    # Load all sessions for this user, filter by client_id (gets TripletEntry with id + amount/paid)
    all_sessions = await _sessions_repo.list_all(user_id)
    my_sessions = [s for s in all_sessions if s.client_id == client_id]
    my_rituals = await _rituals_repo.list_by_client(client_id, user_id)

    debt = 0.0
    total_paid = 0.0
    for s in my_sessions:
        amt = float(s.amount or 0)
        pd = float(s.paid or 0)
        total_paid += pd
        if amt > pd:
            debt += amt - pd
    for r in my_rituals:
        price = float(r.price or 0)
        pd = float(r.paid or 0)
        total_paid += pd
        if price > pd:
            debt += price - pd

    since = None
    for s in my_sessions:
        if s.date and (since is None or s.date < since):
            since = s.date

    history = []
    for s in my_sessions:
        amt = int(round(float(s.amount or 0)))
        pd = int(round(float(s.paid or 0)))
        history.append({
            "id": s.id,
            "date": s.date or None,
            "kind": "session",
            "desc": (s.question[:120] if s.question else "Сеанс"),
            "amount": amt,
            "paid": pd >= amt and amt > 0,
        })
    for r in my_rituals:
        price = int(round(float(r.price or 0)))
        pd = int(round(float(r.paid or 0)))
        history.append({
            "id": r.id,
            "date": r.date.strftime("%Y-%m-%d") if r.date else None,
            "kind": "ritual",
            "desc": (r.name[:120] if r.name else "Ритуал"),
            "amount": price,
            "paid": pd >= price and price > 0,
        })
    history.sort(key=lambda e: e["date"] or "", reverse=True)
    history = history[:20]

    # #154 C4: Работы клиента (все, разбивка на активные/завершённые на фронте)
    try:
        client_works = await _works_repo.list_by_client(client_id, user_id)
    except Exception:
        logger.warning("client works lookup failed", exc_info=True)
        client_works = []
    works_out = [{
        "id": w.id,
        "title": w.title,
        "category": w.category_str or w.category or None,
        "deadline": w.deadline_iso or (w.deadline_str or None),
        "priority": w.priority or None,
        "done": (w.status in _WORK_TERMINAL),
        "status": w.status,
    } for w in client_works]

    type_full = TYPE_CODE_TO_FULL.get(c.type_code or "", "")
    from core.client_object_photos import parse as _parse_objects
    photos = _parse_objects(c.object_photos or "")

    return {
        "id": client_id,
        "name": c.name,
        "initial": _initial(c.name),
        "status": STATUS_CODE_TO_LABEL.get(c.status_code or "", ""),
        "type": _type_icon(type_full),
        "type_full": type_full,
        "contact": c.contact or None,
        "since": since,
        "birthday": await asyncio.to_thread(client_links.effective_birthday, user_id, client_id, c.birthday),
        "request": c.request or None,
        "notes": c.notes or None,
        "photo_url": c.photo_url,
        "photos": photos,
        "person": person_link,
        "stats": {
            # СЕССИИ, не триплеты (триплеты одной сессии = один сеанс), #164.
            "sessions": len({
                s.session_name.strip().lower() if s.session_name else f"solo:{s.id}"
                for s in my_sessions
            }),
            "rituals": len(my_rituals),
            "total_paid": int(round(total_paid)),
            "debt": int(round(debt)),
            "works_active": sum(1 for w in works_out if not w["done"]),
        },
        "history": history,
        "works": works_out,
    }


def _link_error(e: "client_links.LinkError") -> HTTPException:
    status = {"client_not_found": 404, "person_not_found": 404, "person_rejected": 409,
              "person_taken": 409, "already_linked": 409, "self_client": 409,
              "not_linked": 409, "nothing_to_resolve": 422}[e.code]
    return HTTPException(status_code=status, detail=e.code)


def _client_int(client_id: str) -> int:
    try:
        return int(client_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="client_not_found")


@router.get("/arcana/clients/{client_id}/person-candidates")
async def client_person_candidates(client_id: str, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """Подсказка «похожие люди» для связи клиент ↔ человек. Сама ничего не связывает."""
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)
    res = await asyncio.to_thread(client_links.candidates, user_id, _client_int(client_id))
    if res is None:
        raise HTTPException(status_code=404, detail="client_not_found")
    return {
        "linked": res["linked"] and {"id": res["linked"]["id"], "name": res["linked"]["name"]},
        "candidates": [{"id": c["person"]["id"], "name": c["person"]["name"], "score": c["score"],
                        "reasons": c["reasons"], "birthday": c["person"].get("birthday")}
                       for c in res["candidates"]],
    }


@router.post("/arcana/clients/{client_id}/link")
async def client_link_person(client_id: str, body: dict, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)
    try:
        pid = int(body.get("person_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="person_id required")
    try:
        person = await asyncio.to_thread(client_links.link, user_id, _client_int(client_id), pid)
    except client_links.LinkError as e:
        raise _link_error(e)
    return {"ok": True, "person": {"id": person["id"], "name": person["name"]},
            "birthday": person.get("birthday_sync")}


@router.post("/arcana/clients/{client_id}/link/birthday")
async def client_link_birthday(client_id: str, body: dict, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """Конфликт ДР при связи: владелец выбирает, какая дата верна ('client' | 'person')."""
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)
    use = body.get("use")
    if use not in ("client", "person"):
        raise HTTPException(status_code=422, detail="use must be client|person")
    try:
        return {"ok": True, **await asyncio.to_thread(client_links.resolve_birthday, user_id, _client_int(client_id), use)}
    except client_links.LinkError as e:
        raise _link_error(e)


@router.delete("/arcana/clients/{client_id}/link")
async def client_unlink_person(client_id: str, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)
    try:
        await asyncio.to_thread(client_links.unlink, user_id, _client_int(client_id))
    except client_links.LinkError as e:
        raise _link_error(e)
    return {"ok": True}


# ── «Разобрать» (#561): one line at a time, by the owner's tap, with «Вернуть» ──

class MoveToClient(BaseModel):
    fact_id: int


class MoveToPerson(BaseModel):
    field: str
    line: str


class MoveUndo(BaseModel):
    move_id: int


async def _sorting(tg_id: int, client_id: str) -> tuple[str, int]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)
    return user_id, _client_int(client_id)


async def _moved(step):
    try:
        return await step
    except sorting.MoveError as e:
        raise HTTPException(status_code={"not_found": 404}.get(e.code, 409), detail=e.code)
    except sorting.SecretRefused:
        raise HTTPException(status_code=422, detail="secret")


@router.get("/arcana/clients/{client_id}/sort")
async def client_sort(client_id: str, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id, cid = await _sorting(tg_id, client_id)
    return await _moved(sorting.overview(user_id, cid))


@router.post("/arcana/clients/{client_id}/sort/to-client")
async def client_sort_to_client(client_id: str, body: MoveToClient, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id, cid = await _sorting(tg_id, client_id)
    return {"ok": True, "move_id": await _moved(sorting.to_client(user_id, cid, body.fact_id))}


@router.post("/arcana/clients/{client_id}/sort/to-person")
async def client_sort_to_person(client_id: str, body: MoveToPerson, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id, cid = await _sorting(tg_id, client_id)
    return {"ok": True, "move_id": await _moved(sorting.to_person(user_id, cid, body.field, body.line))}


@router.post("/arcana/clients/{client_id}/sort/undo")
async def client_sort_undo(client_id: str, body: MoveUndo, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id, cid = await _sorting(tg_id, client_id)
    await _moved(sorting.undo(user_id, cid, body.move_id))
    return {"ok": True}
