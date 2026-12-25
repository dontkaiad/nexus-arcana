"""tests/test_obraz_api.py — /api/obraz/* with TestClient and a real test database. All data is invented."""
from __future__ import annotations

import re
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from core.db import get_engine
from core.repos import pg_obraz_import_repo as imports
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

MARK = "test-obraz-api"
TG = 700000098


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id == MARK))


@pytest.fixture
def api():
    app.dependency_overrides[current_user_id] = lambda: TG
    with patch("miniapp.backend.routes.obraz.get_user_id", AsyncMock(return_value=MARK)):
        try:
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()


def _obraz_routes():
    for route in app.routes:
        if getattr(route, "path", "").startswith("/api/obraz"):
            for method in route.methods:
                yield method, re.sub(r"\{[^}]+\}", "1", route.path)


def test_every_obraz_route_requires_login():
    routes = list(_obraz_routes())
    assert len(routes) > 20
    client = TestClient(app)
    for method, path in routes:
        response = client.request(method, path, json={})
        assert response.status_code in (401, 422), (method, path, response.status_code)
        if response.status_code == 422:                      # body validation may answer first: no data leaks
            assert all(e["loc"][0] in ("body", "query") for e in response.json()["detail"])
    for method, path in routes:
        if method == "GET" and not path.endswith(("look-cost", "lookup", "care-marks")):       # those need a query
            assert client.get(path).status_code == 401, path


def test_unknown_user_is_forbidden():
    app.dependency_overrides[current_user_id] = lambda: TG
    try:
        with patch("miniapp.backend.routes.obraz.get_user_id", AsyncMock(return_value=None)):
            assert TestClient(app).get("/api/obraz/items").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_empty_lists(api):
    assert api.get("/api/obraz/items").json() == {"total": 0, "items": []}
    assert api.get("/api/obraz/routines").json() == {"total": 0, "routines": []}
    assert api.get("/api/obraz/profile").json() == {"total": 0, "sections": []}
    assert api.get("/api/obraz/measurements").json() == {"total": 0, "measurements": []}
    assert api.get("/api/obraz/lookup", params={"q": "свитер"}).json() == {"total": 0, "items": []}
    assert api.get("/api/obraz/summary").json()["total"] == 0


def test_item_crud_links_analogs_and_cost(api):
    created = api.post("/api/obraz/items", json={"type": "shoes", "name": "Ботинки А", "purchase_price": 10.5})
    assert created.status_code == 201
    a = created.json()["id"]
    b = api.post("/api/obraz/items", json={"type": "shoes", "name": "Ботинки Б", "state": "wishlist"}).json()["id"]

    patched = api.patch(f"/api/obraz/items/{a}", json={"color": "синий"}).json()
    assert patched["color"] == "синий" and patched["name"] == "Ботинки А"

    link = api.post(f"/api/obraz/items/{b}/links", json={"url": "https://example.invalid/b", "price": 20})
    assert link.status_code == 201
    assert api.patch(f"/api/obraz/links/{link.json()['id']}", json={"price": 15}).json()["price"] == 15
    assert api.put(f"/api/obraz/items/{a}/analogs/{b}").json() == {"ok": True}
    card = api.get(f"/api/obraz/items/{a}").json()
    assert [i["id"] for i in card["analogs"]] == [b]

    cost = api.get("/api/obraz/look-cost", params=[("ids", a), ("ids", b)]).json()
    assert cost == {"count": 2, "total": 10.5, "total_approx": False, "total_other": {}, "from_links": 15,
                    "from_links_approx": False, "from_links_other": {}, "unpriced": []}

    assert api.delete(f"/api/obraz/items/{a}/analogs/{b}").status_code == 200
    assert api.delete(f"/api/obraz/links/{link.json()['id']}").status_code == 200
    assert api.delete(f"/api/obraz/items/{a}").status_code == 200
    assert api.get(f"/api/obraz/items/{a}").status_code == 404


