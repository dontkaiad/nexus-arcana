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
    assert gated == sorted(f"{BASE}{p}" for p in ("/wishlist", "/target", "/target/count", "/target/uncount", "/look", "/condition", "/undo",
                                                   "/item", "/item/edit", "/item/bought", "/profile", "/measurement",
                                                   "/target/add", "/look/edit", "/item/state", "/wear", "/link",
                                                   "/link/edit", "/routine", "/routine/edit", "/guide", "/guide/edit",
                                                   "/service", "/service/edit"))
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


def test_a_counted_thing_is_taken_out_of_a_target_and_the_undo_counts_it_again(env):
    target = repo.create_target(MARK, {"category": f"Майки {W}", "target_qty": 2})
    thin, dense = thing(name=f"Майка тонкая {W}"), thing(name=f"Майка плотная {W}")
    for t in (thin, dense):
        repo.link_target_item(MARK, target["id"], t["id"])
    have = lambda: [x["have"] for x in repo.list_targets(MARK) if x["id"] == target["id"]]  # noqa: E731
    assert have() == [2]
    r = post("/target/uncount", {"target_id": target["id"], "item_id": thin["id"]})
    assert r.status_code == 200, r.text
    assert have() == [1]
    assert "снял с пункта плана" in env.await_args.args[1] and f"Майка тонкая {W}" in env.await_args.args[1]
    # not counted any more: refused, nothing written
    assert post("/target/uncount", {"target_id": target["id"], "item_id": thin["id"]}).status_code == 404
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert have() == [2]
    other = repo.create_target(OTHER_MARK, {"category": "Чужой пункт", "target_qty": 1})
    assert post("/target/uncount", {"target_id": other["id"], "item_id": dense["id"]}).status_code == 404
    assert post("/target/uncount", {"target_id": target["id"], "item_id": 999999999}).status_code == 404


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


def test_nothing_is_deleted_and_bodies_are_strict():
    for path, body in (("/wishlist", {"name": "x", "type": "clothing", "state": "owned"}),
                       ("/wishlist", {"name": "x", "type": "spaceship"}),
                       ("/wishlist", {"name": "x\nиначе", "type": "clothing"}),
                       ("/condition", {"item_id": 1, "condition": "selling", "extra": 1})):
        assert post(path, body).status_code == 422, (path, body)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith(BASE) and ("delete" in p or "remove" in p or "pay" in p) for p in paths)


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


# ── #432: add and edit things, bought, profile, measurements, plan points, looks ──

def test_an_owned_thing_is_added_and_the_undo_removes_it_only_while_untouched(env):
    r = post("/item", {"name": f"Ремень {W}", "type": "accessory", "color": "чёрный", "material": "кожа",
                       "seasons": ["autumn", "winter"], "price": 3500, "purchased_on": "2026-12-01"})
    assert r.status_code == 200, r.text
    body = r.json()
    item = repo.get_item(MARK, body["id"])
    assert (item["state"], item["condition"], item["trust"], item["material"]) == ("owned", "in_use", "ai_generated", "кожа")
    assert (float(item["purchase_price"]), str(item["purchased_on"])) == (3500.0, "2026-12-01")
    assert "добавил вещь" in env.await_args.args[1]
    assert post("/undo", {"undo_id": body["undo_id"]}).json()["status"] == "undone"
    assert repo.get_item(MARK, body["id"]) is None
    again = post("/item", {"name": f"Ремень {W}", "type": "accessory"}).json()
    repo.update_item(MARK, again["id"], {"notes": "своя правка"})
    r = post("/undo", {"undo_id": again["undo_id"]})
    assert r.status_code == 409 and repo.get_item(MARK, again["id"]) is not None
    assert post("/item", {"name": "x", "type": "clothing", "state": "wishlist"}).status_code == 422
    assert post("/item", {"name": "x", "type": "clothing", "currency": "EUR"}).status_code == 422


