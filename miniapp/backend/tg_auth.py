"""miniapp/backend/tg_auth.py — the signed session cookie of the Mini App.

Slim copy of heylark_auth/tg_auth.py for Nexus × Arcana Mini App.
Only the session part; psycopg grants are not needed here
(auth check = config.allowed_ids, same as initData path).
"""
from __future__ import annotations

from typing import Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

# --- SESSION: stateless signed cookie ---------------------------------------

REMEMBER_MAX_AGE_SECONDS = 2592000  # 30 days
_SESSION_SALT = "heylark.session"
SESSION_COOKIE = "hl_session"



def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret, salt=_SESSION_SALT)


def issue_session(tg_id: int, *, secret: str, remember: bool):
    """Mint a signed session token. Returns (token, max_age)."""
    serializer = _serializer(secret)
    payload = {"tg_id": int(tg_id), "remember": bool(remember)}
    token = serializer.dumps(payload)
    max_age = REMEMBER_MAX_AGE_SECONDS if remember else None
    return token, max_age


def read_session(
    token: str,
    *,
    secret: str,
    max_age_seconds: int = REMEMBER_MAX_AGE_SECONDS,
    now: Optional[int] = None,
) -> Optional[int]:
    """Verify session token and return tg_id, or None."""
    if not token or not isinstance(token, str):
        return None

    serializer = _serializer(secret)
    try:
        if now is None:
            payload = serializer.loads(token, max_age=max_age_seconds)
        else:
            payload, issued_at = serializer.loads(
                token, max_age=None, return_timestamp=True
            )
            issued_epoch = int(issued_at.timestamp())
            if int(now) - issued_epoch > max_age_seconds:
                return None
    except (SignatureExpired, BadSignature, Exception):
        return None

    if not isinstance(payload, dict):
        return None
    tg_id = payload.get("tg_id")
    if not isinstance(tg_id, int):
        return None
    return tg_id
