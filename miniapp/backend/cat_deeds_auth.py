"""The token of the cat app (ADR-0080): CAT_DEEDS_TOKEN, only /api/module/v1/cat-reminders/* and GET /api/module/v1/cat-owner.

It must differ from every other token of the config: a match shuts these routes. Missing or wrong: 401, no fall back to
initData or a cookie. Its own window of bad attempts (429). hmac.compare_digest; the token never reaches a log.
"""
from __future__ import annotations

import hmac
import logging
from dataclasses import fields
from typing import Optional

from fastapi import Header, HTTPException, Request, Response

from core.config import config
from miniapp.backend.cats_read_auth import MIN_TOKEN_LEN, FailureLimiter, _bearer, client_ip

logger = logging.getLogger("miniapp.cat_deeds_auth")

_limiter = FailureLimiter()


def _enabled() -> bool:
    tok = config.cat_deeds_token or ""
    others = {getattr(config, f.name) for f in fields(config) if f.name.endswith("_token") and f.name != "cat_deeds_token"}
    others.add(config.nexus_atelier_token)                  # named: every service gate refuses it (test_modules_atelier)
    return (len(tok) >= MIN_TOKEN_LEN
            and tok not in others
            and bool(config.cat_deeds_owner_tg_id)
            and config.cat_deeds_owner_tg_id in config.allowed_ids)


async def cat_deeds_gate(request: Request, response: Response, authorization: Optional[str] = Header(None)) -> int:
    """The tg_id of the owner the reminder is made for."""
    ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
    wait = _limiter.retry_after(ip)
    if wait:
        logger.warning("cat deeds: too many bad attempts, retry in %ss", wait)
        raise HTTPException(status_code=429, detail="too many failed attempts", headers={"Retry-After": str(wait)})
    token = _bearer(authorization or "")
    expected = (config.cat_deeds_token or "") if _enabled() else ""
    ok = bool(token) and bool(expected) and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    if not ok:
        _limiter.record_failure(ip)
        logger.warning("cat deeds: bad or missing bearer (feature %s)", "on" if _enabled() else "off")
        raise HTTPException(status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"})
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return int(config.cat_deeds_owner_tg_id)