def test_errors(api):
    assert api.post("/api/obraz/items", json={"name": "без типа"}).status_code == 422
    assert api.post("/api/obraz/items", json={"type": "shoes", "name": "x", "unknown": 1}).status_code == 422
    assert api.get("/api/obraz/items", params={"state": "lost"}).status_code == 422
    assert api.patch("/api/obraz/items/999999999", json={"color": "x"}).status_code == 404
    item = api.post("/api/obraz/items", json={"type": "care", "name": "Крем А"}).json()["id"]
    assert api.patch(f"/api/obraz/items/{item}", json={}).status_code == 422
    assert api.patch(f"/api/obraz/items/{item}", json={"name": None}).status_code == 422
    assert api.post(f"/api/obraz/items/{item}/links", json={"url": "ftp://example.invalid"}).status_code == 422
    assert api.get("/api/obraz/look-cost", params={"ids": 999999999}).status_code == 404


def test_routines_profile_measurements(api):
    routine = api.post("/api/obraz/routines", json={"name": "Утро", "steps": ["шаг 1"]}).json()["id"]
    assert api.patch(f"/api/obraz/routines/{routine}", json={"periodicity": "раз в неделю"}).status_code == 200
    assert api.delete(f"/api/obraz/routines/{routine}").status_code == 200

    assert api.put("/api/obraz/profile/wear_rules", json={"entries": ["правило 1"]}).status_code == 200
    assert api.get("/api/obraz/profile").json()["sections"][0]["entries"] == ["правило 1"]
    assert api.put("/api/obraz/profile/diet", json={}).status_code == 422
    assert api.delete("/api/obraz/profile/wear_rules").status_code == 200

    common = api.get("/api/obraz/measure-types").json()
    assert common["total"] >= 12 and {"name", "unit", "common"} <= set(common["types"][0])
    own = api.post("/api/obraz/measure-types", json={"name": "проверочная", "unit": "см"})
    assert own.status_code == 201
    assert api.post("/api/obraz/measure-types", json={"name": "Проверочная", "unit": "кг"}).status_code == 422
    body = {"type_id": own.json()["id"], "measured_on": "2026-01-01", "value": 11}
    added = api.post("/api/obraz/measurements", json=body)
    assert added.status_code == 201
    assert added.json()["value"] == 11 and isinstance(added.json()["value"], float)
    assert added.json()["name"] == "проверочная" and added.json()["unit"] == "см"
    assert api.post("/api/obraz/measurements", json={**body, "value": 4000}).status_code == 422
    assert api.post("/api/obraz/measurements", json={**body, "type_id": 999999999}).status_code == 404
    assert api.post("/api/obraz/measurements", json={**body, "unit": "кг"}).status_code == 422
    assert api.get("/api/obraz/measurements", params={"type_id": own.json()["id"]}).json()["total"] == 1
    assert api.delete(f"/api/obraz/measurements/{added.json()['id']}").status_code == 200