def test_fields_of_a_thing_are_set_cleared_and_put_back():
    have = thing(name=f"Майка {W}", color="бордо", notes="покупка 12", seasons=["summer"])
    r = post("/item/edit", {"item_id": have["id"], "name": f"Майка бордо {W}", "wear_notes": "заправлять",
                            "clear": ["notes", "seasons"]})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["name", "notes", "seasons", "wear_notes"]
    now = repo.get_item(MARK, have["id"])
    assert (now["name"], now["notes"], now["seasons"], now["wear_notes"]) == (f"Майка бордо {W}", None, [], "заправлять")
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back = repo.get_item(MARK, have["id"])
    assert (back["name"], back["notes"], back["seasons"], back["wear_notes"]) == (f"Майка {W}", "покупка 12", ["summer"], None)
    assert post("/item/edit", {"item_id": have["id"]}).status_code == 422
    assert post("/item/edit", {"item_id": have["id"], "clear": ["name"]}).status_code == 422
    assert post("/item/edit", {"item_id": have["id"], "notes": "a", "clear": ["notes"]}).status_code == 422
    assert post("/item/edit", {"item_id": have["id"], "state": "discard"}).status_code == 422
    other = thing(user=OTHER_MARK, name="Чужая")
    assert post("/item/edit", {"item_id": other["id"], "color": "x"}).status_code == 404


def test_a_wishlist_thing_is_bought_and_the_undo_puts_it_back_in_the_wishlist():
    wanted = thing(name=f"Топ {W}", state="wishlist", priority=1)
    r = post("/item/bought", {"item_id": wanted["id"], "price": 7990, "size": "75F"})
    assert r.status_code == 200, r.text
    now = repo.get_item(MARK, wanted["id"])
    assert (now["state"], now["condition"], now["size"], float(now["purchase_price"])) == ("owned", "in_use", "75F", 7990.0)
    assert now["purchased_on"] is not None
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back = repo.get_item(MARK, wanted["id"])
    assert (back["state"], back["condition"], back["purchased_on"], back["purchase_price"], back["size"]) == \
        ("wishlist", None, None, None, None)
    have = thing(name=f"Уже есть {W}")
    assert post("/item/bought", {"item_id": have["id"]}).json()["detail"]["code"] == "not_wishlist"


def test_a_profile_section_gets_and_loses_entries_and_the_undo_puts_it_back():
    repo.put_profile_section(MARK, "wear_rules", "Утилитарный панк", ["Жилеты не ношу"])
    r = post("/profile", {"section": "wear_rules", "add": ["Кружево не ношу", "Жилеты не ношу"],
                          "remove": ["Жилеты не ношу"]})
    assert r.status_code == 200, r.text
    row, = [p for p in repo.list_profile(MARK) if p["section"] == "wear_rules"]
    assert (row["content"], row["entries"]) == ("Утилитарный панк", ["Кружево не ношу", "Жилеты не ношу"])
    post("/undo", {"undo_id": r.json()["undo_id"]})
    row, = [p for p in repo.list_profile(MARK) if p["section"] == "wear_rules"]
    assert row["entries"] == ["Жилеты не ношу"]
    new = post("/profile", {"section": "figure", "text": "Песочные часы"})
    assert new.status_code == 200
    post("/undo", {"undo_id": new.json()["undo_id"]})
    assert [p["section"] for p in repo.list_profile(MARK)] == ["wear_rules"]
    assert post("/profile", {"section": "wear_rules", "remove": ["нет такого"]}).json()["detail"]["code"] == "no_entry"
    assert post("/profile", {"section": "wear_rules"}).status_code == 422
    assert post("/profile", {"section": "mood", "text": "x"}).status_code == 422


