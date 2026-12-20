"""tests/test_obraz_mcp_read.py — чтение гардероба для kai-mcp: POST /api/mcp/obraz/wardrobe под отдельным токеном (ADR-0055).

Путь авторизации настоящий, база настоящая (таблицы obraz_*), LLM не вызывается. Все данные вымышленные; «зюзябрикс» — маркер.
"""
from __future__ import annotations

import logging
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from core import obraz_read
from core.config import config
from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth,
                             mcp_memory_write_auth, mcp_notes_auth, mcp_obraz_auth as gate, mcp_practice_auth, mcp_read_auth,
                             mcp_write_auth, sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_obraz as route

TOKEN = "test-only-mcp-obraz-read-" + "a7" * 8                  # вымышленный, > 32 символов
TOKEN_MEMORY = "test-only-mcp-memory-read-" + "d2" * 8
OWNER = 700000791
MARK, OTHER_MARK = "test-mcp-obraz-user", "test-mcp-obraz-other"
H = {"Authorization": f"Bearer {TOKEN}"}
URL = "/api/mcp/obraz/wardrobe"
W = "зюзябрикс"


def _clean():
    with get_engine().begin() as c:
        for table in reversed(metadata.sorted_tables):
            if "user_id" in table.c:
                c.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER_MARK])))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_obraz_read_token", TOKEN)
    monkeypatch.setattr(config, "mcp_obraz_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_obraz_read_topics", "")
    monkeypatch.setattr(config, "mcp_memory_read_token", TOKEN_MEMORY)
    monkeypatch.setattr(config, "mcp_memory_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_memory_auth, mcp_memory_write_auth, mcp_notes_auth, mcp_read_auth, mcp_write_auth, mcp_practice_auth,
                cats_read_auth, sitter_lists_auth, care_write_auth, care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_limiter", route.DailyLimiter(route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    _clean()
    yield
    _clean()


def post(body=None, headers=H):
    return TestClient(app).post(URL, json=body if body is not None else {}, headers=headers)


def item(user=MARK, **values):
    values.setdefault("type", "clothing")
    values.setdefault("name", f"Куртка {W}")
    return repo.create_item(user, values)


def _wardrobe():
    """Шкаф Тучки: две вещи, вишлист, архив, профиль, мерка, образ, уход."""
    jacket = item(name=f"Куртка {W}", color="синий", material="лён", seasons=["autumn"], purchase_price="12000",
                  wear_notes="с футболкой", photo_public_id="secret-photo")
    boots = item(type="shoes", name="Ботинки Пончик", color="чёрный", size="40")
    item(name=f"Пальто {W}", state="wishlist", priority=1, why_this="тёплое")
    item(name=f"Старый жакет {W}", state="archived")
    repo.add_link(MARK, jacket["id"], {"url": "https://shop.example/x", "price": "100"})
    repo.put_profile_section(MARK, "wear_rules", "без шляп", ["брюки со стрелками"])
    kind = next(t for t in repo.list_measure_types(MARK) if t["unit"] == "см")
    repo.add_measurement(MARK, kind["id"], date(2026, 1, 5), 90)
    repo.add_measurement(MARK, kind["id"], date(2026, 3, 5), 92)
    repo.create_look(MARK, {"title": "Море", "scenario": "прогулка"}, [{"item_id": jacket["id"]}, {"free_text": "шарф"}])
    repo.create_routine(MARK, {"name": "Утро", "steps": ["умыться", "крем"]})
    return jacket, boots, kind


# ── что отдаётся ──────────────────────────────────────────────────────────────

def test_the_whole_view_has_owned_wishlist_profile_measurements_looks_and_routines():
    jacket, boots, kind = _wardrobe()
    r = post()
    assert r.status_code == 200
    body = r.json()
    assert body["note"] == route.NOTE
    names = {i["name"]: i for i in body["items"]}
    assert set(names) == {f"Куртка {W}", "Ботинки Пончик", f"Пальто {W}"}          # архив не входит
    j = names[f"Куртка {W}"]
    assert j["type"] == "одежда" and j["state"] == "owned" and j["color"] == "синий" and j["seasons"] == ["autumn"]
    assert j["wear_notes"] == "с футболкой" and j["price"] == 12000 and j["currency"] == "RUB"
    assert "photo_public_id" not in j and "links" not in j and "source_id" not in j
    assert names[f"Пальто {W}"]["priority"] == 1 and names[f"Пальто {W}"]["why_this"] == "тёплое"
    assert body["items_total"] == 3
    assert body["profile"] == [{"section": "Правила ношения", "text": "без шляп", "entries": ["брюки со стрелками"],
                                "trust": "stated"}]
    m = [x for x in body["measurements"] if x["name"] == kind["name"]]
    assert m == [{"name": kind["name"], "value": 92, "unit": "см", "date": "2026-03-05"}]   # только последнее значение
    assert body["looks"] == [{"title": "Море", "items": [f"Куртка {W}", "шарф"], "scenario": "прогулка"}]
    assert body["routines"] == [{"name": "Утро", "steps": ["умыться", "крем"]}]
    assert "shop.example" not in r.text


def test_query_type_and_state_narrow_the_things_only():
    _wardrobe()
    body = post({"query": W}).json()
    assert {i["name"] for i in body["items"]} == {f"Куртка {W}", f"Пальто {W}"}       # архив не находится и поиском
    assert "profile" in body
    assert [i["name"] for i in post({"type": "shoes"}).json()["items"]] == ["Ботинки Пончик"]
    assert [i["name"] for i in post({"state": "wishlist"}).json()["items"]] == [f"Пальто {W}"]
    only = post({"parts": ["items"]}).json()
    assert set(only) == {"note", "items", "items_total"}


def test_other_owner_gets_nothing_of_the_first():
    _wardrobe()
    item(user=OTHER_MARK, name=f"Чужая шляпа {W}")
    assert all("Чужая" not in i["name"] for i in post().json()["items"])


def test_bad_body_is_422_and_filters_are_not_read_from_the_url():
    for body in ({"type": "spaceship"}, {"state": "archived"}, {"parts": []}, {"parts": ["links"]}, {"query": "x" * 201},
                 {"extra": 1}):
        assert post(body).status_code == 422, body
    c = TestClient(app)
    assert c.get(URL, headers=H).status_code in (404, 405)
    _wardrobe()
    assert len(c.post(URL + "?state=wishlist", json={}, headers=H).json()["items"]) == 3


# ── темы токена ──────────────────────────────────────────────────────────────

def test_topic_setting_narrows_and_unknown_names_open_nothing(monkeypatch):
    _wardrobe()
    monkeypatch.setattr(config, "mcp_obraz_read_topics", "items, profile")
    body = post().json()
    assert set(body) == {"note", "items", "items_total", "profile"}
    assert {i["state"] for i in body["items"]} == {"owned"}                         # вишлист закрыт
    assert all("price" not in i for i in body["items"])                             # цены закрыты
    assert post({"state": "wishlist"}).json()["items"] == []
    monkeypatch.setattr(config, "mcp_obraz_read_topics", "everything,health")
    assert set(post().json()) == {"note"}


def test_scope_from_setting():
    assert obraz_read.WardrobeScope.from_setting("").topics == frozenset(obraz_read.TOPICS)
    assert obraz_read.WardrobeScope.from_setting("Wishlist, nope").topics == frozenset({"wishlist"})


# ── токен и шлюз ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer " + "0" * 40}, {"Authorization": "Basic " + TOKEN},
                                     {"Authorization": f"Bearer {TOKEN_MEMORY}"}, {"Authorization": f"tma {TOKEN}"}])