def test_import_review_commit_and_reports(api):
    assert api.get("/api/obraz/sources").json() == {"total": 0, "sources": []}
    assert api.get("/api/obraz/import/coverage").json() == {"sources": [], "fragments": 0, "unmapped": 0}
    assert api.get("/api/obraz/import/conflicts").json() == {"total": 0, "conflicts": []}
    assert api.get("/api/obraz/looks").json() == {"total": 0, "looks": []}
    assert api.get("/api/obraz/guides").json() == {"total": 0, "guides": []}

    source_id = imports.load_document(MARK, {
        "source": {"origin": "file", "title": "Пример", "priority": 1, "raw_text": "выдуманный текст"},
        "fragments": [
            {"target_type": "wishlist", "payload": {"type": "care", "name": "Бальзам", "purchase_no": 4}},
            {"target_type": "unmapped", "payload": {"text": "хвост"}},
            {"target_type": "look", "payload": {"title": "Выход", "items": [{"purchase_no": 4}]}},
        ]})["source_id"]
    assert api.get(f"/api/obraz/sources/{source_id}").json()["raw_text"] == "выдуманный текст"
    assert api.get("/api/obraz/sources/999999999").status_code == 404

    rows = api.get("/api/obraz/import/staging", params={"source_id": source_id}).json()["rows"]
    assert len(rows) == 3 and "user_id" not in rows[0]
    wish, tail, look = (r["id"] for r in rows)
    assert api.get("/api/obraz/import/staging", params={"target_type": "unmapped"}).json()["total"] == 1
    assert api.get("/api/obraz/import/staging", params={"status": "nope"}).status_code == 422
    assert api.patch(f"/api/obraz/import/staging/{tail}", json={"status": "approved"}).status_code == 422
    assert api.patch(f"/api/obraz/import/staging/{wish}", json={"notes": "проверено"}).json()["notes"] == "проверено"
    assert api.patch("/api/obraz/import/staging/999999999", json={"notes": "x"}).status_code == 404

    assert api.post("/api/obraz/import/status", json={"ids": [wish, tail, look], "status": "approved"}).json() == {
        "changed": 2, "skipped": 1}
    assert api.post("/api/obraz/import/commit", json={}).json() == {"committed": 2, "legacy": 0, "failed": []}
    entry = api.get("/api/obraz/looks").json()["looks"][0]["entries"][0]
    assert entry["item"]["name"] == "Бальзам" and entry["item"]["state"] == "wishlist"
    coverage = api.get("/api/obraz/import/coverage").json()
    assert coverage["unmapped"] == 1 and coverage["sources"][0]["by_status"] == {"pending": 1, "committed": 2}


def test_new_item_fields_and_verdicts(api):
    body = {"type": "care", "name": "Сыворотка", "state": "wishlist", "purchase_no": 1, "composition": "вода",
            "volume": "30 мл", "opened_on": "2026-01-02", "expires_on": "2027-01-02", "areas": ["лицо"],
            "usage_frequency": "вечером", "routine_order": 3, "attrs": {"k": "v"}}
    item = api.post("/api/obraz/items", json=body).json()
    assert {k: item[k] for k in body} == body and item["trust"] == "stated" and item["source_id"] is None
    taken = api.post("/api/obraz/items", json={**body, "name": "Другая"})
    assert taken.status_code == 422 and taken.json()["detail"] == "purchase number is taken"
    assert api.patch(f"/api/obraz/items/{item['id']}", json={"source_id": 1}).status_code == 422
    other = api.post("/api/obraz/items", json={"type": "care", "name": "Замена"}).json()
    link = api.post(f"/api/obraz/items/{item['id']}/links", json={
        "url": "https://example.invalid/s", "verdict": "backup", "verdict_reason": "дорого"}).json()
    assert (link["verdict"], link["verdict_reason"]) == ("backup", "дорого")
    assert api.patch(f"/api/obraz/links/{link['id']}", json={"verdict": "great"}).status_code == 422
    path = f"/api/obraz/items/{item['id']}/analogs/{other['id']}"
    assert api.put(path).status_code == 200                     # no body: just the pair
    assert api.put(path, json={"verdict": "fits", "price": 12, "price_date": "2026-03-01", "shop": "А"}).status_code == 200
    pair = api.get(f"/api/obraz/items/{item['id']}").json()["analogs"][0]["pair"]
    assert pair == {"verdict": "fits", "verdict_reason": None, "price": 12.0, "price_date": "2026-03-01", "shop": "А",
                    "currency": "RUB", "rub": 12.0, "rate_date": None}



