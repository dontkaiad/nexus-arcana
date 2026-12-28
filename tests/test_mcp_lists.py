"""tests/test_mcp_lists.py — the inventory in Nexus Lists over MCP (ADR-0061): the gate, read, add, undo, limits, logs.

All names are invented (Тучка, Пончик); tokens are test-only."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, select, text, update

from core import mcp_lists
from core.config import config
from core.db import get_engine
from core.repos import pg_nexus_lists_mcp_repo as repo
from core.repos.lists_table import nexus_lists, nexus_lists_mcp_writes
from miniapp.backend import (cats_read_auth, mcp_lists_auth as gate, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth,
                             mcp_practice_auth, mcp_read_auth, mcp_write_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_lists as route

TOKEN = "test-only-mcp-lists-" + "d5" * 10
OWNER = 700000793
MARK, OTHER_MARK = "test-mcp-lists", "test-mcp-lists-other"
H = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/mcp/lists"
W = "тучкобрикс"
LATER = text("now() + interval '5 seconds'")   # the database clock: the test clock is frozen (conftest)


def _clean():
    with get_engine().begin() as c:
        for table in (nexus_lists_mcp_writes, nexus_lists):
            c.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER_MARK])))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_lists_token", TOKEN)
    monkeypatch.setattr(config, "mcp_lists_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth,
                mcp_read_auth, mcp_write_auth, mcp_practice_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_write_limiter", route.DailyLimiter(mcp_lists.WRITE_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(mcp_lists.UNDO_LIMIT_PER_DAY))
    told = AsyncMock()
    monkeypatch.setattr(route, "notify_user", told)
    monkeypatch.setattr(mcp_lists, "send_alert", AsyncMock())

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    _clean()
    yield told
    _clean()


def post(path, body=None, headers=H):
    return TestClient(app).post(f"{BASE}{path}", json=body if body is not None else {}, headers=headers)


def own_row(name, user=MARK, list_type="инвентарь", status="not_started"):
    with get_engine().begin() as c:
        return c.execute(insert(nexus_lists).values(user_id=user, name=name, list_type=list_type, status=status)
                         .returning(nexus_lists.c.id)).scalar_one()


def rows(user=MARK):
    with get_engine().connect() as c:
        return c.execute(select(nexus_lists).where(nexus_lists.c.user_id == user).order_by(nexus_lists.c.id)).fetchall()


# ── the gate ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer " + "0" * 40}, {"Authorization": f"tma {TOKEN}"}])
def test_wrong_or_missing_token_is_401(headers):
    assert post("/inventory", {}, headers=headers).status_code == 401


@pytest.mark.parametrize("other", ["mcp_memory_read_token",
                                   "mcp_memory_write_token", "mcp_notes_token", "mcp_write_token", "mcp_read_token",
                                   "mcp_practice_token", "cats_read_token", "sitter_lists_token"])
def test_the_gate_is_off_when_the_token_equals_another_service_token(monkeypatch, other):
    monkeypatch.setattr(config, other, TOKEN)
    assert post("/inventory", {}).status_code == 401


@pytest.mark.parametrize("attr,value", [("mcp_lists_token", "x" * 31), ("mcp_lists_owner_tg_id", 0),
                                        ("mcp_lists_owner_tg_id", 111)])
def test_the_gate_is_off_without_a_long_token_or_an_allowed_owner(monkeypatch, attr, value):
    monkeypatch.setattr(config, attr, value)
    assert gate._enabled() is False


@pytest.mark.parametrize("gate_mod,tok_attr,owner_attr", [
    (mcp_read_auth, "mcp_read_token", "mcp_read_owner_tg_id"), (mcp_write_auth, "mcp_write_token", "mcp_write_owner_tg_id"),
    (mcp_practice_auth, "mcp_practice_token", "mcp_practice_owner_tg_id"),
    (mcp_memory_auth, "mcp_memory_read_token", "mcp_memory_read_owner_tg_id"),
    (mcp_memory_write_auth, "mcp_memory_write_token", "mcp_memory_write_owner_tg_id"),
    (mcp_notes_auth, "mcp_notes_token", "mcp_notes_owner_tg_id")])
def test_every_other_mcp_gate_switches_off_when_it_shares_the_lists_token(monkeypatch, gate_mod, tok_attr, owner_attr):
    monkeypatch.setattr(config, tok_attr, "z" * 40)
    monkeypatch.setattr(config, owner_attr, OWNER)
    assert gate_mod._enabled() is True
    monkeypatch.setattr(config, tok_attr, TOKEN)
    assert gate_mod._enabled() is False


def test_the_gate_guards_exactly_the_lists_routes_and_opens_nothing_else():
    from fastapi.routing import APIRoute

    def has_gate(dep):
        return any(d.call is gate.mcp_lists_gate or has_gate(d) for d in dep.dependencies)

    gated = sorted(r.path for r in app.routes if isinstance(r, APIRoute) and has_gate(r.dependant))
    assert gated == sorted(f"{BASE}{p}" for p in ("/inventory", "/inventory/add", "/shopping", "/shopping/add", "/undo"))
    assert TestClient(app).get("/api/lists", headers=H).status_code in (401, 403, 404, 422)


# ── read, add, undo ──────────────────────────────────────────────────────────

def test_read_shows_only_her_live_inventory():
    own_row(f"Кабель {W}")
    own_row(f"Старый кабель {W}", status="archived")
    own_row(f"Корм {W}", list_type="покупки")
    own_row(f"Чужой кабель {W}", user=OTHER_MARK)
    r = post("/inventory", {})
    assert r.status_code == 200, r.text
    assert [i["name"] for i in r.json()["items"]] == [f"Кабель {W}"]
    assert post("/inventory", {"query": "корм"}).json()["items"] == []


def test_things_are_added_existing_names_are_skipped_and_the_owner_is_told(env):
    own_row(f"Свич {W}")
    r = post("/inventory/add", {"items": [
        {"name": f"Кабель HDMI {W}", "quantity": 2, "category": "💻 Техника", "location": "коробка"},
        {"name": f"  свич   {W.upper()} "},
        {"name": f"Кабель HDMI {W}"},
    ]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [a["name"] for a in body["added"]] == [f"Кабель HDMI {W}"]
    assert body["skipped_existing"] == [f"свич   {W.upper()}".strip(), f"Кабель HDMI {W}"]
    row = [x for x in rows() if x.id == body["added"][0]["id"]][0]
    assert (row.list_type, row.status, row.category, float(row.quantity), row.location) == (
        "инвентарь", "not_started", "💻 Техника", 2.0, "коробка")
    assert env.await_args.args[1] == ""                                  # об отдельных записях бот не пишет (#492)
    assert env.await_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"mcp_lists_undo:{body['undo_id']}"


def test_nothing_new_writes_nothing_and_tells_nobody(env):
    own_row(f"Свич {W}")
    body = post("/inventory/add", {"items": [{"name": f"Свич {W}"}]}).json()
    assert body == {"undo_id": None, "added": [], "skipped_existing": [f"Свич {W}"]}
    env.assert_not_awaited()


def test_undo_removes_the_added_rows_but_keeps_what_she_changed_since():
    body = post("/inventory/add", {"items": [{"name": f"Раз {W}"}, {"name": f"Два {W}"}]}).json()
    changed_id = body["added"][1]["id"]
    with get_engine().begin() as c:
        c.execute(update(nexus_lists).where(nexus_lists.c.id == changed_id)
                  .values(location="полка", updated_at=LATER))
    r = post("/undo", {"undo_id": body["undo_id"]})
    assert r.json() == {"status": "undone", "id": body["undo_id"], "removed": 1, "kept": 1}
    assert [x.id for x in rows()] == [changed_id]
    assert post("/undo", {"undo_id": body["undo_id"]}).json()["status"] == "already_undone"


def test_undo_leaves_everything_when_she_changed_every_row():
    body = post("/inventory/add", {"items": [{"name": f"Раз {W}"}]}).json()
    with get_engine().begin() as c:
        c.execute(update(nexus_lists).where(nexus_lists.c.user_id == MARK)
                  .values(updated_at=LATER))
    assert post("/undo", {"undo_id": body["undo_id"]}).status_code == 409
    assert len(rows()) == 1


def test_undo_is_for_seven_days_and_only_for_this_owner():
    body = post("/inventory/add", {"items": [{"name": f"Берет {W}"}]}).json()
    assert repo.undo(OTHER_MARK, body["undo_id"])["outcome"] == "not_found"
    with get_engine().begin() as c:
        c.execute(update(nexus_lists_mcp_writes).where(nexus_lists_mcp_writes.c.id == body["undo_id"])
                  .values(created_at=datetime.now(timezone.utc) - timedelta(days=8)))
    assert post("/undo", {"undo_id": body["undo_id"]}).status_code == 410
    assert post("/undo", {"undo_id": 999999999}).status_code == 404


def test_bodies_are_strict_and_nothing_else_is_reachable():
    for body in ({"items": []},
                 {"items": [{"name": "x"}] * (mcp_lists.ITEMS_MAX + 1)},
                 {"items": [{"name": "x", "category": "🔄 Бартер"}]},
                 {"items": [{"name": "x", "category": "🕯️ Расходники"}]},
                 {"items": [{"name": "x\nиначе"}]},
                 {"items": [{"name": "<b>x</b>"}]},
                 {"items": [{"name": "x", "quantity": 0}]},
                 {"items": [{"name": "x", "list_type": "покупки"}]},
                 {"items": [{"name": "x"}], "extra": 1}):
        assert post("/inventory/add", body).status_code == 422, body
    assert rows() == []
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith(BASE) and ("delete" in p or "update" in p) for p in paths)


def test_daily_limit(monkeypatch):
    monkeypatch.setattr(route, "_write_limiter", route.DailyLimiter(1))
    assert post("/inventory/add", {"items": [{"name": f"Раз {W}"}]}).status_code == 200
    r = post("/inventory/add", {"items": [{"name": f"Два {W}"}]})
    assert r.status_code == 429 and r.json()["detail"] == "daily limit"


def test_names_never_reach_the_logs_or_alerts(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    post("/inventory/add", {"items": [{"name": f"Совсем-личное {W}"}]})
    monkeypatch.setattr(repo, "add_inventory", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"Секрет {W}")))
    assert post("/inventory/add", {"items": [{"name": f"Секрет {W}"}]}).status_code == 503
    assert W not in caplog.text and "Совсем-личное" not in caplog.text
    alerts = [c.args[0] for c in mcp_lists.send_alert.await_args_list]
    assert alerts and all(W not in a for a in alerts)


# ── Shopping (#461) ──────────────────────────────────────────────────────────

def test_shopping_reads_only_her_open_list():
    own_row(f"Свич {W}", list_type="покупки")
    own_row(f"Купленный свич {W}", list_type="покупки", status="done")
    own_row(f"Старый свич {W}", list_type="покупки", status="archived")
    own_row(f"Кабель {W}")
    own_row(f"Чужой свич {W}", user=OTHER_MARK, list_type="покупки")
    r = post("/shopping", {})
    assert r.status_code == 200, r.text
    assert [i["name"] for i in r.json()["items"]] == [f"Свич {W}"]


def test_shopping_adds_skips_open_names_and_tells_the_owner(env):
    own_row(f"Роутер {W}", list_type="покупки")
    own_row(f"Свич {W}", list_type="покупки", status="done")      # bought: a new one may go on the list
    own_row(f"Патч-корд {W}")                                       # in the inventory: not a duplicate on Shopping
    r = post("/shopping/add", {"items": [
        {"name": f"роутер {W}"},
        {"name": f"Свич {W}", "category": "💻 Техника", "priority": "важно"},
        {"name": f"Патч-корд {W}", "quantity": 7, "note": "0,25–0,5 м"},
    ]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [a["name"] for a in body["added"]] == [f"Свич {W}", f"Патч-корд {W}"]
    assert body["skipped_existing"] == [f"роутер {W}"]
    new = {x.id: x for x in rows() if x.id in {a["id"] for a in body["added"]}}
    sw = new[body["added"][0]["id"]]
    assert (sw.list_type, sw.status, sw.category, sw.priority) == ("покупки", "not_started", "💻 Техника", "важно")
    assert env.await_args.args[1] == ""                                  # об отдельных записях бот не пишет (#492)
    assert env.await_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"mcp_lists_undo:{body['undo_id']}"


def test_shopping_undo_uses_the_same_route_and_says_purchases(env):
    body = post("/shopping/add", {"items": [{"name": f"Роутер {W}"}]}).json()
    r = post("/undo", {"undo_id": body["undo_id"]})
    assert r.json() == {"status": "undone", "id": body["undo_id"], "removed": 1, "kept": 0}
    assert [x.name for x in rows()] == []
    assert env.await_args.args[1] == ""


def test_shopping_bodies_are_strict():
    for body in ({"items": []},
                 {"items": [{"name": "x", "priority": "вчера"}]},
                 {"items": [{"name": "x", "category": "🔄 Бартер"}]},
                 {"items": [{"name": "x", "location": "полка"}]},
                 {"items": [{"name": "x", "price_plan": 100}]},
                 {"items": [{"name": "<b>x</b>"}]}):
        assert post("/shopping/add", body).status_code == 422, body
    assert rows() == []

@pytest.mark.asyncio
async def test_the_nexus_button_undoes_the_same_addition(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from core import user_manager
    from nexus.handlers import lists as h

    body = post("/inventory/add", {"items": [{"name": f"Шапка {W}"}]}).json()

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(user_manager, "get_user_id", user_id)
    cb = MagicMock()
    cb.data = f"mcp_lists_undo:{body['undo_id']}"
    cb.from_user = SimpleNamespace(id=OWNER)
    cb.answer = AsyncMock()
    cb.message = MagicMock()
    cb.message.html_text = "📦 Claude добавил в инвентарь (1)"
    cb.message.edit_text = AsyncMock()
    await h.on_mcp_lists_undo(cb)
    cb.answer.assert_awaited_with("↩️ Отменено")
    assert rows() == []
    assert cb.message.edit_text.await_args.kwargs["reply_markup"] is None


def test_the_journal_keeps_the_names_it_added():
    body = post("/inventory/add", {"items": [{"name": f"Шнур {W}"}]}).json()
    with get_engine().begin() as c:
        row = c.execute(nexus_lists_mcp_writes.select().where(nexus_lists_mcp_writes.c.id == body["undo_id"])).one()
    assert row.item_names == [f"Шнур {W}"]


def test_a_row_she_edited_through_the_app_survives_the_undo():
    body = post("/inventory/add", {"items": [{"name": f"Мышь {W}"}]}).json()
    from core.repos import pg_nexus_lists_repo
    pg_nexus_lists_repo._nl_update_sync(str(body["added"][0]["id"]), MARK, location="ящик")
    assert post("/undo", {"undo_id": body["undo_id"]}).status_code == 409
    assert len(rows()) == 1
