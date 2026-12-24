"""miniapp/backend/mcp_notes_auth.py — идеи в Заметки для kai-mcp (ADR-0050, по образцу mcp_memory_write_auth).

kai-mcp ходит в `POST /api/mcp/notes/idea`, `/ideas` и `/idea/undo` с `Authorization: Bearer <MCP_NOTES_TOKEN>`. Шлюз `mcp_notes_gate`
подключён ТОЛЬКО к этим трём маршрутам. Bearer ОБЯЗАТЕЛЕН: по initData или cookie маршрут не открывается.
  • нет заголовка, другая схема, не Bearer → 401;
  • неверный токен → 401 и неверная попытка в окне по IP: больше 10 за 60 секунд → 429 (и верному токену тоже);
  • верный токен → запрос идёт от имени MCP_NOTES_OWNER_TG_ID.
Заметки и Память — разные права: токен не равен ни одному другому служебному (включая оба токена Памяти), иначе шлюз выключен,
и остальные MCP-шлюзы этот токен тоже не принимают. hmac.compare_digest, токен только из окружения, в логи не попадает; в логи
не попадает и тело запроса (только IP при отказе).
"""
from __future__ import annotations

import hmac
import logging
from typing import Optional

from fastapi import Header, HTTPException, Request, Response

from core.config import config
from miniapp.backend.cats_read_auth import MIN_TOKEN_LEN, FailureLimiter, _bearer, client_ip

logger = logging.getLogger("miniapp.mcp_notes_auth")

_limiter = FailureLimiter()


def _enabled() -> bool:
    tok = config.mcp_notes_token or ""
    return (len(tok) >= MIN_TOKEN_LEN
            and tok not in {config.nexus_atelier_token or "",                                      # токены служебных шлюзов не взаимозаменяемы
                config.cats_read_token or "", config.sitter_lists_token or "", config.care_write_token or "",
                config.care_period_token or "", config.cats_write_token or "", config.booking_service_token or "",
                config.mcp_read_token or "", config.mcp_write_token or "", config.mcp_practice_token or "",
                config.mcp_memory_read_token or "", config.mcp_memory_write_token or "", config.mcp_obraz_read_token or "", config.mcp_obraz_write_token or "", config.mcp_lists_token or "",
            }
            and bool(config.mcp_notes_owner_tg_id)
            and config.mcp_notes_owner_tg_id in config.allowed_ids)


async def mcp_notes_gate(request: Request, response: Response, authorization: Optional[str] = Header(None)) -> None:
    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    wait = _limiter.retry_after(ip)
    if wait:
        logger.warning("mcp notes: too many bad attempts from %s, retry in %ss", ip, wait)
        raise HTTPException(status_code=429, detail="too many failed attempts", headers={"Retry-After": str(wait)})
    token = _bearer(authorization or "")
    expected = (config.mcp_notes_token or "") if _enabled() else ""
    ok = bool(token) and bool(expected) and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    if not ok:
        _limiter.record_failure(ip)
        logger.warning("mcp notes: bad or missing bearer from %s (feature %s)", ip, "on" if _enabled() else "off")
        raise HTTPException(status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"})
    request.state.mcp_notes_owner = int(config.mcp_notes_owner_tg_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