def test_item_link_routine_and_measurement_extras_through_the_api(api):
    item = api.post("/api/obraz/items", json={"type": "clothing", "name": "Проба", "state": "rejected", "role": "avoid",
                                              "size": "S", "material": "лён", "replace_when": "сразу"}).json()
    assert (item["state"], item["role"], item["size"]) == ("rejected", "avoid", "S")
    assert api.get("/api/obraz/items").json()["total"] == 0
    assert api.get("/api/obraz/items?state=rejected").json()["total"] == 1
    assert api.patch(f"/api/obraz/items/{item['id']}", json={"role": "main"}).status_code == 422
    link = api.post(f"/api/obraz/items/{item['id']}/links",
                    json={"url": "https://example.invalid/p", "promo_until": "2026-04-01"}).json()
    assert link["promo_until"] == "2026-04-01"
    routine = api.post("/api/obraz/routines", json={"name": "Проба", "schedule_kind": "weekly",
                                                    "steps": [{"text": "раз", "item_id": item["id"]}]}).json()
    assert routine["steps"] == [{"order": 1, "text": "раз", "item_id": item["id"]}]
    assert api.patch(f"/api/obraz/routines/{routine['id']}", json={"schedule_kind": "hourly"}).status_code == 422
    assert api.post("/api/obraz/routines", json={"name": "Чужое", "steps": [{"text": "x", "item_id": 10**9}]}).status_code == 404
    kind = api.get("/api/obraz/measure-types").json()["types"][0]["id"]
    body = {"type_id": kind, "measured_on": "2026-01-05", "value": 100}
    assert api.post("/api/obraz/measurements", json=body).json()["date_precision"] == "exact"
    assert api.post("/api/obraz/measurements", json={**body, "date_precision": "approx"}).json()["date_precision"] == "approx"
    assert api.post("/api/obraz/measurements", json={**body, "date_precision": "about"}).status_code == 422
    assert api.get("/api/obraz/targets").json() == {"total": 0, "targets": []}
    assert api.get("/api/obraz/services").json() == {"total": 0, "services": []}


def test_a_thing_is_counted_towards_a_target_by_hand_through_the_api(api):
    item = repo.create_item(MARK, {"type": "clothing", "name": "Водолазка"})
    target = repo.create_target(MARK, {"category": "Водолазки", "target_qty": 1})
    url = f"/api/obraz/targets/{target['id']}/items/{item['id']}"
    assert api.put(url).json() == {"ok": True}
    found, = api.get("/api/obraz/summary").json()["targets"]
    assert (found["have"], [i["name"] for i in found["counted"]]) == (1, ["Водолазка"])
    assert api.put(url, json={"qty": 0}).status_code == 422
    assert api.put(url, json={"qty": 1, "extra": 1}).status_code == 422
    assert api.put(f"/api/obraz/targets/{target['id']}/items/999999999").status_code == 404
    assert api.put(f"/api/obraz/targets/999999999/items/{item['id']}").status_code == 404
    assert api.delete(url).json() == {"ok": True}
    assert api.delete(url).status_code == 404
    assert api.get("/api/obraz/targets").json()["targets"][0]["have"] == 0


def test_the_plan_is_kept_through_the_api(api):
    made = api.post("/api/obraz/targets", json={"category": "Серьги", "target_qty": 2, "type": "jewelry"})
    assert made.status_code == 201
    target = made.json()
    url = f"/api/obraz/targets/{target['id']}"
    assert api.post("/api/obraz/targets", json={"category": "серьги", "target_qty": 1}).json()["detail"] == "target exists"
    assert api.post("/api/obraz/targets", json={"category": "Кольца"}).status_code == 422          # no quantity
    assert api.post("/api/obraz/targets", json={"category": "Кольца", "target_qty": 1, "source_id": 1}).status_code == 422
    changed = api.patch(url, json={"spec": "гвоздики", "target_qty": 4}).json()
    assert (changed["category"], changed["spec"], changed["target_qty"], changed["type"]) == ("Серьги", "гвоздики", 4, "jewelry")
    assert api.patch(url, json={"type": "food"}).status_code == 422
    assert api.patch(url, json={}).status_code == 422
    assert api.patch("/api/obraz/targets/999999999", json={"note": "x"}).status_code == 404
    item = repo.create_item(MARK, {"type": "jewelry", "name": "Гвоздики серебряные"})
    assert api.put(f"{url}/items/{item['id']}").json() == {"ok": True}
    assert api.delete(url).json() == {"ok": True}
    assert api.delete(url).status_code == 404
    assert api.get("/api/obraz/targets").json() == {"total": 0, "targets": []}
    assert api.get(f"/api/obraz/items/{item['id']}").status_code == 200                           # the thing stays


