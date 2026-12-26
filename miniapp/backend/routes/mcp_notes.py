"""miniapp/backend/routes/mcp_notes.py — идеи в Заметки для MCP-сервера kai-mcp (ADR-0050).

Три маршрута под шлюзом `mcp_notes_gate` (Bearer обязателен, отдельный токен), всё в теле запроса:
  • `POST /api/mcp/notes/idea` — записать идею: заметка Nexus с существующим тегом «идея» (core.mcp_ideas.add_idea). LLM нет;
  • `POST /api/mcp/notes/ideas` — последние идеи: id, текст, дата, теги; архивные не отдаются;
  • `POST /api/mcp/notes/idea/undo` — отменить идею ЭТОГО токена не старше 7 дней (core.mcp_ideas.undo_idea — та же функция,
    что у кнопки «Отменить» в боте).
Тексты идей не попадают ни в журнал, ни в алерты: при ошибке пишется только тип исключения; в лог-группу уходят тип и id.
Владелице в её личный чат приходит «💡 Claude записал идею: …» с кнопкой.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import mcp_ideas as ideas
from core.bot_notify import notify_user
from core.mcp_memory import McpMemoryError
from core.mcp_tasks import DailyLimiter
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id
from miniapp.backend.mcp_notes_auth import mcp_notes_gate

logger = logging.getLogger("miniapp.mcp_notes")

router = APIRouter()

_add_limiter = DailyLimiter(ideas.IDEA_LIMIT_PER_DAY)
_undo_limiter = DailyLimiter(ideas.IDEA_UNDO_LIMIT_PER_DAY)
_list_limiter = DailyLimiter(ideas.IDEA_LIST_LIMIT_PER_DAY)

_UNDO_STATUS = {"not_found": 404, "expired": 410, "changed": 409}


class IdeaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=ideas.IDEA_MAX + 50)         # точную проверку делает ideas.clean_idea
    tags: Optional[List[str]] = Field(default=None, max_length=ideas.TAGS_MAX + 5)


class ListBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: Optional[int] = None


class UndoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    undo_id: int = Field(ge=1)


def _http(e: McpMemoryError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=e.detail())


async def _tell_owner(tg_id: int, text: str, markup: Optional[dict] = None) -> None:
    try:
        await notify_user(tg_id, text, "nexus", reply_markup=markup)
    except Exception as e:  # noqa: BLE001
        logger.warning("mcp notes notify failed (%s)", type(e).__name__)


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=409, detail={"code": "no_owner", "message": "owner is not configured"})
    return user_id


def _daily(limiter: DailyLimiter) -> None:
    wait = limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="daily limit", headers={"Retry-After": str(wait)})


@router.post("/mcp/notes/idea", dependencies=[Depends(mcp_notes_gate)])
async def mcp_idea_add(body: IdeaBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_add_limiter)
    try:
        res = await ideas.add_idea(user_id, tg_id, text=body.text, tags=body.tags)
    except McpMemoryError as e:
        _add_limiter.release()
        raise _http(e)
    except Exception as e:  # noqa: BLE001 — в журнал только тип: текст ошибки SQLAlchemy несёт параметры, то есть идею
        _add_limiter.release()
        logger.warning("mcp idea add failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "notes are unavailable"})
    await _tell_owner(tg_id, ideas.chat_text(res["text"]), ideas.undo_keyboard(res["undo_id"]))
    await ideas.send_alert(ideas.alert_written(res["id"]))
    return ideas.public(res)


@router.post("/mcp/notes/ideas", dependencies=[Depends(mcp_notes_gate)])
async def mcp_idea_list(body: ListBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_list_limiter)
    try:
        items = await ideas.list_ideas(user_id, body.limit)
    except McpMemoryError as e:
        _list_limiter.release()
        raise _http(e)
    except Exception as e:  # noqa: BLE001
        _list_limiter.release()
        logger.warning("mcp idea list failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "read_failed", "message": "notes are unavailable"})
    return {"ideas": items}


@router.post("/mcp/notes/idea/undo", dependencies=[Depends(mcp_notes_gate)])
async def mcp_idea_undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_undo_limiter)
    try:
        res = await ideas.undo_idea(user_id, body.undo_id)
    except Exception as e:  # noqa: BLE001
        _undo_limiter.release()
        logger.warning("mcp idea undo failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "undo_failed", "message": "notes are unavailable"})
    outcome = res["outcome"]
    if outcome in _UNDO_STATUS:
        _undo_limiter.release()
        raise HTTPException(status_code=_UNDO_STATUS[outcome], detail={"code": outcome, "message": ideas.UNDO_WORDS[outcome]})
    if outcome == "already_undone":
        _undo_limiter.release()
        return {"status": "already_undone", "id": res["note_id"]}
    await _tell_owner(tg_id, ideas.undo_chat_text(res["note_id"]))
    await ideas.send_alert(ideas.alert_undone(res["note_id"]))
    return {"status": "undone", "id": res["note_id"]}