def test_a_measurement_of_a_known_type_is_recorded_and_the_undo_restores_the_day():
    kind = repo.add_measure_type(MARK, f"Обхват {W}", "см")
    repo.add_measurement(MARK, kind["id"], datetime(2026, 12, 1).date(), 90)
    r = post("/measurement", {"name": f"обхват {W.upper()}", "value": 88.5, "measured_on": "2026-12-01"})
    assert r.status_code == 200, r.text
    assert [float(m["value"]) for m in repo.list_measurements(MARK, kind["id"])] == [88.5]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert [float(m["value"]) for m in repo.list_measurements(MARK, kind["id"])] == [90.0]
    fresh = post("/measurement", {"name": f"Обхват {W}", "value": 87, "measured_on": "2026-12-20"}).json()
    post("/undo", {"undo_id": fresh["undo_id"]})
    assert len(repo.list_measurements(MARK, kind["id"])) == 1
    assert post("/measurement", {"name": "Рост жирафа", "value": 500}).json()["detail"]["code"] == "no_measure_type"
    assert post("/measurement", {"name": f"Обхват {W}", "value": 9999}).status_code == 422


def test_a_plan_point_is_added_and_the_undo_takes_it_off_the_plan():
    r = post("/target/add", {"category": f"Ремни {W}", "need": 2, "spec": "кожа", "type": "accessory"})
    assert r.status_code == 200, r.text
    point, = [t for t in repo.list_targets(MARK) if t["id"] == r.json()["id"]]
    assert (point["target_qty"], point["trust"]) == (2, "ai_generated")
    assert post("/target/add", {"category": f"Ремни {W}", "need": 1, "spec": "кожа"}).json()["detail"]["code"] == \
        "target_exists"
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert [t for t in repo.list_targets(MARK) if t["id"] == r.json()["id"]] == []


def test_a_look_is_rewritten_and_the_undo_puts_back_its_formula():
    coat, boots = thing(name=f"Пальто {W}"), thing(name=f"Ботинки {W}", type="shoes")
    look = repo.create_look(MARK, {"title": f"Город {W}", "notes": "покупка 3"},
                            [{"item_id": coat["id"]}, {"free_text": "худи или свитшот"}])
    r = post("/look/edit", {"look_id": look["id"], "notes": "пальто с ремнём",
                            "entries": [{"item_id": coat["id"]}, {"item_id": boots["id"]}]})
    assert r.status_code == 200, r.text
    now, = repo.list_looks(MARK)
    assert now["notes"] == "пальто с ремнём" and [e["item"]["id"] for e in now["entries"]] == [coat["id"], boots["id"]]
    assert now["trust"] == "ai_generated"
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back, = repo.list_looks(MARK)
    assert back["notes"] == "покупка 3" and back["trust"] == "stated"
    assert [(e["item"] and e["item"]["id"], e["free_text"]) for e in back["entries"]] == \
        [(coat["id"], None), (None, "худи или свитшот")]
    assert post("/look/edit", {"look_id": look["id"]}).status_code == 422
    assert post("/look/edit", {"look_id": 999999999, "notes": "x"}).status_code == 404


def test_the_read_answer_names_looks_and_profile_sections():
    from core.obraz_read import WardrobeScope, wardrobe
    repo.put_profile_section(MARK, "palette", "чёрный")
    look = repo.create_look(MARK, {"title": f"Бар {W}"}, [{"free_text": "сетка"}])
    data = wardrobe(MARK, WardrobeScope.from_setting(None), parts=["profile", "looks"])
    assert [l["id"] for l in data["looks"]] == [look["id"]]
    assert [p["key"] for p in data["profile"]] == ["palette"]


# ── #443: every field, state, «Надела», shop links, routines, a new measure type ──