def test_somebody_elses_target_is_not_found(api):
    other = "test-obraz-api-other"
    target = repo.create_target(other, {"category": "Чужое", "target_qty": 1})
    try:
        assert api.patch(f"/api/obraz/targets/{target['id']}", json={"note": "x"}).status_code == 404
        assert api.delete(f"/api/obraz/targets/{target['id']}").status_code == 404
        assert repo.list_targets(other)[0]["note"] is None
    finally:
        with get_engine().begin() as conn:
            for table in reversed(metadata.sorted_tables):
                conn.execute(delete(table).where(table.c.user_id == other))


def test_a_look_is_filled_field_by_field(api):
    look = repo.create_look(MARK, {"title": "Прогулка", "weather": "дождь"}, [{"free_text": "что угодно"}])
    url = f"/api/obraz/looks/{look['id']}"
    changed = api.patch(url, json={"scenario": "парк", "seasons": ["spring", "autumn"]}).json()
    assert (changed["scenario"], changed["seasons"], changed["weather"], changed["title"]) == (
        "парк", ["spring", "autumn"], "дождь", "Прогулка")
    assert api.patch(url, json={"weather": None}).json()["weather"] is None
    listed, = api.get("/api/obraz/looks").json()["looks"]
    assert listed["scenario"] == "парк" and [e["free_text"] for e in listed["entries"]] == ["что угодно"]
    assert api.patch(url, json={"seasons": ["monsoon"]}).status_code == 422
    assert api.patch(url, json={"title": " "}).status_code == 422
    assert api.patch(url, json={}).status_code == 422
    assert api.patch("/api/obraz/looks/999999999", json={"notes": "x"}).status_code == 404


def test_somebody_elses_look_is_not_found(api):
    other = "test-obraz-api-other"
    look = repo.create_look(other, {"title": "Чужой"}, [{"free_text": "x"}])
    try:
        assert api.patch(f"/api/obraz/looks/{look['id']}", json={"notes": "x"}).status_code == 404
    finally:
        with get_engine().begin() as conn:
            for table in reversed(metadata.sorted_tables):
                conn.execute(delete(table).where(table.c.user_id == other))


def test_a_look_is_made_changed_and_deleted_by_hand(api):
    coat = repo.create_item(MARK, {"type": "clothing", "name": "Пальто"})
    made = api.post("/api/obraz/looks", json={
        "title": "Город", "seasons": ["autumn"],
        "entries": [{"item_id": coat["id"]}, {"free_text": "чёрные ботинки"}, {"purchase_no": 7}]})
    assert made.status_code == 201 and made.json()["source_id"] is None
    look_id = made.json()["id"]
    listed, = api.get("/api/obraz/looks").json()["looks"]
    assert [(e["item"] or {}).get("id") for e in listed["entries"]] == [coat["id"], None, None]
    assert [e["free_text"] for e in listed["entries"]] == [None, "чёрные ботинки", None]

    changed = api.patch(f"/api/obraz/looks/{look_id}", json={"title": "Город вечером", "entries": [{"free_text": "шарф"}]})
    assert changed.status_code == 200 and changed.json()["title"] == "Город вечером"
    listed, = api.get("/api/obraz/looks").json()["looks"]
    assert [e["free_text"] for e in listed["entries"]] == ["шарф"] and listed["seasons"] == ["autumn"]

    assert api.post("/api/obraz/looks", json={"title": ""}).status_code == 422
    assert api.post("/api/obraz/looks", json={"title": "Пусто", "entries": [{}]}).status_code == 422
    assert api.patch(f"/api/obraz/looks/{look_id}", json={"entries": [{"item_id": 999999999}]}).status_code == 404
    assert api.delete(f"/api/obraz/looks/{look_id}").status_code == 200
    assert api.delete(f"/api/obraz/looks/{look_id}").status_code == 404
    assert repo.get_item(MARK, coat["id"]) is not None                    # the thing stays


