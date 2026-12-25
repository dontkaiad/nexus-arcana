"""miniapp/backend/app.py — FastAPI app for Nexus × Arcana mini app."""
from __future__ import annotations

import os
import pathlib

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.memory_secrets import SecretRefused, reply
from miniapp.backend.atelier_ops import AtelierErrorAlerts
from miniapp.backend.atelier_page import (
    ATELIER_ICONS, ATELIER_PAGE_NAME, atelier_root, is_atelier_host, moved, new_url, page_built,
)
from miniapp.backend.routes import today, tasks, finance, lists, memory, writes
from miniapp.backend.routes import calendar as cal
from miniapp.backend.routes import categories
from miniapp.backend.routes import streaks
from miniapp.backend.routes import people as people_routes
from miniapp.backend.routes import cats as cats_routes
from miniapp.backend.routes import sitter as sitter_routes
from miniapp.backend.routes import care as care_routes
from miniapp.backend.routes import care_period_auto as care_period_auto_routes
from miniapp.backend.routes import care_write as care_write_routes
from miniapp.backend.routes import cat_health as cat_health_routes
from miniapp.backend.routes import mcp_memory as mcp_memory_routes
from miniapp.backend.routes import memory_import as memory_import_routes
from miniapp.backend.routes import memory_inbox as memory_inbox_routes
from miniapp.backend.routes import memory_marks as memory_marks_routes
from miniapp.backend.routes import memory_repeats as memory_repeats_routes
from miniapp.backend.routes import mcp_memory_write as mcp_memory_write_routes
from miniapp.backend.routes import mcp_notes as mcp_notes_routes
from miniapp.backend.routes import mcp_obraz as mcp_obraz_routes
from miniapp.backend.routes import mcp_obraz_write as mcp_obraz_write_routes
from miniapp.backend.routes import mcp_lists as mcp_lists_routes
from miniapp.backend.routes import modules_atelier as modules_atelier_routes
from miniapp.backend.routes import mcp_arcana_inventory as mcp_arcana_inventory_routes
from miniapp.backend.routes import mcp_practice as mcp_practice_routes
from miniapp.backend.routes import mcp_tasks as mcp_tasks_routes
from miniapp.backend.routes import shell as shell_routes
from miniapp.backend.routes import weather
from miniapp.backend.routes import obraz as obraz_routes
from miniapp.backend.routes import login as login_routes
from miniapp.backend.routes import (
    arcana_today,
    today_modules,
    arcana_sessions,
    arcana_clients,
    arcana_rituals,
    arcana_grimoire,
    arcana_inventory,
    arcana_finance,
    arcana_barter,
    arcana_debts,
)

app = FastAPI(title="Nexus × Arcana API")


@app.exception_handler(SecretRefused)
async def secret_refused(request: Request, error: SecretRefused) -> JSONResponse:
    """A secret on any screen of Memory (a person's card, a cat's) is told, not a failure of the server (#554)."""
    return JSONResponse(status_code=422, content={"detail": reply(error.kind)})

app.add_middleware(AtelierErrorAlerts)          # 5xx under /api/obraz → log-group topic «atelier»