def test_wrong_or_missing_token_is_401(headers):
    assert post(headers=headers).status_code == 401


def test_ten_bad_attempts_close_the_door_for_the_right_token_too():
    for _ in range(11):
        post(headers={"Authorization": "Bearer " + "1" * 40})
    assert post().status_code == 429


@pytest.mark.parametrize("attr,value", [("mcp_obraz_read_token", "x" * 31), ("mcp_obraz_read_owner_tg_id", 0),
                                        ("mcp_obraz_read_owner_tg_id", 111)])
def test_the_gate_is_off_when_the_token_is_short_or_the_owner_is_unset_or_not_allowed(monkeypatch, attr, value):
    monkeypatch.setattr(config, attr, value)
    assert post().status_code == 401


@pytest.mark.parametrize("other", ["mcp_memory_read_token", "mcp_memory_write_token", "mcp_notes_token", "mcp_write_token",
                                   "mcp_read_token", "mcp_practice_token", "cats_read_token", "booking_service_token"])
def test_the_gate_is_off_when_the_token_equals_another_service_token(monkeypatch, other):
    monkeypatch.setattr(config, other, TOKEN)
    assert post().status_code == 401


@pytest.mark.parametrize("gate_mod,tok_attr,owner_attr", [
    (mcp_read_auth, "mcp_read_token", "mcp_read_owner_tg_id"), (mcp_write_auth, "mcp_write_token", "mcp_write_owner_tg_id"),
    (mcp_practice_auth, "mcp_practice_token", "mcp_practice_owner_tg_id"),
    (mcp_memory_auth, "mcp_memory_read_token", "mcp_memory_read_owner_tg_id"),
    (mcp_memory_write_auth, "mcp_memory_write_token", "mcp_memory_write_owner_tg_id"),
    (mcp_notes_auth, "mcp_notes_token", "mcp_notes_owner_tg_id")])
