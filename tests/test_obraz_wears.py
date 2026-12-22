"""tests/test_obraz_wears.py — the wear log («Надела») and the random look, repo and API. All data is invented."""
from __future__ import annotations

import random
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos import pg_obraz_wear_repo as wears
from core.repos.obraz_tables import metadata
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

MARK = "test-obraz-wears"
OTHER = "test-obraz-wears-other"
TG = 700000097
TODAY = date(2026, 12, 19)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER])))


@pytest.fixture
def api():
    app.dependency_overrides[current_user_id] = lambda: TG
    with patch("miniapp.backend.routes.obraz.get_user_id", AsyncMock(return_value=MARK)), \
         patch("miniapp.backend.routes.obraz.today_user_tz", AsyncMock(return_value=(TODAY, 3))):
        try:
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()


def make(user=MARK, **values):
    values.setdefault("type", "clothing")
    values.setdefault("name", "Свитер Тучка")
    return repo.create_item(user, values)


def look(title, items=(), user=MARK, **values):
    entries = [{"item_id": i["id"]} for i in items] + [{"free_text": t} for t in values.pop("free", [])]
    return repo.create_look(user, {"title": title, **values}, entries or [{"free_text": "что угодно"}])


# ── the wear log ─────────────────────────────────────────────────────────────

def test_a_thing_is_marked_once_a_day_and_the_mark_can_be_taken_back():
    item = make()
    first = wears.mark_worn(MARK, item["id"], TODAY, TODAY)
    assert wears.mark_worn(MARK, item["id"], TODAY, TODAY)["id"] == first["id"]
    wears.mark_worn(MARK, item["id"], TODAY - timedelta(days=4), TODAY)
    summary = wears.wears_of(MARK, repo.item_card(MARK, item["id"]), TODAY)
    assert (summary["count"], summary["last_worn_on"], summary["days_since"]) == (2, "2026-12-19", 0)
    assert [r["worn_on"] for r in summary["recent"]] == ["2026-12-19", "2026-12-15"]
    assert wears.unmark(MARK, first["id"]) and not wears.unmark(MARK, first["id"])
    assert wears.wears_of(MARK, repo.item_card(MARK, item["id"]), TODAY)["days_since"] == 4


def test_cost_of_one_wear_is_the_paid_price_over_the_wears():
    paid = make(purchase_price=9000, purchased_on=date(2026, 1, 5))
    for back in (0, 1, 2):
        wears.mark_worn(MARK, paid["id"], TODAY - timedelta(days=back), TODAY)
    card = repo.item_card(MARK, paid["id"])
    assert wears.wears_of(MARK, card, TODAY)["per_wear"] == 3000
    unpriced = make(name="Без цены")
    wears.mark_worn(MARK, unpriced["id"], TODAY, TODAY)
    assert wears.wears_of(MARK, repo.item_card(MARK, unpriced["id"]), TODAY)["per_wear"] is None
    never = make(name="Новая", purchase_price=100)
    assert wears.wears_of(MARK, repo.item_card(MARK, never["id"]), TODAY) == {
        "count": 0, "last_worn_on": None, "days_since": None, "recent": [], "per_wear": None, "per_wear_approx": False}


@pytest.mark.parametrize("state", ["wishlist", "archived", "rejected"])
def test_only_a_thing_at_hand_is_worn(state):
    item = make(state=state)
    with pytest.raises(ValueError):
        wears.mark_worn(MARK, item["id"], TODAY, TODAY)


def test_no_mark_in_the_future_or_on_somebody_elses_thing():
    item = make()
    with pytest.raises(ValueError):
        wears.mark_worn(MARK, item["id"], TODAY + timedelta(days=1), TODAY)
    with pytest.raises(repo.NotFound):
        wears.mark_worn(OTHER, item["id"], TODAY, TODAY)
    mark = wears.mark_worn(MARK, item["id"], TODAY, TODAY)
    assert not wears.unmark(OTHER, mark["id"])


def test_a_look_marks_its_things_at_hand_and_skips_the_rest():
    top, boots = make(name="Боди"), make(type="shoes", name="Ботинки Пончик")
    wanted = make(name="Куртка", state="wishlist")
    formula = look("Город", [top, boots, wanted], free=["цепь"])
    result = wears.mark_look_worn(MARK, formula["id"], TODAY, TODAY)
    assert sorted(result["marked"]) == sorted([top["id"], boots["id"]]) and result["skipped"] == 2
    assert wears.last_worn(MARK) == {top["id"]: TODAY, boots["id"]: TODAY}
    with pytest.raises(repo.NotFound):
        wears.mark_look_worn(OTHER, formula["id"], TODAY, TODAY)
    with pytest.raises(ValueError):
        wears.mark_look_worn(MARK, look("Пусто")["id"], TODAY, TODAY)


def test_a_thing_gone_takes_its_wears_with_it():
    item = make()
    wears.mark_worn(MARK, item["id"], TODAY, TODAY)
    repo.delete_item(MARK, item["id"])
    assert wears.last_worn(MARK) == {}


# ── the random look ──────────────────────────────────────────────────────────

