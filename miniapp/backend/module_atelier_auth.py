"""miniapp/backend/module_atelier_auth.py — the standalone Atelier as a client of Nexus (#415).

It calls `POST /api/modules/atelier/…` with `Authorization: Bearer <NEXUS_ATELIER_TOKEN>` (its NEXUS_TOKEN). The gate is
attached only to those routes. Closed by default: no token, one shorter than 32 characters, equal to any other service
token, or an owner outside ALLOWED_TELEGRAM_IDS → every request is 401. More than 10 wrong tokens per IP a minute → 429.
Neither the token nor a body goes to the log.
"""
from __future__ import annotations

import hmac
import logging
from typing import Optional

from fastapi import Header, HTTPException, Request, Response

from core.config import config
from miniapp.backend.cats_read_auth import MIN_TOKEN_LEN, FailureLimiter, _bearer, client_ip

logger = logging.getLogger("miniapp.module_atelier_auth")

_limiter = FailureLimiter()


def _other_tokens() -> set:
    return {value for name, value in vars(config).items()
            if name.endswith("_token") and name != "nexus_atelier_token" and isinstance(value, str) and value}


def _enabled() -> bool:
    tok = config.nexus_atelier_token or ""
    return (len(tok) >= MIN_TOKEN_LEN and tok not in _other_tokens()
            and bool(config.nexus_atelier_owner_tg_id) and config.nexus_atelier_owner_tg_id in config.allowed_ids)


async def module_atelier_gate(request: Request, response: Response, authorization: Optional[str] = Header(None)) -> None:
    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    wait = _limiter.retry_after(ip)
    if wait:
        logger.warning("module atelier: too many bad attempts from %s, retry in %ss", ip, wait)
        raise HTTPException(status_code=429, detail="too many failed attempts", headers={"Retry-After": str(wait)})
    token = _bearer(authorization or "")
    expected = (config.nexus_atelier_token or "") if _enabled() else ""
    ok = bool(token) and bool(expected) and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    if not ok:
        _limiter.record_failure(ip)
        logger.warning("module atelier: bad or missing bearer from %s (feature %s)", ip, "on" if _enabled() else "off")
        raise HTTPException(status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"})
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