def test_a_changed_formula_makes_an_imported_look_the_owners(api):
    look = repo.create_look(MARK, {"title": "Из капсулы"}, [{"free_text": "x"}])
    with get_engine().begin() as conn:
        conn.execute(repo.looks_t.update().where(repo.looks_t.c.id == look["id"]).values(trust="ai_generated"))
    words = api.patch(f"/api/obraz/looks/{look['id']}", json={"notes": "только слова"}).json()
    assert words["trust"] == "ai_generated"                                   # words alone keep the origin
    formula = api.patch(f"/api/obraz/looks/{look['id']}", json={"entries": [{"free_text": "y"}]}).json()
    assert (formula["trust"], formula["source_id"]) == ("stated", None)


def test_somebody_elses_look_cannot_be_deleted_or_get_my_things(api):
    other = "test-obraz-api-other"
    look = repo.create_look(other, {"title": "Чужой"}, [{"free_text": "x"}])
    theirs = repo.create_item(other, {"type": "clothing", "name": "Чужая вещь"})
    try:
        assert api.delete(f"/api/obraz/looks/{look['id']}").status_code == 404
        assert api.post("/api/obraz/looks", json={"title": "Мой", "entries": [{"item_id": theirs["id"]}]}).status_code == 404
        assert api.get("/api/obraz/looks").json()["looks"] == []
    finally:
        with get_engine().begin() as conn:
            for table in reversed(metadata.sorted_tables):
                conn.execute(delete(table).where(table.c.user_id == other))


def test_a_thing_is_put_up_for_sale_with_its_price_and_place(api):
    item = repo.create_item(MARK, {"type": "clothing", "name": "Парка"})
    url = f"/api/obraz/items/{item['id']}"
    sold = api.patch(url, json={"condition": "selling", "sale_price": 4500, "sale_currency": "₽", "sale_where": "Авито"}).json()
    assert (sold["condition"], sold["sale_price"], sold["sale_currency"], sold["sale_where"]) == (
        "selling", 4500, "RUB", "Авито")
    back = api.patch(url, json={"condition": "in_use"}).json()
    assert (back["condition"], back["sale_price"], back["sale_where"]) == ("in_use", 4500, "Авито")   # kept until cleared
    cleared = api.patch(url, json={"sale_price": None, "sale_where": None}).json()
    assert (cleared["sale_price"], cleared["sale_where"]) == (None, None)
    assert api.patch(url, json={"sale_currency": "GBP"}).status_code == 422
    assert api.patch(url, json={"sale_price": -1}).status_code == 422
    assert api.patch(url, json={"sale_where": "x" * 121}).status_code == 422
    api.patch(url, json={"condition": "selling"})
    assert api.get("/api/obraz/summary").json()["owned"]["selling"] == 1


def test_a_thing_for_sale_does_not_count_towards_the_plan():
    base = {"state": "owned", "availability": None, "role": None}
    assert repo._on_hand({**base, "condition": "in_use"})
    assert not repo._on_hand({**base, "condition": "selling"})


def test_similar_things_are_found_before_a_copy_is_added(api):
    make = lambda **kw: repo.create_item(MARK, {"type": "clothing", **kw})
    bomber = make(name="Бомбер хаки оверсайз", color="хаки")
    make(name="Чёрная футболка", color="чёрный")
    make(name="Белая футболка", color="белый")
    make(name="Старый бомбер", state="archived")
    boots = repo.create_item(MARK, {"type": "shoes", "name": "Бомбер-ботинки"})

    found = api.get("/api/obraz/items/similar", params={"name": "хаки бомбер", "type": "clothing"}).json()["items"]
    assert [i["id"] for i in found] == [bomber["id"]]                  # archived and another type are left out
    assert [i["name"] for i in repo.similar_items(MARK, "Кожаную куртку")] == []
    make(name="Кожаная куртка")
    assert [i["name"] for i in repo.similar_items(MARK, "кожаную куртку")] == ["Кожаная куртка"]   # word forms meet
    tees = repo.similar_items(MARK, "футболка", type="clothing", color="чёрный")
    assert [t["name"] for t in tees][:1] == ["Чёрная футболка"]       # the colour puts the same one first
    assert "Белая футболка" not in [t["name"] for t in repo.similar_items(MARK, "Чёрная футболка", color="чёрный")]
    assert api.get("/api/obraz/items/similar", params={"name": "хаки бомбер", "type": "clothing", "exclude": bomber["id"]}).json()["items"] == []
    assert api.get("/api/obraz/items/similar", params={"name": "и в"}).json()["items"] == []
    assert api.get("/api/obraz/items/similar", params={"name": "x", "type": "spaceship"}).status_code == 422
    assert boots["id"] not in [i["id"] for i in found]