def test_care_fields_and_availability_are_set_cleared_and_put_back(env):
    shampoo = thing(type="care", name=f"Шампунь {W}", availability="out", purchase_price="700", currency="RUB")
    r = post("/item/edit", {"item_id": shampoo["id"], "availability": "in_stock", "volume": "250 мл",
                            "areas": ["волосы"], "opened_on": "2026-12-20", "routine_order": 1, "role": "primary",
                            "composition": "вода, ПАВ", "cat_risk": ["ядовито"], "price": 750, "purchased_on": "2026-12-20"})
    assert r.status_code == 200, r.text
    assert set(r.json()["changed"]) == {"availability", "volume", "areas", "opened_on", "routine_order", "role",
                                        "composition", "cat_risk", "purchase_price", "purchased_on"}
    now = repo.get_item(MARK, shampoo["id"])
    assert (now["availability"], now["volume"], now["areas"], str(now["opened_on"]), now["role"]) == \
        ("in_stock", "250 мл", ["волосы"], "2026-12-20", "primary")
    assert float(now["purchase_price"]) == 750.0 and "наличие" in env.await_args.args[1]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back = repo.get_item(MARK, shampoo["id"])
    assert (back["availability"], back["volume"], back["areas"], back["opened_on"], back["role"]) == ("out", None, [], None, None)
    assert float(back["purchase_price"]) == 700.0 and back["purchased_on"] is None
    cleared = post("/item/edit", {"item_id": shampoo["id"], "clear": ["availability", "price", "cat_risk"]})
    assert cleared.status_code == 200, cleared.text
    gone = repo.get_item(MARK, shampoo["id"])
    assert (gone["availability"], gone["purchase_price"], gone["cat_risk"]) == (None, None, [])
    assert post("/item/edit", {"item_id": shampoo["id"], "clear": ["currency"]}).status_code == 422
    assert post("/item/edit", {"item_id": shampoo["id"], "availability": "lots"}).status_code == 422


def test_a_new_thing_takes_care_fields_too():
    r = post("/item", {"name": f"Маска {W}", "type": "care", "availability": "running_low", "areas": ["лицо"],
                       "expires_on": "2027-06-01"})
    assert r.status_code == 200, r.text
    item = repo.get_item(MARK, r.json()["id"])
    assert (item["availability"], item["areas"], str(item["expires_on"])) == ("running_low", ["лицо"], "2027-06-01")


def test_a_wanted_thing_is_rejected_and_brought_back_and_never_bought_by_a_state(env):
    wanted = thing(name=f"Ненужная {W}", state="wishlist", priority=2)
    r = post("/item/state", {"item_id": wanted["id"], "state": "rejected"})
    assert r.status_code == 200, r.text
    assert repo.get_item(MARK, wanted["id"])["state"] == "rejected"
    assert "отказалась" in env.await_args.args[1]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.get_item(MARK, wanted["id"])["state"] == "wishlist"
    assert post("/item/state", {"item_id": wanted["id"], "state": "owned"}).json()["detail"]["code"] == "use_bought"
    assert post("/item/state", {"item_id": wanted["id"], "state": "wishlist"}).json()["detail"]["code"] == "same_state"
    old = thing(name=f"Старая {W}", condition="discard")
    archived = post("/item/state", {"item_id": old["id"], "state": "archived"})
    assert repo.get_item(MARK, old["id"])["state"] == "archived"
    post("/undo", {"undo_id": archived.json()["undo_id"]})
    back = repo.get_item(MARK, old["id"])
    assert (back["state"], back["condition"]) == ("owned", "discard")
    assert post("/item/state", {"item_id": old["id"], "state": "gone"}).status_code == 422


