"""The cats' supplies among the purchases of Nexus (#677): read in the cat app, ticked off there, never copied here.

The cat app is a fake on the wire, the records are invented."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import cats_gate, module_shelf
from core.cats_gate.api import ApiCats
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import shell

OWNER = "owner-of-the-test"


class CatApp:
    def __init__(self):
        self.down = False
        self.undone = []
        self.items = [{"id": 1, "name": "Тестовый корм", "kind": "food", "ran_out": False, "runs_out_on": "2026-12-31"},
                      {"id": 2, "name": "Тестовый наполнитель", "kind": "litter", "ran_out": True, "runs_out_on": None}]
        self.bought = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no")
        path = request.url.path.removeprefix("/api/module/v1")
        if path == "/supplies/to-buy":
            return httpx.Response(200, json={"items": [s for s in self.items if s["id"] not in self.bought]})
        if path.endswith("/bought"):
            self.bought.append(int(path.split("/")[2]))
            return httpx.Response(200, json={"id": self.bought[-1], "write_id": 7})
        if path == "/writes/7/undo":
            self.bought.pop()
            return httpx.Response(200, json={"status": "undone"})
        return httpx.Response(404, json={})


@pytest.fixture
def app_there(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    fake = CatApp()
    gate = ApiCats("http://cats", "r" * 40, "w" * 40, OWNER, transport=httpx.MockTransport(fake.handle))
    monkeypatch.setattr(cats_gate, "supplies", lambda: gate)
    return fake


@pytest.fixture
def nexus(monkeypatch):
    async def owner(tg_id):
        return OWNER
    monkeypatch.setattr(shell, "_owner", owner)
    app = FastAPI()
    app.include_router(shell.router, prefix="/api")
    app.dependency_overrides[current_user_id] = lambda: 1
    return TestClient(app)


def test_what_is_due_stands_on_the_cats_shelf_is_ticked_off_there_and_taken_back(nexus, app_there):
    rows = nexus.get("/api/shell/cats/to-buy").json()["items"]
    assert [(r["id"], r["shelf"], r["about"]) for r in rows] == [
        ("cats-1", "🐾 Коты", "корм · хватит до 31.12"), ("cats-2", "🐾 Коты", "наполнитель · закончилось")]

    done = nexus.post("/api/shell/cats/bought", json={"item_id": 1}).json()
    assert done == {"ok": True, "undo_id": 7} and app_there.bought == [1]
    assert nexus.post("/api/shell/cats/bought/undo", json={"undo_id": 7}).json() == {"outcome": "undone"}
    assert app_there.bought == []


def test_a_silent_cat_app_shows_the_last_answer_and_takes_no_tick(nexus, app_there):
    seen = nexus.get("/api/shell/cats/to-buy").json()
    app_there.down = True
    assert nexus.get("/api/shell/cats/to-buy").json() == {**seen, "available": False} and seen["generated_at"]
    assert nexus.post("/api/shell/cats/bought", json={"item_id": 1}).status_code == 503


@pytest.mark.parametrize("backend", ["local", "frozen"])
def test_the_shelf_needs_the_module_settings_and_not_the_switch(monkeypatch, backend):
    from core.config import config
    monkeypatch.setattr(config, "cats_backend", backend)
    for name in ("cats_api_url", "cats_module_read_token", "cats_module_write_token", "cats_api_owner_user_id"):
        monkeypatch.setattr(config, name, "")
    assert cats_gate.supplies() is None
    for name in ("cats_api_url", "cats_module_read_token", "cats_module_write_token", "cats_api_owner_user_id"):
        monkeypatch.setattr(config, name, "x" * 40)
    assert isinstance(cats_gate.supplies(), ApiCats)


def test_without_the_settings_there_is_no_shelf_and_nobody_else_sees_it(nexus, app_there, monkeypatch):
    async def another(tg_id):
        return "somebody-else"
    monkeypatch.setattr(shell, "_owner", another)
    assert nexus.get("/api/shell/cats/to-buy").json()["items"] == []
    assert module_shelf.stored("cats_to_buy.json") is None            # nothing of theirs is kept over the owner's
    monkeypatch.setattr(cats_gate, "supplies", lambda: None)
    assert nexus.get("/api/shell/cats/to-buy").json() == {"available": True, "generated_at": None, "items": []}
    assert nexus.post("/api/shell/cats/bought", json={"item_id": 1}).status_code == 503