def test_every_other_mcp_gate_switches_off_when_it_shares_the_wardrobe_token(monkeypatch, gate_mod, tok_attr, owner_attr):
    monkeypatch.setattr(config, tok_attr, "z" * 40)
    monkeypatch.setattr(config, owner_attr, OWNER)
    assert gate_mod._enabled() is True
    monkeypatch.setattr(config, tok_attr, TOKEN)
    assert gate_mod._enabled() is False


def test_the_memory_token_does_not_open_the_wardrobe_and_the_wardrobe_token_not_memory():
    assert post(headers={"Authorization": f"Bearer {TOKEN_MEMORY}"}).status_code == 401
    assert TestClient(app).post("/api/mcp/memory/search", json={"query": W}, headers=H).status_code == 401


def _walk(headers) -> dict:
    from tests.test_mcp_memory_write import ALL_METHODS
    paths: dict = {}
    for r in app.routes:
        p, ms = getattr(r, "path", None), getattr(r, "methods", None)
        if p:
            paths.setdefault(p, set()).update(ms or [])
    c = TestClient(app, raise_server_exceptions=False)
    out = {}
    for path, declared in sorted(paths.items()):
        url = re.sub(r"\{[^}]*\}", "1", path)
        for method in sorted((set(declared) | set(ALL_METHODS)) - {"HEAD", "OPTIONS"}):
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            with_t = c.request(method, url, headers=headers, **kw).status_code
            without = c.request(method, url, **kw).status_code
            norm = lambda code: 401 if code == 429 else code                   # noqa: E731
            out[(method, path)] = (norm(with_t), norm(without), with_t)
    return out


def test_the_gate_is_attached_to_exactly_one_route():
    from fastapi.routing import APIRoute

    def has_gate(dep):
        return any(d.call is gate.mcp_obraz_gate or has_gate(d) for d in dep.dependencies)

    gated = sorted((m, r.path) for r in app.routes if isinstance(r, APIRoute) and has_gate(r.dependant) for m in sorted(r.methods))
    assert gated == [("POST", URL)]


def test_the_wardrobe_token_opens_exactly_one_post_across_all_routes():
    """ГЛАВНЫЙ тест: все маршруты приложения всеми методами с токеном гардероба."""
    walk = _walk(H)
    assert len(walk) > 500
    opened = {k for k, (w, wo, _) in walk.items() if w != wo}
    assert opened == {("POST", URL)}, sorted(opened)
    crashed = [k for k, (_, _, raw) in walk.items() if raw >= 500]
    assert not crashed, crashed
    for key in (("GET", "/api/obraz/items"), ("POST", "/api/obraz/items"), ("GET", "/api/obraz/summary")):
        assert walk[key][0] in (401, 403, 404), key


# ── журнал, отказ, LLM ───────────────────────────────────────────────────────

def test_query_and_item_texts_never_reach_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    _wardrobe()
    assert post({"query": f"{W} совсем-личное"}).status_code == 200

    def explode(*a, **k):
        raise RuntimeError("SELECT ... совсем-личное " + W)

    monkeypatch.setattr(repo, "lookup", explode)
    assert post({"query": f"{W} совсем-личное"}).status_code == 503
    assert "совсем-личное" not in caplog.text and W not in caplog.text


def test_no_llm_is_called(monkeypatch):
    from core import claude_client

    def boom(*a, **k):
        raise AssertionError("гардероб MCP не зовёт LLM")

    monkeypatch.setattr(claude_client, "_create_message", boom)
    _wardrobe()
    assert post({"query": W}).status_code == 200


def test_daily_limit(monkeypatch):
    monkeypatch.setattr(route, "_limiter", route.DailyLimiter(1))
    assert post().status_code == 200
    r = post()
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