def test_a_wear_mark_for_a_thing_or_a_look_is_undone_without_touching_older_marks():
    from core.repos import pg_obraz_wear_repo as wears
    coat, boots = thing(name=f"Пальто {W}"), thing(name=f"Ботинки {W}", type="shoes")
    wanted = thing(name=f"Шарф {W}", state="wishlist")
    look = repo.create_look(MARK, {"title": f"Город {W}"}, [{"item_id": coat["id"]}, {"item_id": boots["id"]},
                                                          {"item_id": wanted["id"]}])
    today = repo.home_today()                     # the route checks the day against the owner's today
    day = today - timedelta(days=1)
    wears.mark_worn(MARK, coat["id"], day, today)
    r = post("/wear", {"look_id": look["id"], "worn_on": day.isoformat()})
    assert r.status_code == 200, r.text
    assert (r.json()["marked"], r.json()["already"]) == (1, 1)
    counts = lambda: {i: w["count"] for i, w in wears.wear_counts(MARK).items()}  # noqa: E731
    assert counts() == {coat["id"]: 1, boots["id"]: 1}
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert counts() == {coat["id"]: 1}
    one = post("/wear", {"item_id": boots["id"]})
    assert one.status_code == 200 and counts() == {coat["id"]: 1, boots["id"]: 1}
    post("/undo", {"undo_id": one.json()["undo_id"]})
    assert counts() == {coat["id"]: 1}
    assert post("/wear", {"item_id": wanted["id"]}).json()["detail"]["code"] == "not_owned"
    assert post("/wear", {"item_id": coat["id"], "look_id": look["id"]}).status_code == 422
    assert post("/wear", {}).status_code == 422
    assert post("/wear", {"item_id": coat["id"], "worn_on": "2099-01-01"}).status_code == 422


def test_a_shop_link_is_added_changed_and_both_are_undone(env):
    body = thing(name=f"Боди {W}", state="wishlist")
    r = post("/link", {"item_id": body["id"], "url": "https://shop.example/body", "shop": "Тучка-шоп", "price": 4990,
                       "verdict": "fits"})
    assert r.status_code == 200, r.text
    link, = repo.links_of(MARK, [body["id"]])[body["id"]]
    assert (link["shop"], float(link["price"]), link["verdict"], link["trust"]) == ("Тучка-шоп", 4990.0, "fits", "ai_generated")
    assert "shop.example" not in env.await_args.args[1]
    changed = post("/link/edit", {"link_id": link["id"], "price": 3990, "promo_until": "2026-12-31",
                                  "clear": ["shop"]})
    assert changed.status_code == 200, changed.text
    now, = repo.links_of(MARK, [body["id"]])[body["id"]]
    assert (float(now["price"]), str(now["promo_until"]), now["shop"]) == (3990.0, "2026-12-31", None)
    post("/undo", {"undo_id": changed.json()["undo_id"]})
    back, = repo.links_of(MARK, [body["id"]])[body["id"]]
    assert (float(back["price"]), back["promo_until"], back["shop"]) == (4990.0, None, "Тучка-шоп")
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.links_of(MARK, [body["id"]])[body["id"]] == []
    assert post("/link", {"item_id": body["id"], "url": "ftp://x"}).status_code == 422
    assert post("/link/edit", {"link_id": 999999999, "price": 1}).status_code == 404
    other = thing(user=OTHER_MARK, name="Чужая")
    assert post("/link", {"item_id": other["id"], "url": "https://shop.example/x"}).status_code == 404


def test_a_routine_is_added_rewritten_and_both_are_undone():
    cream = thing(type="care", name=f"Крем {W}")
    r = post("/routine", {"name": f"Вечер {W}", "steps": [{"text": "умыться"}, {"text": "крем", "item_id": cream["id"]}],
                          "schedule_kind": "daily_pm"})
    assert r.status_code == 200, r.text
    routine, = repo.list_routines(MARK)
    assert ([s["text"] for s in routine["steps"]], routine["trust"]) == (["умыться", "крем"], "ai_generated")
    changed = post("/routine/edit", {"routine_id": routine["id"], "steps": [{"text": "только крем", "item_id": cream["id"]}],
                                     "condition": "если сухо", "clear": ["schedule_kind"]})
    assert changed.status_code == 200, changed.text
    now, = repo.list_routines(MARK)
    assert ([s["text"] for s in now["steps"]], now["condition"], now["schedule_kind"]) == (["только крем"], "если сухо", None)
    post("/undo", {"undo_id": changed.json()["undo_id"]})
    back, = repo.list_routines(MARK)
    assert ([s["text"] for s in back["steps"]], back["condition"], back["schedule_kind"]) == (["умыться", "крем"], None, "daily_pm")
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.list_routines(MARK) == []
    assert post("/routine", {"name": "x", "steps": []}).status_code == 422
    assert post("/routine/edit", {"routine_id": 999999999, "notes": "x"}).status_code == 404
    other = thing(user=OTHER_MARK, name="Чужой крем", type="care")
    assert post("/routine", {"name": "x", "steps": [{"text": "a", "item_id": other["id"]}]}).status_code == 404