# CORS: дефолт = telegram WebApp + локальный vite dev. Доп. домены — через
# env MINIAPP_CORS_ORIGINS (CSV, перекрывает дефолт). Эфемерные tunnel-URL
# Cloudflare разработки разрешены через regex.
_DEFAULT_ORIGINS = [
    "https://web.telegram.org",
    "https://webk.telegram.org",
    "https://webz.telegram.org",
    "https://t.me",
    "http://localhost:5173",
    "http://localhost:5174",
]
_origins_env = os.getenv("MINIAPP_CORS_ORIGINS", "").strip()
allowed_origins = (
    [o.strip() for o in _origins_env.split(",") if o.strip()]
    if _origins_env
    else _DEFAULT_ORIGINS
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"^https://.*\.trycloudflare\.com$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# NB: there is deliberately no page-level "require hl_session cookie or
# redirect to /login" gate here. A real Telegram Mini App load of /nexus or
# /arcana NEVER carries the hl_session cookie — Telegram only ever hands the
# app initData (via the WebApp JS bridge, sent as a header on /api/* calls),
# not a cookie, on the top-level HTML request. A cookie-gate on these paths
# was tried once (see git history) and it 307-redirected every real Mini App
# session straight to login.heylark.dev before any of its own JS ever ran —
# the login widget shown there doesn't even work inside Telegram's own
# WebView (nested iframe), so that redirect was a dead end for every user.
# The actual auth boundary is /api/* (auth.current_user_id, cookie OR
# initData) — the SPA shell itself is just static JS/HTML with no data in
# it, so serving it unauthenticated leaks nothing.
app.include_router(login_routes.router)  # /login, /logout — no /api prefix

from miniapp.backend.routes import booking as booking_routes  # noqa: E402
from miniapp.backend.routes import booking_requester  # noqa: E402
app.include_router(booking_routes.feed_router)  # /feed/<token>.ics — no /api prefix (#23)

for _r in (
    today, tasks, finance, lists, memory, cal, categories, streaks, weather,
    today_modules, arcana_today, arcana_sessions, arcana_clients,
    arcana_rituals, arcana_grimoire,
    arcana_inventory, arcana_finance, arcana_barter, arcana_debts,
    writes, booking_routes, booking_requester, people_routes, cats_routes, sitter_routes, care_routes, care_write_routes, care_period_auto_routes, cat_health_routes, mcp_tasks_routes, mcp_practice_routes, mcp_memory_routes, mcp_memory_write_routes, mcp_notes_routes, mcp_obraz_routes, mcp_obraz_write_routes, mcp_lists_routes, modules_atelier_routes, mcp_arcana_inventory_routes, memory_import_routes, memory_repeats_routes, memory_inbox_routes, memory_marks_routes, obraz_routes, shell_routes,
):
    app.include_router(_r.router, prefix="/api")


@app.get("/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/healthz", include_in_schema=False)
async def healthz() -> JSONResponse:
    """Atelier liveness for the host monitor: the process answers and its page is in the image."""
    ok = page_built()
    return JSONResponse({"ok": ok}, status_code=200 if ok else 503)


# booking.heylark.dev → сайт Зари (одна страница без сборки; API на том же origin, cookie hl_session работает).
# Его картинки живут рядом, в booking_web/assets; старая админка остаётся по /admin только владелице (#578).
_BOOKING_DIR = pathlib.Path(__file__).parent / "booking_web"
_BOOKING_WEB = _BOOKING_DIR / "index.html"


def is_booking_host(request: Request) -> bool:
    return (request.headers.get("host", "") or "").split(":")[0].startswith("booking.")


@app.middleware("http")
async def booking_assets(request: Request, call_next):
    """`/assets/*` of the booking host are Zarya's pictures, cached for long; the page names them with `?v=`.
    On every other host the path belongs to the Mini App's build."""
    path = request.url.path
    if path.startswith("/assets/") and is_booking_host(request):
        file = _BOOKING_DIR / "assets" / path.removeprefix("/assets/")
        if file.parent == _BOOKING_DIR / "assets" and file.is_file():
            # named here: the slim image's mimetypes does not know .webp and would say text/plain
            return FileResponse(str(file), media_type="image/webp" if file.suffix == ".webp" else None,
                                headers={"Cache-Control": "public, max-age=2592000, immutable"})
        if path == "/assets/booking-sky.js" and (_DIST / "booking-sky.js").is_file():
            # the living sky is built with the Mini App (vite.booking.config.js) and has no hash in its name: cached for an hour
            return FileResponse(str(_DIST / "booking-sky.js"), media_type="text/javascript",
                                headers={"Cache-Control": "public, max-age=3600"})
        return JSONResponse({"detail": "not found"}, status_code=404)
    return await call_next(request)


@app.get("/admin", include_in_schema=False)
async def booking_admin(request: Request, p: booking_routes.Principal = Depends(booking_routes.booking_principal)):
    if not is_booking_host(request):
        return await spa_index()
    if p.role != "admin":
        return RedirectResponse("/", status_code=303)
    return FileResponse(str(_BOOKING_DIR / "admin.html"), headers={"Cache-Control": "no-store"})


@app.get("/" + ATELIER_PAGE_NAME, include_in_schema=False)
async def old_atelier_page():
    """The old address of the Atelier: to the new one once it has moved (307, so that a rollback is not cached away);
    before that the Mini App shell, as for any unknown path."""
    if moved():
        return RedirectResponse(new_url(), status_code=307, headers={"Cache-Control": "no-store"})
    return await spa_index()


async def spa_index():
    """What the mounted Mini App answers to an unknown path."""
    index = _DIST / "index.html"
    if index.is_file():
        return FileResponse(str(index), headers={"Cache-Control": "no-cache, must-revalidate"})
    return JSONResponse({"detail": "not found"}, status_code=404)


@app.get("/", include_in_schema=False)
async def root(request: Request):
    """`/` host-aware: booking.* → приложение Zarya; atelier.* → дашборд за логином; остальное → оболочка Mini App."""
    if is_atelier_host(request):
        return atelier_root(request)
    if is_booking_host(request):
        if _BOOKING_WEB.is_file():
            return FileResponse(str(_BOOKING_WEB), headers={"Cache-Control": "no-cache, must-revalidate"})
        return JSONResponse({"ok": True, "app": "zarya"})
    _idx = _DIST / "index.html"
    if _idx.is_file():
        return FileResponse(str(_idx), headers={"Cache-Control": "no-cache, must-revalidate"})
    return JSONResponse({"ok": True, "app": "nexus-arcana"})


class SPAStaticFiles(StaticFiles):
    """StaticFiles с SPA-fallback: неизвестный путь фронта → index.html (200).

    Пути /api/* НЕ получают fallback — их 404 пробрасывается как есть,
    чтобы JS-клиент мог распознать ошибку API.
    Starlette strip-ает mount-prefix ("/"), поэтому path здесь без ведущего "/":
    запрос /nexus → path="nexus", запрос /api/foo → path="api/foo".
    """
    async def get_response(self, path: str, scope):
        # the Atelier page is reachable only through its gated "/" (see atelier_page.py)
        if path == ATELIER_PAGE_NAME:
            path = "index.html"
        elif path in ATELIER_ICONS and is_atelier_host(Request(scope)):
            path = f"atelier/{path}"
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith("api/"):
                response = await super().get_response("index.html", scope)
            else:
                raise
        # index.html не кэшируем: Telegram WebApp иначе залипает на старом
        # бандле (ссылка на хэшированный JS живёт в index.html). Сам JS/CSS —
        # immutable по хэшу в имени, их StaticFiles кэширует как обычно.
        if (getattr(response, "media_type", "") or "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


# Статика: монтируем ПОСЛЕ /api и /health, чтобы роутеры выигрывали.
# В dev без собранного dist — mount пропускается, бэкенд работает как API.
_DIST = pathlib.Path(__file__).parent.parent / "frontend" / "dist"
if _DIST.is_dir():
    app.mount("/", SPAStaticFiles(directory=str(_DIST), html=True), name="spa")
