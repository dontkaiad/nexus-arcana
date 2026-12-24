"""tests/test_mcp_arcana_inventory.py — the Arcana inventory over MCP under the practice token (#445): read, add, undo,
client names, barter, token separation, logs.

All names are invented (Тучка, Пончик, Рыжик); tokens are test-only."""
from __future__ import annotations

import logging
from datetime import date
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, select, text, update

from arcana.repos.clients_repo import Client
from core import mcp_lists
from core.config import config
from core.db import get_engine
from core.repos import pg_nexus_lists_mcp_repo as repo
from core.repos.lists_table import arcana_inventory, nexus_lists, nexus_lists_mcp_writes
from miniapp.backend import (cats_read_auth, mcp_lists_auth, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth,
                             mcp_obraz_auth, mcp_obraz_write_auth, mcp_practice_auth as gate, mcp_read_auth, mcp_write_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_arcana_inventory as route
from miniapp.backend.routes import mcp_lists as lists_route

TOKEN = "test-only-mcp-practice-" + "b8" * 10
TOKEN_LISTS = "test-only-mcp-lists-" + "c9" * 10
OWNER = 700000794
MARK, OTHER_MARK = "test-mcp-arcana-inv", "test-mcp-arcana-inv-other"
H = {"Authorization": f"Bearer {TOKEN}"}
HL = {"Authorization": f"Bearer {TOKEN_LISTS}"}
BASE = "/api/mcp/practice/inventory"
W = "рыжикбрикс"
LATER = text("now() + interval '5 seconds'")   # the database clock: the test clock is frozen (conftest)
CLIENTS = [("Мария Петрова", "paid"), ("Тучка Кай", "self")]


class FakeClients:
    def __init__(self) -> None:
        self.fail = False

    async def list_all(self, user_id=""):
        if self.fail:
            raise RuntimeError("db down")
        return [Client(id=str(i + 1), name=n, contact="", request="", notes="", since="", type_code=t)
                for i, (n, t) in enumerate(CLIENTS)]


def _clean():
    with get_engine().begin() as c:
        for table in (nexus_lists_mcp_writes, arcana_inventory, nexus_lists):
            c.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER_MARK])))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_practice_token", TOKEN)
    monkeypatch.setattr(config, "mcp_practice_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_lists_token", TOKEN_LISTS)
    monkeypatch.setattr(config, "mcp_lists_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_lists_auth, mcp_obraz_auth, mcp_obraz_write_auth, mcp_memory_auth, mcp_memory_write_auth,
                mcp_notes_auth, mcp_read_auth, mcp_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_write_limiter", route.DailyLimiter(mcp_lists.WRITE_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(mcp_lists.UNDO_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_clients_repo", FakeClients())
    told = AsyncMock()
    monkeypatch.setattr(route, "notify_user", told)
    monkeypatch.setattr(lists_route, "notify_user", AsyncMock())
    monkeypatch.setattr(mcp_lists, "send_alert", AsyncMock())

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    monkeypatch.setattr(lists_route, "get_user_id", user_id)
    _clean()
    yield told
    _clean()


def post(path="", body=None, headers=H):
    return TestClient(app).post(f"{BASE}{path}", json=body if body is not None else {}, headers=headers)


def own_row(name, user=MARK, category="💳 Прочее", list_type="инвентарь", status="not_started"):
    with get_engine().begin() as c:
        return c.execute(insert(arcana_inventory).values(user_id=user, name=name, category=category, list_type=list_type,
                                                         status=status).returning(arcana_inventory.c.id)).scalar_one()


def rows(user=MARK):
    with get_engine().connect() as c:
        return c.execute(select(arcana_inventory).where(arcana_inventory.c.user_id == user)
                         .order_by(arcana_inventory.c.id)).fetchall()


# ── the gate ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer " + "0" * 40}, HL, {"Authorization": f"tma {TOKEN}"}])
def test_only_the_practice_token_opens_the_arcana_inventory(headers):
    for path, body in (("", {}), ("/add", {"items": [{"name": "x"}]}), ("/undo", {"undo_id": 1})):
        assert post(path, body, headers=headers).status_code == 401
    assert rows() == []


def test_the_practice_token_does_not_open_the_nexus_inventory():
    assert TestClient(app).post("/api/mcp/lists/inventory", json={}, headers=H).status_code == 401


# ── read, add, undo ──────────────────────────────────────────────────────────

def test_read_shows_her_live_practice_inventory_without_barter():
    own_row(f"Свечи {W}", category="🕯️ Расходники")
    own_row(f"Старое {W}", status="archived")
    own_row(f"Бартер {W}", category="🔄 Бартер")
    own_row(f"Покупка {W}", list_type="покупки")
    own_row(f"Чужое {W}", user=OTHER_MARK)
    body = post("", {"query": W}).json()
    assert [(i["name"], i["category"]) for i in body["items"]] == [(f"Свечи {W}", "🕯️ Расходники")]
    assert set(body["items"][0]) == {"id", "name", "category", "quantity", "note", "expires_at"}


