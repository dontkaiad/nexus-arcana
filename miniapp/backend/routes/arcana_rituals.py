"""miniapp/backend/routes/arcana_rituals.py — GET /api/arcana/rituals, /{id}.

Ритуалы — чтение через PG (vertical slice). Клиентская атрибуция недоступна:
PG-ритуалы имеют client_id=NULL пока клиенты не мигрированы (см. rituals_tables.py).
"""
from __future__ import annotations

import logging
from datetime import timezone, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from arcana.repos.pg_rituals_repo import (
    PgRitualsRepo,
    CODE_TO_GOAL,
    CODE_TO_PLACE,
    CODE_TO_RESULT,
    CODE_TO_TYPE,
)
from core.user_manager import get_user_id

from miniapp.backend.auth import current_user_id
from miniapp.backend._helpers import today_user_tz
from miniapp.backend.routes._arcana_common import parse_supplies, split_lines
from miniapp.backend.routes._owned import require_identity, require_own

logger = logging.getLogger("miniapp.arcana.rituals")

router = APIRouter()
_rituals_repo = PgRitualsRepo()

# Reverse map для ?goal= фильтра: display label → PG code
_GOAL_LABEL_TO_CODE = {v: k for k, v in CODE_TO_GOAL.items()}


def _date_str(dt, tz_offset: int) -> Optional[str]:
    if not dt:
        return None
    local = dt.astimezone(timezone(timedelta(hours=tz_offset)))
    return local.date().isoformat()


def _ritual_brief(r, tz_offset: int) -> dict:
    goal_d = CODE_TO_GOAL.get(r.goal or "") or None
    return {
        "id": r.id,
        "name": r.name,
        "goal": goal_d,
        "goals": [goal_d] if goal_d else [],
        "place": CODE_TO_PLACE.get(r.place or "") or None,
        "date": _date_str(r.date, tz_offset),
        "type": CODE_TO_TYPE.get(r.type_code or "") or None,
        "client": "Личный",
        "client_id": None,
        "result": CODE_TO_RESULT.get(r.result or "unverified", "⏳ Не проверено"),
        "price": int(r.price) if r.price else 0,
        "paid": int(r.paid) if r.paid else 0,
        # #8: Долг / Источник оплаты / что за бартер — как в 🃏 Раскладах (#7)
        "debt": max(0, (int(r.price) if r.price else 0) - (int(r.paid) if r.paid else 0)),
        "source": r.payment_source or None,
        "barter_what": r.barter_what or None,
        # #10: плановая Работа, из которой вырос ритуал (rituals.work_id → works).
        # work_title заполняется только в detail-пути (find_by_id) — в списке None.
        "from_work": ({"id": r.work_id, "title": r.work_title}
                      if getattr(r, "work_id", None) and getattr(r, "work_title", None)
                      else None),
        # #8: расходники списаны из инвентаря после ритуала
        "consumables_written_off": bool(getattr(r, "consumables_written_off", None)),
    }


# #153: статус-фильтр по результату — паритет с сессиями (⏳ vs ✅).
#   unverified — outcome не проставлен; verified — любой проставленный итог.
_RITUAL_UNVERIFIED = (None, "", "unverified")


@router.get("/arcana/rituals")
async def list_rituals(
    tg_id: int = Depends(current_user_id),
    goal: Optional[str] = Query(None, description="фильтр по Цели, напр. '🛡️ Защита'"),
    client_id: Optional[str] = Query(None),
    result: Optional[str] = Query(None, description="unverified|verified (#153)"),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)
    _, tz_offset = await today_user_tz(tg_id)

    try:
        entries = await _rituals_repo.list_all(user_id)
    except Exception as e:
        logger.warning("rituals list_all failed: %s", e)
        return {"total": 0, "rituals": [], "counts": {"unverified": 0, "verified": 0}}

    goal_code = _GOAL_LABEL_TO_CODE.get(goal) if goal else None
    result = result if result in ("unverified", "verified") else None

    def _passes_result(r) -> bool:
        is_unv = r.result in _RITUAL_UNVERIFIED
        return is_unv if result == "unverified" else (not is_unv)

    counts = {"unverified": 0, "verified": 0}
    items: list = []
    for r in entries:
        # client_id filter: PG rituals have NULL client_id until clients migrate
        if client_id and r.client_id != client_id:
            continue
        if goal_code and r.goal != goal_code:
            continue
        if r.result in _RITUAL_UNVERIFIED:
            counts["unverified"] += 1
        else:
            counts["verified"] += 1
        if result and not _passes_result(r):
            continue
        items.append(_ritual_brief(r, tz_offset))

    return {"total": len(items), "rituals": items, "counts": counts}


@router.get("/arcana/rituals/{ritual_id}")
async def ritual_detail(
    ritual_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("ritual", ritual_id, user_id)
    _, tz_offset = await today_user_tz(tg_id)
    try:
        r = await _rituals_repo.find_by_id(ritual_id, user_id)
    except Exception:
        raise HTTPException(status_code=404, detail="ritual not found")
    if not r:
        raise HTTPException(status_code=404, detail="ritual not found")

    goal_d = CODE_TO_GOAL.get(r.goal or "") or None
    supplies, supplies_total = parse_supplies(r.consumables or "")
    structure = split_lines(r.structure or "")

    # #84: расклады-просмотры, привязанные к этому ритуалу (sessions.ritual_id).
    linked_sessions: list = []
    try:
        from arcana.repos.pg_sessions_repo import PgSessionsRepo
        trips = await PgSessionsRepo().list_by_ritual(str(r.id), user_id)
        seen: set = set()
        for t in sorted(trips, key=lambda x: x.date or "", reverse=True):
            name = t.session_name or t.question or "Расклад"
            key = (name, t.date)
            if key in seen:
                continue
            seen.add(key)
            linked_sessions.append({"id": t.id, "name": name, "date": t.date or None})
    except Exception:
        logger.warning("ritual linked-sessions lookup failed", exc_info=True)

    return {
        "id": r.id,
        "name": r.name,
        "client": "Личный",
        "client_id": None,
        "question": None,
        "goal": goal_d,
        "goals": [goal_d] if goal_d else [],
        "place": CODE_TO_PLACE.get(r.place or "") or None,
        "date": _date_str(r.date, tz_offset),
        "type": CODE_TO_TYPE.get(r.type_code or "") or None,
        "price": int(r.price) if r.price else 0,
        "paid": int(r.paid) if r.paid else 0,
        "debt": max(0, (int(r.price) if r.price else 0) - (int(r.paid) if r.paid else 0)),
        "source": r.payment_source or None,
        "barter_what": r.barter_what or None,
        "time_min": r.time_min,
        "supplies": supplies,
        "supplies_total": supplies_total,
        "offerings": r.offerings or None,
        "powers": r.powers or None,
        "structure": structure,
        "notes": r.notes or None,
        "result": CODE_TO_RESULT.get(r.result or "unverified", "⏳ Не проверено"),
        "photo_url": r.photo_url or None,
        "from_work": ({"id": r.work_id, "title": r.work_title or "Работа"}
                      if getattr(r, "work_id", None) else None),
        "consumables_written_off": bool(getattr(r, "consumables_written_off", None)),
        # #84: расклады-просмотры до/после этого ритуала
        "linked_sessions": linked_sessions,
    }
