"""tests/test_atelier_page.py — atelier.* отдаёт страницу только владельцу, остальные хосты не меняются.

Сборки фронта в CI-джобе pytest нет, поэтому вместо dist/atelier.html подставляется временный файл."""
from __future__ import annotations

import pathlib
from unittest.mock import patch
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.config import config
from miniapp.backend import atelier_page, tg_auth
from miniapp.backend.app import SPAStaticFiles, app

OWNER, STRANGER = 700000097, 700000096
SECRET = "test-session-secret"
HOST = {"host": "atelier.heylark.dev"}
FRONTEND = pathlib.Path(__file__).resolve().parent.parent / "miniapp" / "frontend"
MARKER = "built-atelier-page"


@pytest.fixture(autouse=True)
def _config(tmp_path):
    page = tmp_path / "atelier.html"
    page.write_text(f"<!doctype html><title>{MARKER}</title>", encoding="utf-8")
    with patch.object(config, "session_secret", SECRET), patch.object(config, "allowed_ids", [OWNER]), \
            patch.object(atelier_page, "ATELIER_PAGE", page):
        yield


def _get(path="/", tg_id=None, headers=HOST):
    client = TestClient(app, follow_redirects=False)
    if tg_id:
        token = tg_auth.issue_session(tg_id, secret=SECRET, remember=False)
        client.cookies.set(tg_auth.SESSION_COOKIE, token[0] if isinstance(token, tuple) else token)
    return client.get(path, headers=headers)


def test_without_session_redirects_to_login_and_back_over_https():
    response = _get()
    assert response.status_code == 307
    assert response.headers["location"] == (
        f"{config.login_base_url}/?next={quote('https://atelier.heylark.dev/', safe='')}")


def test_forged_cookie_is_the_same_as_none():
    client = TestClient(app, follow_redirects=False)
    client.cookies.set(tg_auth.SESSION_COOKIE, "forged")
    assert client.get("/", headers=HOST).status_code == 307


def test_foreign_host_header_never_becomes_the_next_url():
    location = _get(headers={"host": "atelier.example.invalid"}).headers["location"]
    assert "example.invalid" not in location and "atelier.heylark.dev" in location


def test_owner_gets_the_page():
    response = _get(tg_id=OWNER)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert MARKER in response.text and "no-cache" in response.headers["cache-control"]


def test_unbuilt_frontend_is_reported_not_crashed(tmp_path):
    with patch.object(atelier_page, "ATELIER_PAGE", tmp_path / "missing.html"):
        assert _get(tg_id=OWNER).status_code == 503
        assert _get("/healthz").status_code == 503


def test_someone_else_is_refused_without_a_redirect_loop():
    response = _get(tg_id=STRANGER)
    assert response.status_code == 403 and MARKER not in response.text


def test_healthz_needs_no_login():
    response = _get("/healthz")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_other_hosts_are_not_gated_by_atelier():
    assert _get(headers={"host": "core.heylark.dev"}).status_code == 200
    assert _get(headers={"host": "booking.heylark.dev"}).status_code == 200


def test_data_behind_the_page_is_closed_without_session():
    assert _get("/api/obraz/items").status_code == 401


def test_static_mount_never_serves_the_page_around_the_gate(tmp_path):
    (tmp_path / "index.html").write_text("<title>mini-app</title>", encoding="utf-8")
    (tmp_path / "atelier.html").write_text(f"<title>{MARKER}</title>", encoding="utf-8")
    static = FastAPI()
    static.mount("/", SPAStaticFiles(directory=str(tmp_path), html=True))
    client = TestClient(static)
    for path in ("/atelier.html", "/./atelier.html", "/x/%2e%2e/atelier.html"):
        assert MARKER not in client.get(path).text


def test_page_is_part_of_the_frontend_build():
    assert "atelier: 'atelier.html'" in (FRONTEND / "vite.config.js").read_text(encoding="utf-8")
    assert "/src/atelier/main.jsx" in (FRONTEND / "atelier.html").read_text(encoding="utf-8")


def test_ui_never_injects_raw_html():
    sources = [p for p in (FRONTEND / "src" / "atelier").rglob("*") if p.suffix in (".js", ".jsx")]
    assert sources
    for path in sources:
        assert "innerhtml" not in path.read_text(encoding="utf-8").lower(), path.name


def test_every_list_is_the_one_dropdown_component():
    for path in (FRONTEND / "src" / "atelier").rglob("*.jsx"):
        source = path.read_text(encoding="utf-8")
        for native in ("<select", "<datalist", "<option"):
            assert native not in source, f"{path.name}: {native}"


# ── icons ────────────────────────────────────────────────────────────────────

ICONS = FRONTEND / "public" / "atelier"


def test_atelier_page_links_its_icons():
    head = (FRONTEND / "atelier.html").read_text(encoding="utf-8")
    for tag in ('<link rel="icon" href="/favicon.svg" type="image/svg+xml" />',
                '<link rel="icon" href="/favicon.ico" sizes="any" />',
                '<link rel="apple-touch-icon" href="/apple-touch-icon.png" />'):
        assert tag in head


def test_icon_files_are_there_in_their_sizes():
    assert {p.name for p in ICONS.iterdir()} == set(atelier_page.ATELIER_ICONS)
    for name, size in (("apple-touch-icon.png", 180), ("android-chrome-192.png", 192), ("android-chrome-512.png", 512)):
        header = (ICONS / name).read_bytes()[:24]
        assert header[1:4] == b"PNG"
        assert int.from_bytes(header[16:20], "big") == int.from_bytes(header[20:24], "big") == size
    assert (ICONS / "favicon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert (ICONS / "favicon.svg").read_text(encoding="utf-8") != (FRONTEND / "public" / "favicon.svg").read_text(encoding="utf-8")


def test_only_the_atelier_host_gets_the_atelier_icons(tmp_path):
    (tmp_path / "index.html").write_text("shell", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg>common</svg>", encoding="utf-8")
    (tmp_path / "atelier").mkdir()
    for name in atelier_page.ATELIER_ICONS:
        (tmp_path / "atelier" / name).write_text(f"atelier {name}", encoding="utf-8")
    spa = FastAPI()
    spa.mount("/", SPAStaticFiles(directory=str(tmp_path), html=True))
    client = TestClient(spa)
    for name in atelier_page.ATELIER_ICONS:
        assert client.get(f"/{name}", headers=HOST).text == f"atelier {name}"
    for host in ("core.heylark.dev", "booking.heylark.dev"):
        assert client.get("/favicon.svg", headers={"host": host}).text == "<svg>common</svg>"
        assert client.get("/apple-touch-icon.png", headers={"host": host}).text == "shell"        # as before