def test_a_measurement_with_a_unit_creates_its_type_and_the_undo_removes_both():
    r = post("/measurement", {"name": f"Обхват запястья {W}", "value": 16, "unit": "см", "measured_on": "2026-12-20"})
    assert r.status_code == 200, r.text
    kind, = [t for t in repo.list_measure_types(MARK) if t["name"] == f"Обхват запястья {W}"]
    assert [float(m["value"]) for m in repo.list_measurements(MARK, kind["id"])] == [16.0]
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert [t for t in repo.list_measure_types(MARK) if t["name"] == f"Обхват запястья {W}"] == []
    known = repo.add_measure_type(MARK, f"Шея {W}", "см")
    assert post("/measurement", {"name": f"Шея {W}", "value": 36, "unit": "мм"}).status_code == 422
    assert post("/measurement", {"name": f"Шея {W}", "value": 36, "unit": "см"}).status_code == 200
    assert len(repo.list_measurements(MARK, known["id"])) == 1


def test_a_colour_category_is_set_derived_and_put_back_by_undo():
    wish = post("/wishlist", {"name": f"Худи {W}", "type": "clothing", "color": "бордо или тёмный хаки",
                              "color_category": "olive"})
    assert wish.status_code == 200, wish.text
    assert repo.get_item(MARK, wish.json()["id"])["color_category"] == "olive"
    assert post("/wishlist", {"name": f"Худи {W}", "type": "clothing", "color_category": "фуксия"}).status_code == 422
    plain = thing(name=f"Майка {W}")
    r = post("/item/edit", {"item_id": plain["id"], "color": "глубокий петроль"})
    assert r.status_code == 200, r.text
    assert repo.get_item(MARK, plain["id"])["color_category"] == "petrol"     # an empty category follows the text
    post("/undo", {"undo_id": r.json()["undo_id"]})
    back = repo.get_item(MARK, plain["id"])
    assert (back["color"], back["color_category"]) == (None, None)
    r = post("/item/edit", {"item_id": plain["id"], "color_category": "burgundy"})
    assert r.status_code == 200 and repo.get_item(MARK, plain["id"])["color_category"] == "burgundy"
    assert post("/item/edit", {"item_id": plain["id"], "clear": ["color_category"]}).status_code == 200
    assert repo.get_item(MARK, plain["id"])["color_category"] is None


# ── #452: guides and services ────────────────────────────────────────────────

