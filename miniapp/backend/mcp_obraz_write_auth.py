"""miniapp/backend/mcp_obraz_write_auth.py — wardrobe changes for kai-mcp (#414, by the pattern of mcp_notes_auth).

kai-mcp calls the `POST /api/mcp/obraz/write/…` routes with `Authorization: Bearer <MCP_OBRAZ_WRITE_TOKEN>`. The gate
`mcp_obraz_write_gate` is attached ONLY to those routes. Bearer is REQUIRED: initData or a cookie never opens them.
  • no header, another scheme → 401;
  • a wrong token → 401 and a failed attempt per IP: more than 10 in 60 seconds → 429 (for the right token too);
  • the right token → the request runs as MCP_OBRAZ_WRITE_OWNER_TG_ID.
Reading and writing the wardrobe are different rights: the token equals no other service token (the wardrobe read token
included), else the gate is off, and every other MCP gate refuses this token. hmac.compare_digest, the token only from the
environment, never in logs; neither is the body (only the IP on a refusal).
"""
from __future__ import annotations

import hmac
import logging
from typing import Optional

from fastapi import Header, HTTPException, Request, Response

from core.config import config
from miniapp.backend.cats_read_auth import MIN_TOKEN_LEN, FailureLimiter, _bearer, client_ip

logger = logging.getLogger("miniapp.mcp_obraz_write_auth")

_limiter = FailureLimiter()


def _enabled() -> bool:
    tok = config.mcp_obraz_write_token or ""
    return (len(tok) >= MIN_TOKEN_LEN
            and tok not in {config.nexus_atelier_token or "",                                      # токены служебных шлюзов не взаимозаменяемы
                config.cats_read_token or "", config.sitter_lists_token or "", config.care_write_token or "",
                config.care_period_token or "", config.cats_write_token or "", config.booking_service_token or "",
                config.mcp_read_token or "", config.mcp_write_token or "", config.mcp_practice_token or "",
                config.mcp_memory_read_token or "", config.mcp_memory_write_token or "", config.mcp_obraz_read_token or "",
                config.mcp_notes_token or "", config.mcp_lists_token or "",
            }
            and bool(config.mcp_obraz_write_owner_tg_id)
            and config.mcp_obraz_write_owner_tg_id in config.allowed_ids)


async def mcp_obraz_write_gate(request: Request, response: Response, authorization: Optional[str] = Header(None)) -> None:
    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    wait = _limiter.retry_after(ip)
    if wait:
        logger.warning("mcp obraz write: too many bad attempts from %s, retry in %ss", ip, wait)
        raise HTTPException(status_code=429, detail="too many failed attempts", headers={"Retry-After": str(wait)})
    token = _bearer(authorization or "")
    expected = (config.mcp_obraz_write_token or "") if _enabled() else ""
    ok = bool(token) and bool(expected) and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    if not ok:
        _limiter.record_failure(ip)
        logger.warning("mcp obraz write: bad or missing bearer from %s (feature %s)", ip, "on" if _enabled() else "off")
        raise HTTPException(status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"})
    request.state.mcp_obraz_write_owner = int(config.mcp_obraz_write_owner_tg_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