def test_the_imports_note_on_a_target_is_edited_and_removed(api):
    target = repo.create_target(MARK, {"category": "Верхняя одежда", "target_qty": 2, "attrs": {"links_note": "устарело", "x": 1}})
    url = f"/api/obraz/targets/{target['id']}"
    changed = api.patch(url, json={"links_note": "две куртки, одна дублёнка"}).json()
    assert changed["attrs"] == {"links_note": "две куртки, одна дублёнка", "x": 1} and changed["source_id"] is None
    assert api.patch(url, json={"links_note": None}).json()["attrs"] == {"x": 1}
    assert api.patch(url, json={"links_note": "x" * 1001}).status_code == 422


def test_today_gives_the_date_in_her_time_zone_and_the_weather_without_a_model_call(api):
    from datetime import date
    weather = {"city": "Тучкоград", "temp": -6, "code": 71, "kind": "snow", "description": "Снег"}
    with patch("miniapp.backend.routes.obraz.today_user_tz", AsyncMock(return_value=(date(2026, 12, 21), 5))), \
         patch("miniapp.backend.routes.weather.weather_without_tip", AsyncMock(return_value=weather)):
        body = api.get("/api/obraz/today").json()
    assert body.pop("care_day")                    # tests/test_today_module.py checks its night boundary
    assert body == {"today": "2026-12-21", "tz_offset": 5, "weather": weather}
    with patch("miniapp.backend.routes.obraz.today_user_tz", AsyncMock(return_value=(date(2026, 12, 21), 3))), \
         patch("miniapp.backend.routes.weather.weather_without_tip", AsyncMock(side_effect=RuntimeError("down"))):
        assert api.get("/api/obraz/today").json()["weather"] is None


@pytest.mark.asyncio
async def test_the_atelier_weather_reads_the_widget_cache_and_never_asks_a_model():
    from miniapp.backend.routes import weather as w
    cached = {"city": "Тучкоград", "temp": 3, "code": 3, "kind": "cloudy", "description": "Пасмурно", "tip": "совет"}
    with patch.object(w, "_cached", return_value=cached), patch.object(w, "_generate_tip", AsyncMock()) as tip:
        got = await w.weather_without_tip(TG)
    assert got == {"city": "Тучкоград", "temp": 3, "code": 3, "kind": "cloudy", "description": "Пасмурно"}
    tip.assert_not_called()


