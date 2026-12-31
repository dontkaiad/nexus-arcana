"""miniapp/backend/routes/mcp_memory_write.py — запись в Память и отмена для MCP-сервера kai-mcp (ADR-0049).

Три маршрута под шлюзом `mcp_memory_write_gate` (Bearer обязателен), всё в теле запроса:
  • `POST /api/mcp/memory/remember` — проверить поля, найти человека или кота, записать (core.mcp_memory.remember). LLM нет;
  • `POST /api/mcp/memory/undo` — отменить запись ЭТОГО токена не старше 7 дней (core.mcp_memory.undo_write — та же функция,
    что у кнопки «Отменить» в боте).
  • `POST /api/mcp/memory/propose` — наблюдение (ADR-0050): факт о владелице, который агент вывел сам. Всегда pending,
    владелице уходит «🔎 Claude заметил: … Верно?» с кнопками «Да» / «Нет» (решает core.mcp_memory.decide_observation).
Тексты фактов не попадают ни в журнал, ни в алерты, ни в ответ: при ошибке пишется только тип исключения; в лог-группу
уходят тип и id. Владелице в её личный чат приходит «🧠 Claude запомнил: …» с кнопкой.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import mcp_memory as rules
from core import memory_clash, memory_proposal_ui
from core.bot_notify import notify_user
from core.config import config
from core.mcp_tasks import DailyLimiter
from core.memory_mcp_scope import TrustedScope
from core.user_manager import get_user_id
from miniapp.backend.auth import current_user_id
from miniapp.backend.mcp_memory_write_auth import mcp_memory_write_gate

logger = logging.getLogger("miniapp.mcp_memory_write")

router = APIRouter()

_remember_limiter = DailyLimiter(rules.REMEMBER_LIMIT_PER_DAY)
_undo_limiter = DailyLimiter(rules.UNDO_LIMIT_PER_DAY)
_propose_limiter = DailyLimiter(rules.PROPOSE_LIMIT_PER_DAY)

_UNDO_STATUS = {"not_found": 404, "expired": 410, "changed_since": 409}


class RememberBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact: str = Field(min_length=1, max_length=rules.FACT_MAX + 50)     # точную проверку делает rules.clean_fact
    about: str = Field(min_length=1, max_length=rules.ABOUT_MAX + 50)
    person_id: Optional[int] = Field(default=None, ge=1)
    cat_id: Optional[int] = Field(default=None, ge=1)
    category: Optional[str] = Field(default=None, max_length=60)


class ProposeBody(BaseModel):
    """Наблюдение только о владелице: ни person_id, ни cat_id в теле нет. `about` по умолчанию «я»; другое имя — отказ кодом."""
    model_config = ConfigDict(extra="forbid")
    fact: str = Field(min_length=1, max_length=rules.FACT_MAX + 50)
    about: str = Field(default="я", min_length=1, max_length=rules.ABOUT_MAX + 50)
    category: Optional[str] = Field(default=None, max_length=60)


class UndoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    undo_id: int = Field(ge=1)


def _http(e: rules.McpMemoryError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=e.detail())


async def _tell_owner(tg_id: int, text: str, markup: Optional[dict] = None) -> None:
    try:
        await notify_user(tg_id, text, "nexus", reply_markup=markup)
    except Exception as e:  # noqa: BLE001
        logger.warning("mcp memory notify failed (%s)", type(e).__name__)


async def _owner(tg_id: int) -> str:
    user_id = await get_user_id(tg_id)
    if not user_id:
        raise HTTPException(status_code=409, detail={"code": "no_owner", "message": "owner is not configured"})
    return user_id


def _daily(limiter: DailyLimiter) -> None:
    wait = limiter.reserve()
    if wait:
        raise HTTPException(status_code=429, detail="daily limit", headers={"Retry-After": str(wait)})


@router.post("/mcp/memory/remember", dependencies=[Depends(mcp_memory_write_gate)])
async def mcp_memory_remember(body: RememberBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    scope = TrustedScope.from_setting(config.mcp_memory_write_topics)
    _daily(_remember_limiter)
    try:
        res = await rules.remember(user_id, fact=body.fact, about=body.about, person_id=body.person_id,
                                   cat_id=body.cat_id, category=body.category, scope=scope)
    except rules.McpMemoryError as e:
        _remember_limiter.release()
        raise _http(e)
    except Exception as e:  # noqa: BLE001 — в журнал только тип: текст ошибки SQLAlchemy несёт параметры, то есть факт
        _remember_limiter.release()
        logger.warning("mcp memory remember failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "memory is unavailable"})
    if res["undo_id"] is None:                                        # unknown outcome, or the Atelier had it already
        return rules.public(res)
    markup = rules.undo_keyboard(res["undo_id"])
    if res.get("proposal_id"):
        markup["inline_keyboard"] += memory_proposal_ui.rows(res["proposal_id"], ask=True)
    await _tell_owner(tg_id, rules.chat_text(res["fact"], res["about"], res["status"], duplicate=res.get("duplicate", False),
                                            similar_to=res.get("similar_to"), old_fact=res.get("old_fact", ""),
                                            merged=res.get("merged", False)), markup)
    await rules.send_alert(rules.alert_written(res["id"], res["status"]))
    if res["status"] == "saved" and not res.get("duplicate") and (res.get("merged") or not res.get("updated")) and not res.get("domain"):
        memory_clash.later(tg_id, user_id, res["id"])
    return rules.public(res)


@router.post("/mcp/memory/undo", dependencies=[Depends(mcp_memory_write_gate)])
async def mcp_memory_undo(body: UndoBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    _daily(_undo_limiter)
    try:
        res = await rules.undo_write(user_id, body.undo_id, TrustedScope.from_setting(config.mcp_memory_write_topics))
    except Exception as e:  # noqa: BLE001
        _undo_limiter.release()
        logger.warning("mcp memory undo failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "undo_failed", "message": "memory is unavailable"})
    outcome = res["outcome"]
    if outcome in _UNDO_STATUS:
        _undo_limiter.release()
        raise HTTPException(status_code=_UNDO_STATUS[outcome], detail={"code": outcome, "message": rules.UNDO_WORDS[outcome]})
    if outcome == "already_undone":
        _undo_limiter.release()
        return {"status": "already_undone", "id": res["memory_id"]}
    await _tell_owner(tg_id, rules.undo_chat_text(res["memory_id"]))
    await rules.send_alert(rules.alert_undone(res["memory_id"]))
    return {"status": "undone", "id": res["memory_id"]}


@router.post("/mcp/memory/propose", dependencies=[Depends(mcp_memory_write_gate)])
async def mcp_memory_propose(body: ProposeBody, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    scope = TrustedScope.from_setting(config.mcp_memory_write_topics)
    _daily(_propose_limiter)
    try:
        res = await rules.propose(user_id, fact=body.fact, about=body.about, category=body.category, scope=scope)
    except rules.McpMemoryError as e:                      # в том числе already_rejected / already_pending / already_known
        _propose_limiter.release()
        raise _http(e)
    except Exception as e:  # noqa: BLE001 — в журнал только тип: текст ошибки SQLAlchemy несёт параметры, то есть факт
        _propose_limiter.release()
        logger.warning("mcp memory propose failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail={"code": "write_failed", "message": "memory is unavailable"})
    await _tell_owner(tg_id, rules.observation_text(res["fact"]), rules.observation_keyboard(res["id"]))
    await rules.send_alert(rules.alert_proposed(res["id"]))
    return rules.public(res)