def test_filters_by_occasion_season_and_weather():
    a, b, c = make(name="Карго"), make(name="Боди"), make(name="Свитер")
    forest = look("Лесная прогулка", [a], scenario="в лесу, тропа", seasons=["autumn"], weather="прохладно, ветер")
    bar = look("Вечер", [b], scenario="бар с друзьями", seasons=[], weather="")
    winter = look("Тёплый", [c], scenario="город", seasons=["winter"], weather="мороз")
    pick = lambda **kw: wears.random_look(MARK, TODAY, rng=random.Random(1), **kw)
    assert pick(scenario="лес")["look"]["id"] == forest["id"]
    assert pick(scenario="бар", season="winter")["look"]["id"] == bar["id"]     # no seasons: not tied to one
    assert pick(season="winter", weather="cold")["look"]["id"] == winter["id"]
    assert pick(weather="cool")["look"]["id"] == forest["id"]
    nothing = pick(scenario="ресторан")
    assert nothing["look"] is None and nothing["matching"] == 0
    assert {pick(scenario="")["matching"]} == {3}


def test_a_look_whose_weather_names_degrees_fits_by_the_temperature():
    assert wears.temp_range("от 0 до -5") == (-5, 0)
    assert wears.temp_range("от +12 до +3") == (3, 12)
    assert wears.temp_range("−10 и ниже") == (-99, -10)
    assert wears.temp_range("мороз") is None
    a, b, c = make(name="Карго"), make(name="Свитшот"), make(name="Дублёнка")
    near_zero = look("Город", [a], weather="от 0 до -5")
    mild = look("Прохлада", [b], weather="от +12 до +3")
    frost = look("Мороз", [c], weather="-10 и ниже")
    pick = lambda **kw: wears.random_look(MARK, TODAY, rng=random.Random(1), **kw)
    assert pick(weather="cool", temp=1)["look"]["id"] == near_zero["id"]          # +1 is a degree off «0…−5»
    assert pick(weather="cool", temp=8)["look"]["id"] == mild["id"]
    assert pick(weather="cold", temp=-14)["look"]["id"] == frost["id"]
    assert pick(weather="cool", temp=30)["look"] is None


def test_a_look_with_things_to_buy_is_not_offered():
    owned, wanted = make(name="Карго"), make(name="Ботинки", state="wishlist")
    look("Урбекс", [owned, wanted], scenario="урбекс")
    result = wears.random_look(MARK, TODAY, scenario="урбекс")
    assert result["look"] is None and (result["matching"], result["to_buy"]) == (1, 1)


def test_things_worn_lately_rest_and_the_longest_rested_look_comes_when_all_rest():
    a, b = make(name="Боди А"), make(name="Боди Б")
    first, second = look("Первый", [a]), look("Второй", [b])
    wears.mark_worn(MARK, a["id"], TODAY - timedelta(days=2), TODAY)
    for seed in range(5):
        result = wears.random_look(MARK, TODAY, gap=7, rng=random.Random(seed))
        assert result["look"]["id"] == second["id"] and result["rested"] and result["recent"] == []
    wears.mark_worn(MARK, b["id"], TODAY, TODAY)
    tired = wears.random_look(MARK, TODAY, gap=7)
    assert tired["look"]["id"] == first["id"] and not tired["rested"]
    assert tired["recent"] == [{"item_id": a["id"], "name": "Боди А", "worn_on": "2026-12-17"}]
    assert wears.random_look(MARK, TODAY, gap=1, rng=random.Random(0))["look"]["id"] == first["id"]   # rested a day


@pytest.mark.parametrize("kw", [{"season": "monsoon"}, {"weather": "snowstorm"}, {"gap": -1}, {"gap": 400}])
def test_bad_filters_are_rejected(kw):
    with pytest.raises(ValueError):
        wears.random_look(MARK, TODAY, **kw)


def test_somebody_elses_looks_are_never_offered():
    look("Чужой", [make(user=OTHER)], user=OTHER)
    assert wears.random_look(MARK, TODAY)["look"] is None


@pytest.mark.parametrize("word,stem", [("лесу", "лес"), ("лесная", "лесн"), ("ресторан", "ресторан"),
                                       ("ботинки", "ботинк"), ("Обуви", "обув")])
def test_stem(word, stem):
    assert wears.stem(word) == stem


# ── API ──────────────────────────────────────────────────────────────────────

def test_wear_marks_through_the_api(api):
    item = make(purchase_price=5000)
    url = f"/api/obraz/items/{item['id']}"
    assert api.get(url).json()["wears"]["count"] == 0
    first = api.post(f"{url}/wears").json()
    assert first["worn_on"] == "2026-12-19"
    api.post(f"{url}/wears", json={"worn_on": "2026-12-14"})
    card = api.get(url).json()["wears"]
    assert (card["count"], card["last_worn_on"], card["per_wear"]) == (2, "2026-12-19", 2500)
    assert api.post(f"{url}/wears", json={"worn_on": "2026-12-20"}).status_code == 422
    assert api.post("/api/obraz/items/999999999/wears").status_code == 404
    assert api.delete(f"/api/obraz/wears/{first['id']}").json() == {"ok": True}
    assert api.delete(f"/api/obraz/wears/{first['id']}").status_code == 404


def test_random_look_and_wearing_it_through_the_api(api):
    boots = make(type="shoes", name="Ботинки")
    formula = look("Работа", [boots], scenario="офис, работа")
    result = api.get("/api/obraz/looks/random", params={"scenario": "работа", "gap": 3}).json()
    assert result["look"]["id"] == formula["id"] and result["gap"] == 3
    assert api.get("/api/obraz/looks/random", params={"weather": "snowstorm"}).status_code == 422
    marked = api.post(f"/api/obraz/looks/{formula['id']}/wears").json()
    assert marked["marked"] == [boots["id"]]
    assert api.get(f"/api/obraz/items/{boots['id']}").json()["wears"]["last_worn_on"] == "2026-12-19"
    assert api.post("/api/obraz/looks/999999999/wears").status_code == 404
