"""tests/test_atelier_page.py — atelier.* отдаёт каркас только владельцу, остальные хосты не меняются."""
from __future__ import annotations

from unittest.mock import patch
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from core.config import config
from miniapp.backend import tg_auth
from miniapp.backend.app import app

OWNER, STRANGER = 700000097, 700000096
SECRET = "test-session-secret"
HOST = {"host": "atelier.heylark.dev"}


@pytest.fixture(autouse=True)
def _config():
    with patch.object(config, "session_secret", SECRET), patch.object(config, "allowed_ids", [OWNER]):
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


def test_owner_gets_the_skeleton():
    response = _get(tg_id=OWNER)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    page = response.text
    for tab in ("Вещи", "Профиль", "Вишлист", "вещей пока нет"):
        assert tab in page
    assert "innerHTML" not in page            # данные в DOM только через textContent


def test_someone_else_is_refused_without_a_redirect_loop():
    response = _get(tg_id=STRANGER)
    assert response.status_code == 403 and "Вишлист" not in response.text


def test_healthz_needs_no_login():
    response = _get("/healthz")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_other_hosts_are_not_gated_by_atelier():
    assert _get(headers={"host": "core.heylark.dev"}).status_code == 200
    assert _get(headers={"host": "booking.heylark.dev"}).status_code == 200


def test_data_behind_the_page_is_closed_without_session():
    assert _get("/api/obraz/items").status_code == 401
