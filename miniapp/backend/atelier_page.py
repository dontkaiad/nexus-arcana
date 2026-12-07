"""miniapp/backend/atelier_page.py — atelier.heylark.dev: one static page behind the shared login.

Served like booking.heylark.dev (a single HTML file from this process, no build step), but with a page-level
gate: this is a plain website, not a Telegram Mini App, so the hl_session cookie is there on the first request.
The data itself is protected separately by /api/obraz (current_user_id).
"""
from __future__ import annotations

import pathlib
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response

from core.config import config
from miniapp.backend import tg_auth
from miniapp.backend.routes.login import is_safe_next

ATELIER_PAGE = pathlib.Path(__file__).parent / "atelier_web" / "index.html"
_HOME = "https://atelier.heylark.dev/"


def _host(request: Request) -> str:
    return (request.headers.get("host", "") or "").split(":")[0].lower()


def is_atelier_host(request: Request) -> bool:
    return _host(request).startswith("atelier.")


def atelier_root(request: Request) -> Response:
    """Owner → the page; no session → login.heylark.dev and back; someone else's session → 403."""
    token = request.cookies.get(tg_auth.SESSION_COOKIE)
    tg_id = tg_auth.read_session(token, secret=config.session_secret) if token and config.session_secret else None
    if tg_id is None:
        # The next URL is built with https here: behind Caddy this process only sees plain http.
        target = f"https://{_host(request)}/"
        target = target if is_safe_next(target) else _HOME
        return RedirectResponse(f"{config.login_base_url}/?next={quote(target, safe='')}", status_code=307,
                                headers={"Cache-Control": "no-store"})
    if tg_id not in config.allowed_ids:
        return PlainTextResponse("Нет доступа.", status_code=403)
    return FileResponse(str(ATELIER_PAGE), headers={"Cache-Control": "no-cache, must-revalidate"})
