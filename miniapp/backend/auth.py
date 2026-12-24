"""miniapp/backend/auth.py — Telegram WebApp initData validation."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from typing import List, Optional
from urllib.parse import parse_qsl

from fastapi import Cookie, Header, HTTPException, Request

from core.config import config
from core.user_manager import get_user_id
from miniapp.backend import tg_auth

logger = logging.getLogger("miniapp.auth")

# TTL initData в секундах. Переопределяется env-переменной MINIAPP_INIT_DATA_TTL
# (удобно в dev поставить большое значение, чтобы не обновлять токен каждые 24ч).
try:
    INIT_DATA_TTL = int(os.getenv("MINIAPP_INIT_DATA_TTL") or 24 * 3600)
except ValueError:
    INIT_DATA_TTL = 24 * 3600


def _hmac_matches(data_check_string: str, received_hash: str, bot_token: str) -> bool:
    """Проверить HMAC для одного токена бота."""
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, received_hash)


def verify_init_data(init_data: str, extra_tokens: Optional[List[str]] = None) -> int:
    """Validate Telegram WebApp initData, return tg_id. Raise ValueError on failure.

    Spec: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app

    Проверяется против nexus-токена И arcana-токена — Mini App открывается из обоих ботов.
    extra_tokens используется в тестах для передачи фейковых токенов без патча конфига.
    """
    if not init_data:
        raise ValueError("empty init_data")

    # parse_qsl preserves Telegram's URL-encoded form exactly
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    data = dict(pairs)
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise ValueError("no hash in init_data")

    data_check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data.keys()))

    # Собираем токены: nexus обязателен, arcana опционален (может быть пустым)
    if extra_tokens is not None:
        tokens = [t for t in extra_tokens if t]
    else:
        tokens = [t for t in [config.nexus.tg_token, config.arcana.tg_token] if t]

    if not any(_hmac_matches(data_check_string, received_hash, t) for t in tokens):
        raise ValueError("hash mismatch")

    auth_date_raw = data.get("auth_date", "0")
    try:
        auth_date = int(auth_date_raw)
    except ValueError:
        raise ValueError("bad auth_date")
    if time.time() - auth_date > INIT_DATA_TTL:
        raise ValueError("init_data expired")

    user_raw = data.get("user")
    if not user_raw:
        raise ValueError("no user in init_data")
    try:
        user = json.loads(user_raw)
        tg_id = int(user["id"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
        raise ValueError(f"bad user json: {e}")

    return tg_id


async def has_account(tg_id: int) -> bool:
    """Does this telegram account have a user record."""
    return bool(await get_user_id(tg_id))


async def _require_account(tg_id: int) -> int:
    """An allowed telegram account with no user record owns nothing: it is stopped here, before any route."""
    if not await has_account(tg_id):
        logger.warning("no user record for tg_id=%s", tg_id)
        raise HTTPException(status_code=403, detail="forbidden")
    return tg_id


async def current_user_id(
    x_telegram_init_data: Optional[str] = Header(None, alias="X-Telegram-Init-Data"),
    hl_session: Optional[str] = Cookie(None),
    request: Request = None,  # type: ignore[assignment]  # None — прямой вызов в тестах
) -> int:
    """FastAPI dependency: validate tg_id from X-Telegram-Init-Data header or hl_session cookie.

    Служебный доступ: только если шлюз `cats_read_gate` (подключён лишь к двум GET /api/cats) или `mcp_read_gate`
    (подключён лишь к двум GET) или `mcp_write_gate` (лишь к двум POST /api/mcp/tasks…) или `mcp_practice_gate` (лишь к POST /api/mcp/practice) уже проверил Bearer-токен, он кладёт владельца в request.state.
    Больше нигде эти поля не выставляются."""
    if request is not None:
        owner = (getattr(request.state, "cats_read_owner", None)
                 or getattr(request.state, "mcp_read_owner", None)
                 or getattr(request.state, "mcp_write_owner", None)
                 or getattr(request.state, "mcp_practice_owner", None)
                 or getattr(request.state, "mcp_memory_owner", None)
                 or getattr(request.state, "mcp_memory_write_owner", None)
                 or getattr(request.state, "mcp_notes_owner", None)
                 or getattr(request.state, "mcp_obraz_owner", None)
                 or getattr(request.state, "mcp_obraz_write_owner", None)
                 or getattr(request.state, "mcp_lists_owner", None))
        if owner:
            return await _require_account(int(owner))
    if x_telegram_init_data:
        try:
            tg_id = verify_init_data(x_telegram_init_data)
        except ValueError as e:
            logger.warning("init_data validation failed: %s", e)
            raise HTTPException(status_code=401, detail=f"invalid init_data: {e}")
        if tg_id not in config.allowed_ids:
            logger.warning("owner check failed: tg_id=%s not in allowed_ids", tg_id)
            raise HTTPException(status_code=403, detail="forbidden")
        return await _require_account(tg_id)

    if hl_session and config.session_secret:
        tg_id = tg_auth.read_session(hl_session, secret=config.session_secret)
        if tg_id is not None:
            if tg_id not in config.allowed_ids:
                logger.warning("cookie auth: tg_id=%s not in allowed_ids", tg_id)
                raise HTTPException(status_code=403, detail="forbidden")
            return await _require_account(tg_id)
        logger.warning("invalid or expired hl_session cookie")

    raise HTTPException(status_code=401, detail="missing or invalid auth")