@pytest.mark.asyncio
async def test_the_atelier_weather_finds_the_city_inside_a_whole_memory_fact_and_falls_back_to_the_time_zone():
    from miniapp.backend.routes import weather as w
    tz = type("Fact", (), {"fact": "Europe/Moscow"})()
    tried = []

    async def fetch(city, ok=("Saint Petersburg",)):
        tried.append(city)
        return {"city": "Санкт-Петербург", "temp": -6, "code": 3, "kind": "cloudy", "description": "Пасмурно"} if city in ok else None

    with patch.object(w, "_cached", return_value=None), patch.object(w, "get_user_id", AsyncMock(return_value="u")), \
         patch.object(w, "_resolve_city_from_memory", AsyncMock(return_value="Кай: живёт в Санкт-Петербурге с котом Тучкой")), \
         patch.object(w._memory_repo, "find_by_exact_key", AsyncMock(return_value=[tz])), \
         patch.object(w, "_fetch_openmeteo", fetch):
        got = await w.weather_without_tip(TG)
    assert tried == ["Saint Petersburg"] and got["temp"] == -6
    tried.clear()

    async def only_moscow(city):
        return await fetch(city, ok=("Moscow",))

    with patch.object(w, "_cached", return_value=None), patch.object(w, "get_user_id", AsyncMock(return_value="u")), \
         patch.object(w, "_resolve_city_from_memory", AsyncMock(return_value="Тучкоград где-то там")), \
         patch.object(w._memory_repo, "find_by_exact_key", AsyncMock(return_value=[tz])), \
         patch.object(w, "_fetch_openmeteo", only_moscow):
        got = await w.weather_without_tip(TG)
    assert tried == ["Тучкоград где-то там", "Moscow"] and got is not None


def test_where_she_lives_wins_over_a_city_she_likes_or_visits_and_a_person_s_city_never_counts():
    from miniapp.backend.routes import weather as w
    from core.repos.pg_memory_repo import Memory
    facts = [Memory(id="1", fact="Кай: любит Казань как город", updated_at="2026-12-20"),
             Memory(id="2", fact="Кай: часто бывает в Москве", updated_at="2026-12-21"),
             Memory(id="3", fact="Пончик живёт в Сочи", updated_at="2026-12-22", person_id=7),
             Memory(id="4", fact="Кай живёт в Санкт-Петербурге", updated_at="2026-12-19")]
    assert w._lives_in(facts) == "Saint Petersburg"
    assert w._lives_in(facts[:3]) is None
    assert w._extract_city_from_text("Кай: живёт в Санкт-Петербурге") == "Saint Petersburg"
    assert w._extract_city_from_text("город: СПб") == "Saint Petersburg"


def test_care_marks_keep_the_history_count_uses_and_set_a_pack_running_low(api):
    from datetime import date
    cream = api.post("/api/obraz/items", json={"type": "care", "name": "Крем Тучка", "uses_per_pack": 6,
                                                "availability": "in_stock"}).json()
    routine = api.post("/api/obraz/routines", json={"name": "Вечер", "steps": [
        {"order": 1, "text": "умыться"}, {"order": 2, "text": "крем", "item_id": cream["id"]}]}).json()
    day = date(2026, 12, 21)
    with patch("miniapp.backend.routes.obraz.today_user_tz", AsyncMock(return_value=(day, 3))):
        put = lambda **b: api.put("/api/obraz/care-marks", json={"routine_id": routine["id"], **b})   # noqa: E731
        assert put(step_order=1).json() == {"done": True}
        assert put(step_order=1).status_code == 200                       # twice on one day is one mark
        for n in range(1, 5):
            r = put(step_order=2, done_on=f"2026-12-{16 + n}").json()
            assert r["item"]["uses"] == n and r["item"]["low_now"] is False
        r = put(step_order=2).json()                                      # the fifth use of six: running low
        assert r["item"]["uses"] == 5 and r["item"]["low_now"] is True and r["item"]["availability"] == "running_low"
        assert api.get(f"/api/obraz/items/{cream['id']}").json()["availability"] == "running_low"
        assert put(step_order=2, done=False).json()["item"]["uses"] == 4
        assert put(step_order=9).status_code == 422
        assert put(step_order=1, done_on="2026-12-22").status_code == 422  # not a day ahead
    got = api.get("/api/obraz/care-marks", params={"from": "2026-12-15", "to": "2026-12-21"}).json()
    assert {(m["step_order"], m["done_on"]) for m in got["marks"]} == {
        (1, "2026-12-21"), (2, "2026-12-17"), (2, "2026-12-18"), (2, "2026-12-19"), (2, "2026-12-20")}
    assert got["uses"] == {str(cream["id"]): 4}
    assert api.get("/api/obraz/care-marks", params={"from": "2026-01-01", "to": "2026-12-21"}).status_code == 422