def test_things_are_added_existing_names_are_skipped_and_the_owner_is_told(env):
    own_row(f"Браслет белый {W}")
    r = post("/add", {"items": [{"name": f"браслет  белый {W}"}, {"name": f"Браслет голубой {W}", "note": "говлит",
                                                                   "quantity": 1},
                                {"name": f"Масло лаванды {W}", "category": "🌿 Травы/Масла", "expires_at": "2027-06-01"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["skipped_existing"] == [f"браслет  белый {W}"] and [a["name"] for a in body["added"]] == \
        [f"Браслет голубой {W}", f"Масло лаванды {W}"]
    by_name = {x.name: x for x in rows()}
    blue, oil = by_name[f"Браслет голубой {W}"], by_name[f"Масло лаванды {W}"]
    assert (blue.category, blue.note, blue.list_type) == ("💳 Прочее", "говлит", "инвентарь")
    assert (oil.category, oil.expires_at, oil.remind_days) == ("🌿 Травы/Масла", date(2027, 6, 1), 90)
    assert env.await_args.args[1] == "" and env.await_args.args[2] == "nexus"   # об отдельных записях бот не пишет (#492)
    assert env.await_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"mcp_lists_undo:{body['undo_id']}"


def test_a_client_name_in_a_name_or_a_note_is_refused_and_nothing_is_written():
    for item in ({"name": f"Свеча для Марии {W}"}, {"name": f"Свеча {W}", "note": "подарок Марии"}):
        r = post("/add", {"items": [item]})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "client_name", item
    assert post("/add", {"items": [{"name": f"Карты Тучки {W}"}]}).status_code == 200      # her own card is not a client
    assert [x.name for x in rows()] == [f"Карты Тучки {W}"]


def test_a_failed_client_check_writes_nothing(monkeypatch):
    route._clients_repo.fail = True
    assert post("/add", {"items": [{"name": f"Свеча {W}"}]}).status_code == 503
    assert rows() == []


def test_undo_removes_the_added_rows_but_keeps_what_she_changed_since():
    body = post("/add", {"items": [{"name": f"Раз {W}"}, {"name": f"Два {W}"}]}).json()
    changed_id = body["added"][1]["id"]
    with get_engine().begin() as c:
        c.execute(update(arcana_inventory).where(arcana_inventory.c.id == changed_id).values(note="моё", updated_at=LATER))
    r = post("/undo", {"undo_id": body["undo_id"]})
    assert r.json() == {"status": "undone", "id": body["undo_id"], "removed": 1, "kept": 1}
    assert [x.id for x in rows()] == [changed_id]


def test_each_token_undoes_only_its_own_additions():
    arcana = post("/add", {"items": [{"name": f"Свеча {W}"}]}).json()
    nexus = TestClient(app).post("/api/mcp/lists/inventory/add", json={"items": [{"name": f"Кабель {W}"}]}, headers=HL).json()
    assert TestClient(app).post("/api/mcp/lists/undo", json={"undo_id": arcana["undo_id"]}, headers=HL).status_code == 404
    assert post("/undo", {"undo_id": nexus["undo_id"]}).status_code == 404
    assert len(rows()) == 1
    assert repo.undo(MARK, arcana["undo_id"])["outcome"] == "undone"      # the owner's button undoes either
    assert rows() == []


def test_bodies_are_strict():
    for body in ({"items": []},
                 {"items": [{"name": "x"}] * (mcp_lists.ITEMS_MAX + 1)},
                 {"items": [{"name": "x", "category": "🔄 Бартер"}]},
                 {"items": [{"name": "x", "category": "🐾 Коты"}]},
                 {"items": [{"name": "x\nиначе"}]},
                 {"items": [{"name": "<b>x</b>"}]},
                 {"items": [{"name": "x", "quantity": 0}]},
                 {"items": [{"name": "x", "works_id": "w1"}]},
                 {"items": [{"name": "x", "expires_at": "скоро"}]},
                 {"items": [{"name": "x"}], "extra": 1}):
        assert post("/add", body).status_code == 422, body
    assert rows() == []


def test_names_never_reach_the_logs_or_alerts(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    post("/add", {"items": [{"name": f"Совсем-личное {W}"}]})
    post("/add", {"items": [{"name": f"Для Марии {W}"}]})
    monkeypatch.setattr(repo, "add_arcana_inventory", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"Секрет {W}")))
    assert post("/add", {"items": [{"name": f"Секрет {W}"}]}).status_code == 503
    assert W not in caplog.text and "Совсем-личное" not in caplog.text and "Мари" not in caplog.text
    alerts = [c.args[0] for c in mcp_lists.send_alert.await_args_list]
    assert alerts and all(W not in a for a in alerts) and all("arcana_inventory_add" in a for a in alerts)