def test_a_guide_is_added_changed_cleared_and_both_are_undone(env):
    cream = thing(type="care", name=f"Крем {W}")
    r = post("/guide", {"title": f"Лицо {W}", "body_md": "## Вечер\n\n1. умыться\n2. крем", "tags": ["лицо"],
                        "item_id": cream["id"]})
    assert r.status_code == 200, r.text
    guide, = repo.list_guides(MARK)
    assert (guide["body_md"], guide["item_id"], guide["trust"]) == ("## Вечер\n\n1. умыться\n2. крем", cream["id"],
                                                                     "ai_generated")
    assert env.await_count == 1
    changed = post("/guide/edit", {"guide_id": guide["id"], "title": f"Лицо: схема {W}", "clear": ["item_id", "tags"]})
    assert changed.status_code == 200, changed.text
    now, = repo.list_guides(MARK)
    assert (now["title"], now["item_id"], now["tags"], now["body_md"]) == (f"Лицо: схема {W}", None, [], guide["body_md"])
    post("/undo", {"undo_id": changed.json()["undo_id"]})
    back, = repo.list_guides(MARK)
    assert (back["title"], back["item_id"], back["tags"]) == (f"Лицо {W}", cream["id"], ["лицо"])
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.list_guides(MARK) == []
    assert post("/guide", {"title": "x", "body_md": "<script>x</script>"}).status_code == 422
    assert post("/guide/edit", {"guide_id": 999999999, "title": "x"}).status_code == 404
    assert post("/guide/edit", {"guide_id": 1, "clear": ["title"]}).status_code == 422
    other = thing(user=OTHER_MARK, name="Чужой крем", type="care")
    assert post("/guide", {"title": "x", "body_md": "y", "item_id": other["id"]}).status_code == 404


def test_a_service_is_added_changed_and_both_are_undone():
    r = post("/service", {"kind": "master", "name": f"Тучка-мастер {W}", "url": "https://master.example/t",
                          "price_note": "перчатки по мерке", "valid_until": "2027-01-31"})
    assert r.status_code == 200, r.text
    service, = repo.list_services(MARK)
    assert (service["status"], service["trust"], str(service["valid_until"])) == ("found", "ai_generated", "2027-01-31")
    changed = post("/service/edit", {"service_id": service["id"], "status": "contacted", "clear": ["valid_until", "url"]})
    assert changed.status_code == 200, changed.text
    now, = repo.list_services(MARK)
    assert (now["status"], now["valid_until"], now["url"]) == ("contacted", None, None)
    post("/undo", {"undo_id": changed.json()["undo_id"]})
    back, = repo.list_services(MARK)
    assert (back["status"], str(back["valid_until"]), back["url"]) == ("found", "2027-01-31", "https://master.example/t")
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.list_services(MARK) == []
    assert post("/service", {"kind": "shop", "name": "x"}).status_code == 422
    assert post("/service", {"kind": "master", "name": "x", "url": "ftp://x"}).status_code == 422
    assert post("/service/edit", {"service_id": 999999999, "notes": "x"}).status_code == 404


def test_where_a_thing_is_worn_is_set_cleared_and_put_back_by_undo():
    home = thing(name=f"Футболка домашняя {W}")
    r = post("/item/edit", {"item_id": home["id"], "places": ["home"]})
    assert r.status_code == 200, r.text
    assert repo.get_item(MARK, home["id"])["places"] == ["home"]
    assert post("/item/edit", {"item_id": home["id"], "places": ["балкон"]}).status_code == 422
    post("/undo", {"undo_id": r.json()["undo_id"]})
    assert repo.get_item(MARK, home["id"])["places"] == []
    assert post("/item/edit", {"item_id": home["id"], "places": ["city", "outdoor"]}).status_code == 200
    assert post("/item/edit", {"item_id": home["id"], "clear": ["places"]}).status_code == 200
    assert repo.get_item(MARK, home["id"])["places"] == []


def test_how_many_uses_a_pack_lasts_is_set_and_cleared():
    paste = thing(name=f"Паста {W}", type="hygiene")
    r = post("/item/edit", {"item_id": paste["id"], "uses_per_pack": 75})
    assert r.status_code == 200, r.text
    assert repo.get_item(MARK, paste["id"])["uses_per_pack"] == 75
    assert post("/item/edit", {"item_id": paste["id"], "uses_per_pack": 0}).status_code == 422
    assert post("/item/edit", {"item_id": paste["id"], "clear": ["uses_per_pack"]}).status_code == 200
    assert repo.get_item(MARK, paste["id"])["uses_per_pack"] is None
