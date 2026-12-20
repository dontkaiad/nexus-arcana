"""tests/test_obraz_mcp_write.py — wardrobe changes over MCP (#414): the gate, each action, undo, limits, logs.

All names are invented (Тучка, Пончик); tokens are test-only."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update

from core import obraz_write
from core.config import config
from core.db import get_engine
from core.repos import pg_obraz_mcp_repo as writes
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata, obraz_mcp_writes
from miniapp.backend import (cats_read_auth, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth, mcp_obraz_auth,
                             mcp_obraz_write_auth as gate, mcp_practice_auth, mcp_read_auth, mcp_write_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_obraz_write as route

TOKEN = "test-only-mcp-obraz-write-" + "c4" * 8
TOKEN_READ = "test-only-mcp-obraz-read-" + "a7" * 8
OWNER = 700000792
MARK, OTHER_MARK = "test-mcp-obraz-write", "test-mcp-obraz-write-other"
H = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/mcp/obraz/write"
W = "пончикбрикс"


def _clean():
    with get_engine().begin() as c:
        for table in reversed(metadata.sorted_tables):
            if "user_id" in table.c:
                c.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER_MARK])))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_obraz_write_token", TOKEN)
    monkeypatch.setattr(config, "mcp_obraz_write_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_obraz_read_token", TOKEN_READ)
    monkeypatch.setattr(config, "mcp_obraz_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_obraz_auth, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth, mcp_read_auth, mcp_write_auth,
                mcp_practice_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_write_limiter", route.DailyLimiter(obraz_write.WRITE_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(obraz_write.UNDO_LIMIT_PER_DAY))
    told = AsyncMock()
    monkeypatch.setattr(route, "notify_user", told)
    monkeypatch.setattr(obraz_write, "send_alert", AsyncMock())

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    _clean()
    yield told
    _clean()


def post(path, body=None, headers=H):
    return TestClient(app).post(f"{BASE}{path}", json=body if body is not None else {}, headers=headers)


def thing(user=MARK, **values):
    values.setdefault("type", "clothing")
    values.setdefault("name", f"Куртка {W}")
    return repo.create_item(user, values)


# ── the gate ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer " + "0" * 40}, {"Authorization": f"Bearer {TOKEN_READ}"},
                                     {"Authorization": f"tma {TOKEN}"}])
def test_wrong_or_missing_token_is_401(headers):
    assert post("/wishlist", {"name": "x", "type": "clothing"}, headers=headers).status_code == 401


@pytest.mark.parametrize("other", ["mcp_obraz_read_token", "mcp_memory_read_token", "mcp_memory_write_token", "mcp_notes_token",
                                   "mcp_write_token", "mcp_read_token", "mcp_practice_token", "cats_read_token"])
def test_the_gate_is_off_when_the_token_equals_another_service_token(monkeypatch, other):
    monkeypatch.setattr(config, other, TOKEN)
    assert post("/wishlist", {"name": "x", "type": "clothing"}).status_code == 401


@pytest.mark.parametrize("gate_mod,tok_attr,owner_attr", [
    (mcp_obraz_auth, "mcp_obraz_read_token", "mcp_obraz_read_owner_tg_id"),
    (mcp_read_auth, "mcp_read_token", "mcp_read_owner_tg_id"), (mcp_write_auth, "mcp_write_token", "mcp_write_owner_tg_id"),
    (mcp_practice_auth, "mcp_practice_token", "mcp_practice_owner_tg_id"),
    (mcp_memory_auth, "mcp_memory_read_token", "mcp_memory_read_owner_tg_id"),
    (mcp_memory_write_auth, "mcp_memory_write_token", "mcp_memory_write_owner_tg_id"),
    (mcp_notes_auth, "mcp_notes_token", "mcp_notes_owner_tg_id")])
def test_every_other_mcp_gate_switches_off_when_it_shares_the_write_token(monkeypatch, gate_mod, tok_attr, owner_attr):
    monkeypatch.setattr(config, tok_attr, "z" * 40)
    monkeypatch.setattr(config, owner_attr, OWNER)
    assert gate_mod._enabled() is True
    monkeypatch.setattr(config, tok_attr, TOKEN)
    assert gate_mod._enabled() is False


def test_the_gate_guards_exactly_the_write_routes_and_the_read_token_opens_none():
    from fastapi.routing import APIRoute

    def has_gate(dep):
        return any(d.call is gate.mcp_obraz_write_gate or has_gate(d) for d in dep.dependencies)

    gated = sorted(r.path for r in app.routes if isinstance(r, APIRoute) and has_gate(r.dependant))
    assert gated == sorted(f"{BASE}{p}" for p in ("/wishlist", "/target", "/target/count", "/look", "/condition", "/undo"))
    assert TestClient(app).post("/api/mcp/obraz/wardrobe", json={}, headers=H).status_code == 401
    assert TestClient(app).get("/api/obraz/items", headers=H).status_code in (401, 403)


# ── actions and undo ─────────────────────────────────────────────────────────

def test_a_wishlist_thing_is_added_with_its_link_named_similar_and_undone(env):
    thing(name=f"Боди чёрное {W}", color="чёрный")
    r = post("/wishlist", {"name": f"Боди {W}", "type": "clothing", "color": "чёрный", "priority": 1,
                           "url": "https://shop.example/body", "price": 4990})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["name"] for s in body["similar"]] == [f"Боди чёрное {W}"]
    item = repo.item_card(MARK, body["id"])
    assert (item["state"], item["trust"], item["priority"]) == ("wishlist", "ai_generated", 1)
    assert [(link["url"], float(link["price"])) for link in item["links"]] == [("https://shop.example/body", 4990.0)]
    text = env.await_args.args[1]
    assert "добавил в вишлист" in text and f"Боди {W}" in text and "shop.example" not in text
    assert env.await_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"mcp_obraz_undo:{body['undo_id']}"
    undone = post("/undo", {"undo_id": body["undo_id"]})
    assert undone.json() == {"status": "undone", "id": body["id"]}
    assert repo.get_item(MARK, body["id"]) is None
    assert post("/undo", {"undo_id": body["undo_id"]}).json()["status"] == "already_undone"


def test_a_bought_wishlist_thing_is_not_removed_by_undo():
    body = post("/wishlist", {"name": f"Шарф {W}", "type": "accessory"}).json()
    repo.update_item(MARK, body["id"], {"state": "owned"})
    r = post("/undo", {"undo_id": body["undo_id"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "changed"
    assert repo.get_item(MARK, body["id"])["state"] == "owned"


def test_a_plan_target_is_changed_and_put_back_exactly():
    target = repo.create_target(MARK, {"category": f"Боди {W}", "target_qty": 2, "note": "старое"})
    r = post("/target", {"target_id": target["id"], "target_qty": 3, "note": "одна с длинным рукавом"})
    assert r.status_code == 200 and r.json()["have_to"] == 3
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back, = [t for t in repo.list_targets(MARK) if t["id"] == target["id"]]
    assert (back["target_qty"], back["note"]) == (2, "старое")
    assert post("/target", {"target_id": target["id"]}).status_code == 422
    assert post("/target", {"target_id": 999999999, "target_qty": 1}).status_code == 404


def test_a_thing_is_counted_towards_a_target_and_the_undo_restores_the_link():
    target = repo.create_target(MARK, {"category": f"Водолазка {W}", "target_qty": 1})
    have = thing(name=f"Водолазка {W}")
    r = post("/target/count", {"target_id": target["id"], "item_id": have["id"]})
    assert r.status_code == 200
    assert [t["have"] for t in repo.list_targets(MARK) if t["id"] == target["id"]] == [1]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert [t["have"] for t in repo.list_targets(MARK) if t["id"] == target["id"]] == [0]
    other = thing(user=OTHER_MARK, name="Чужая вещь")
    assert post("/target/count", {"target_id": target["id"], "item_id": other["id"]}).status_code == 404


def test_a_look_is_added_from_her_things_and_words_and_undone():
    coat = thing(name=f"Пальто {W}")
    r = post("/look", {"title": f"Город {W}", "seasons": ["autumn"],
                       "entries": [{"item_id": coat["id"]}, {"free_text": "чёрные ботинки"}]})
    assert r.status_code == 200, r.text
    look, = repo.list_looks(MARK)
    assert look["trust"] == "ai_generated" and [e["free_text"] for e in look["entries"]] == [None, "чёрные ботинки"]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.list_looks(MARK) == [] and repo.get_item(MARK, coat["id"]) is not None
    assert post("/look", {"title": "x", "entries": [{}]}).status_code == 422
    assert post("/look", {"title": "x", "entries": [{"free_text": "<b>x</b>"}]}).status_code == 422


def test_an_owned_thing_is_put_up_for_sale_and_put_back():
    coat = thing(name=f"Плащ {W}", condition="discard")
    r = post("/condition", {"item_id": coat["id"], "condition": "selling", "sale_price": 9000, "sale_where": "Авито"})
    assert r.status_code == 200, r.text
    now = repo.get_item(MARK, coat["id"])
    assert (now["condition"], float(now["sale_price"]), now["sale_where"]) == ("selling", 9000.0, "Авито")
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back = repo.get_item(MARK, coat["id"])
    assert (back["condition"], back["sale_price"], back["sale_where"]) == ("discard", None, None)
    wanted = thing(name=f"Хочу {W}", state="wishlist")
    assert post("/condition", {"item_id": wanted["id"], "condition": "repair"}).json()["detail"]["code"] == "not_owned"
    assert post("/condition", {"item_id": coat["id"], "condition": "repair", "sale_where": "Авито"}).status_code == 422
    assert post("/condition", {"item_id": coat["id"], "condition": "lost"}).status_code == 422


def test_undo_is_for_seven_days_and_only_for_this_owner():
    body = post("/wishlist", {"name": f"Берет {W}", "type": "accessory"}).json()
    with get_engine().begin() as c:
        c.execute(update(obraz_mcp_writes).where(obraz_mcp_writes.c.id == body["undo_id"])
                  .values(created_at=datetime.now(timezone.utc) - timedelta(days=8)))
    assert post("/undo", {"undo_id": body["undo_id"]}).status_code == 410
    assert writes.undo(OTHER_MARK, body["undo_id"])["outcome"] == "not_found"
    assert post("/undo", {"undo_id": 999999999}).status_code == 404


def test_nothing_is_deleted_or_bought_and_bodies_are_strict():
    for path, body in (("/wishlist", {"name": "x", "type": "clothing", "state": "owned"}),
                       ("/wishlist", {"name": "x", "type": "spaceship"}),
                       ("/wishlist", {"name": "x\nиначе", "type": "clothing"}),
                       ("/condition", {"item_id": 1, "condition": "selling", "extra": 1})):
        assert post(path, body).status_code == 422, (path, body)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith(BASE) and ("delete" in p or "buy" in p) for p in paths)


def test_daily_limit(monkeypatch):
    monkeypatch.setattr(route, "_write_limiter", route.DailyLimiter(1))
    assert post("/wishlist", {"name": f"Раз {W}", "type": "clothing"}).status_code == 200
    r = post("/wishlist", {"name": f"Два {W}", "type": "clothing"})
    assert r.status_code == 429 and r.json()["detail"] == "daily limit"


def test_texts_of_things_never_reach_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    post("/wishlist", {"name": f"Совсем-личное {W}", "type": "clothing"})
    monkeypatch.setattr(writes, "add_wishlist", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"Секрет {W}")))
    assert post("/wishlist", {"name": f"Секрет {W}", "type": "clothing"}).status_code == 503
    assert W not in caplog.text and "Совсем-личное" not in caplog.text
    alerts = [c.args[0] for c in obraz_write.send_alert.await_args_list]
    assert alerts and all(W not in a for a in alerts)


@pytest.mark.asyncio
async def test_the_nexus_button_undoes_the_same_change(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from core import user_manager
    from nexus.handlers import atelier_photo as h

    body = post("/wishlist", {"name": f"Шапка {W}", "type": "accessory"}).json()

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(user_manager, "get_user_id", user_id)
    cb = MagicMock()
    cb.data = f"mcp_obraz_undo:{body['undo_id']}"
    cb.from_user = SimpleNamespace(id=OWNER)
    cb.answer = AsyncMock()
    cb.message = MagicMock()
    cb.message.html_text = "🪞 Claude добавил в вишлист"
    cb.message.edit_text = AsyncMock()
    await h.on_mcp_undo(cb)
    cb.answer.assert_awaited_with("↩️ Отменено")
    assert repo.get_item(MARK, body["id"]) is None
    assert cb.message.edit_text.await_args.kwargs["reply_markup"] is None
