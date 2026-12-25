"""miniapp/backend/atelier_page.py — atelier.heylark.dev: the dashboard page behind the shared login.

The UI is the second page of the Mini App's Vite build (miniapp/frontend/atelier.html → dist/atelier.html, hashed
bundles in dist/assets served by the static mount). Unlike the Mini App it has a page-level gate: this is a plain
website, so the hl_session cookie is there on the first request. The data is protected separately by /api/obraz.
"""
from __future__ import annotations

import pathlib
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response

from core.config import config
from miniapp.backend import tg_auth
from miniapp.backend.routes.login import is_safe_next

ATELIER_PAGE_NAME = "atelier.html"
ATELIER_PAGE = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "dist" / ATELIER_PAGE_NAME
_HOME = "https://atelier.heylark.dev/"
# every host of this process asks for the same icon names; the Atelier ones are built into dist/atelier/
ATELIER_ICONS = ("favicon.svg", "favicon.ico", "apple-touch-icon.png", "android-chrome-192.png",
                 "android-chrome-512.png")


def _host(request: Request) -> str:
    return (request.headers.get("host", "") or "").split(":")[0].lower()


def is_atelier_host(request: Request) -> bool:
    return _host(request).startswith("atelier.")


def moved() -> bool:
    """The wardrobe lives in the standalone Atelier (`ATELIER_BACKEND=api`): the tables here are frozen."""
    return config.atelier_backend == "api"


def new_url() -> str:
    return (config.atelier_public_url.rstrip("/") or _HOME.rstrip("/")) + "/"


def closed_when_moved() -> None:
    """A router dependency of the old data API: once moved, a request is refused with words and nothing is touched.
    Reads are closed too: they would show the frozen copy, and some of them write (purchase rates)."""
    if moved():
        raise HTTPException(status_code=410, detail={
            "code": "atelier_moved", "message": f"Гардероб переехал: {new_url()} Здесь ничего не записано."})


def page_built() -> bool:
    return ATELIER_PAGE.is_file()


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
    if not page_built():
        return PlainTextResponse("Фронт не собран.", status_code=503)
    return FileResponse(str(ATELIER_PAGE), headers={"Cache-Control": "no-cache, must-revalidate"})
