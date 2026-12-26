"""The two routes the standalone Atelier calls: closed by default, the owner's accounts only, no markup and an undo button
under an Atelier write. Made-up ids and tokens."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from core.config import config
from miniapp.backend import module_atelier_auth as auth
from miniapp.backend.app import app
from miniapp.backend.routes import modules_atelier as routes

TOKEN = "a" * 40
OWNER, SECOND, STRANGER = 111, 222, 333
OWNER_URL, NOTIFY_URL = "/api/modules/atelier/owner", "/api/modules/atelier/notify"
HEAD = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "nexus_atelier_token", TOKEN)
    monkeypatch.setattr(config, "nexus_atelier_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER, SECOND, STRANGER])
    monkeypatch.setattr(routes, "get_user_id", AsyncMock(side_effect=lambda t: "u1" if t in (OWNER, SECOND) else "u2"))
    monkeypatch.setattr(routes, "get_user_tz", AsyncMock(return_value=5))
    monkeypatch.setattr(routes, "get_user_city", AsyncMock(return_value="Город"))
    monkeypatch.setattr(routes, "notify_user", AsyncMock(return_value=True))
    auth._limiter._hits.clear() if hasattr(auth._limiter, "_hits") else None
    monkeypatch.setattr(auth, "_limiter", auth.FailureLimiter())
    return TestClient(app)


@pytest.mark.parametrize("head", [{}, {"Authorization": "Bearer " + "b" * 40}, {"Authorization": TOKEN}])
def test_without_the_token_nothing_opens(client, head):
    for url, body in ((OWNER_URL, {"tg_id": OWNER}), (NOTIFY_URL, {"tg_id": OWNER, "text": "х"})):
        assert client.post(url, json=body, headers=head).status_code == 401
    routes.notify_user.assert_not_awaited()


@pytest.mark.parametrize("attr,value", [("nexus_atelier_token", ""), ("nexus_atelier_token", "a" * 31),
                                        ("mcp_read_token", TOKEN), ("nexus_atelier_owner_tg_id", 0),
                                        ("nexus_atelier_owner_tg_id", 999)])
def test_a_bad_setting_closes_the_door(client, monkeypatch, attr, value):
    monkeypatch.setattr(config, attr, value)
    assert client.post(OWNER_URL, json={"tg_id": OWNER}, headers=HEAD).status_code == 401


def test_every_other_service_gate_refuses_this_token():
    gates = [p for p in Path(auth.__file__).parent.glob("*_auth.py")
             if p != Path(auth.__file__) and "def _enabled" in p.read_text(encoding="utf-8")]
    assert gates
    assert [p.name for p in gates if "nexus_atelier_token" not in p.read_text(encoding="utf-8")] == []


def test_where_the_owner_is(client):
    for tg in (OWNER, SECOND):
        assert client.post(OWNER_URL, json={"tg_id": tg}, headers=HEAD).json() == {"tz_offset": 5, "city": "Город"}
    for url, body in ((OWNER_URL, {"tg_id": STRANGER}), (OWNER_URL, {"tg_id": 444}),
                      (NOTIFY_URL, {"tg_id": STRANGER, "text": "х"})):
        assert client.post(url, json=body, headers=HEAD).status_code == 404
    routes.notify_user.assert_not_awaited()


def test_a_message_goes_without_markup_and_with_the_undo_button(client):
    assert client.post(NOTIFY_URL, json={"tg_id": OWNER, "text": "<a href=x>"}, headers=HEAD).status_code == 422
    assert client.post(NOTIFY_URL, json={"tg_id": OWNER, "text": "тестовое сообщение"}, headers=HEAD).status_code == 200
    assert routes.notify_user.await_args.kwargs["reply_markup"] is None
    client.post(NOTIFY_URL, json={"tg_id": OWNER, "text": "тестовое сообщение", "undo_id": 7}, headers=HEAD)
    button = routes.notify_user.await_args.kwargs["reply_markup"]["inline_keyboard"][0][0]
    assert button["callback_data"] == "mcp_obraz_undo:7"


def test_a_message_that_was_not_sent_is_said_so(client, monkeypatch):
    monkeypatch.setattr(routes, "notify_user", AsyncMock(return_value=False))
    assert client.post(NOTIFY_URL, json={"tg_id": OWNER, "text": "х"}, headers=HEAD).status_code == 502


@pytest.mark.parametrize("outcome", ["undone", "not_found"])
async def test_the_undo_button_asks_the_atelier(monkeypatch, outcome):
    from nexus.handlers import atelier_photo as h

    asked = []
    atelier_gate = SimpleNamespace(undo_write=lambda user_id, number: asked.append((user_id, number)) or {"outcome": outcome})
    monkeypatch.setattr(h, "gateway", lambda: atelier_gate)
    monkeypatch.setattr("core.user_manager.get_user_id", AsyncMock(return_value="test-owner"))
    message = SimpleNamespace(html_text="запись", edit_text=AsyncMock())
    cb = SimpleNamespace(data="mcp_obraz_undo:7", from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=message)
    await h.on_mcp_undo(cb)
    assert asked == [("test-owner", 7)]
    cb.answer.assert_awaited_once_with(h.UNDO_WORDS[outcome])
    assert message.edit_text.await_count == (0 if outcome == "not_found" else 1)


def test_the_old_page_address_leads_to_the_atelier(monkeypatch):
    from fastapi.testclient import TestClient

    from miniapp.backend.app import app

    monkeypatch.setattr(config, "atelier_public_url", "https://atelier.example.invalid")
    answer = TestClient(app).get("/atelier.html", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (307, "https://atelier.example.invalid/")

