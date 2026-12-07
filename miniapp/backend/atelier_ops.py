"""miniapp/backend/atelier_ops.py — ops signals of the Atelier dashboard (log-group topic «atelier»).

1. AtelierErrorAlerts: a 5xx or an unhandled exception under /api/obraz → one alert per 5 minutes for the same
   route and error class. Uvicorn's loggers do not propagate to the root logger, so without this such errors
   reach nobody. The alert carries the route TEMPLATE, the exception class and «file:line func» frames — never
   the request path, query, body or exception message.
2. ping_ready: once per deployed commit, a silent «deployed» message in the ops-notify deploy_ok layout (commit
   subject, sha) — or 🔴 «фронт не собран» if the image has no built page.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import traceback
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

from starlette.routing import Match

from core.bot_notify import git_sha, git_subject, notify_atelier_log
from core.ops_alert import format_alert, format_deploy_ok
from miniapp.backend.atelier_page import page_built

logger = logging.getLogger("miniapp.atelier")

PREFIX = "/api/obraz"
DEBOUNCE_SECONDS = 300.0
MAX_FRAMES = 5
READY_MARKER = Path("data/atelier_ready_sha")         # data/ is a volume: survives container recreation

_last_alert: Dict[Tuple[str, str], float] = {}
_tasks: Set[asyncio.Task] = set()                     # keeps fire-and-forget tasks alive


def _spawn(coro) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def route_template(scope) -> str:
    app = scope.get("app")
    for route in getattr(app, "routes", []):
        if getattr(route, "path", "").startswith(PREFIX) and route.matches(scope)[0] == Match.FULL:
            return route.path
    return f"{PREFIX}/…"


def short_traceback(exc: BaseException) -> str:
    """The last frames of our own code (else of anything), innermost last. No source lines, no message."""
    frames = traceback.extract_tb(exc.__traceback__)
    ours = [f for f in frames if "site-packages" not in f.filename and "asyncio" not in f.filename]
    return " → ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in (ours or frames)[-MAX_FRAMES:])


def _report(method: str, route: str, error: str, where: str = "") -> None:
    now = time.monotonic()
    last = _last_alert.get((route, error))
    if last is not None and now - last < DEBOUNCE_SECONDS:
        return
    _last_alert[(route, error)] = now
    try:
        _spawn(notify_atelier_log(format_alert("atelier", "🔴", "error", f"{method} {route} · {error}", where)))
    except Exception as e:  # noqa: BLE001 — an alert must never break the response
        logger.warning("atelier alert not sent (%s)", type(e).__name__)


class AtelierErrorAlerts:
    """Pure ASGI middleware: other paths pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith(PREFIX):
            await self.app(scope, receive, send)
            return
        status: Optional[int] = None

        async def watch(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception as exc:
            _report(scope["method"], route_template(scope), type(exc).__name__, short_traceback(exc))
            raise                                      # uvicorn logs the full traceback and answers 500
        if status is not None and status >= 500:
            _report(scope["method"], route_template(scope), f"HTTP {status}")


async def ping_ready(marker: Path = READY_MARKER) -> bool:
    """Sends the start ping once per commit and build outcome. A local run (no GIT_SHA) stays silent. Never raises.

    The marker keeps the outcome too, so a rebuild of the same commit that fixes (or loses) the page is reported."""
    try:
        sha = git_sha()
        built = page_built()
        outcome = sha if built else f"no-front:{sha}"
        if sha == "unknown" or (marker.is_file() and marker.read_text(encoding="utf-8").strip() == outcome):
            return False
        if built:
            delivered = await notify_atelier_log(format_deploy_ok("atelier", git_subject(), sha), silent=True)
        else:
            delivered = await notify_atelier_log(format_alert("atelier", "🔴", "error", "фронт не собран", sha))
        if not delivered:
            return False
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(outcome, encoding="utf-8")
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("atelier ready ping failed (%s)", type(e).__name__)
        return False
