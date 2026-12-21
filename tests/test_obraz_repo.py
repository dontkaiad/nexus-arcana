"""tests/test_obraz_repo.py — wardrobe / care storage on a real test database (DATABASE_URL).

All data is invented; rows are tagged with MARK owners.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, inspect

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata

MARK = "test-obraz-repo"
OTHER = "test-obraz-repo-other"


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER])))


def make(user=MARK, **values):
    values.setdefault("type", "clothing")
    values.setdefault("name", "Тестовый свитер")
    return repo.create_item(user, values)


def ids(rows):
    return [r["id"] for r in rows]


def test_tables_in_code_match_the_migration():
    insp = inspect(get_engine())
    for table in metadata.sorted_tables:
        in_db = {c["name"] for c in insp.get_columns(table.name)}
        assert in_db == {c.name for c in table.columns}, table.name
        assert {"user_id", "created_at", "updated_at"} <= in_db, table.name


# ── items ────────────────────────────────────────────────────────────────────

def test_create_item_defaults_and_cleaning():
    item = make(name="  Тестовый   свитер ", brand=" ", cat_risk=["шерсть", "Шерсть", ""], seasons=["winter"],
                notes="строка один\nстрока два")
    assert item["name"] == "Тестовый свитер" and item["brand"] is None
    assert item["state"] == "owned" and item["condition"] == "in_use"
    assert item["cat_risk"] == ["шерсть"] and item["seasons"] == ["winter"]
    assert item["notes"] == "строка один\nстрока два"


def test_wishlist_item_has_no_condition_until_bought():
    item = make(state="wishlist", priority=1)
    assert item["condition"] is None
    assert repo.update_item(MARK, item["id"], {"state": "owned"})["condition"] == "in_use"


@pytest.mark.parametrize("values", [
    {"type": "weapon"}, {"state": "lost"}, {"condition": "burnt"}, {"availability": "maybe"},
    {"seasons": ["monsoon"]}, {"priority": 9}, {"purchase_price": -1}, {"name": "  "},
])
def test_bad_item_values_are_rejected(values):
    with pytest.raises(ValueError):
        make(**values)


def test_update_clears_with_none_and_keeps_the_rest():
    item = make(brand="Бренд-А", color="серый")
    changed = repo.update_item(MARK, item["id"], {"brand": None})
    assert changed["brand"] is None and changed["color"] == "серый"


def test_other_owner_sees_and_changes_nothing():
    item = make()
    assert repo.get_item(OTHER, item["id"]) is None
    assert repo.item_card(OTHER, item["id"]) is None
    assert repo.update_item(OTHER, item["id"], {"color": "красный"}) is None
    assert repo.delete_item(OTHER, item["id"]) is False
    assert repo.list_items(OTHER) == []
    with pytest.raises(repo.NotFound):
        repo.add_link(OTHER, item["id"], {"url": "https://example.invalid/a"})
    with pytest.raises(repo.NotFound):
        repo.add_analog(MARK, item["id"], make(user=OTHER)["id"])
    with pytest.raises(repo.NotFound):
        repo.look_cost(OTHER, [item["id"]])


def test_list_hides_archive_unless_asked():
    owned, archived = make(), make(state="archived")
    assert ids(repo.list_items(MARK)) == [owned["id"]]
    assert ids(repo.list_items(MARK, state="archived")) == [archived["id"]]


def test_card_with_links_and_analogs_and_cascade():
    a, b = make(name="Вещь А"), make(name="Вещь Б")
    link = repo.add_link(MARK, a["id"], {"shop": "Магазин-А", "url": "https://example.invalid/a", "price": 100,
                                         "checked_on": date(2026, 1, 2)})
    repo.add_analog(MARK, a["id"], b["id"])
    repo.add_analog(MARK, a["id"], b["id"])                        # repeat is not an error
    card = repo.item_card(MARK, a["id"])
    assert ids(card["links"]) == [link["id"]] and ids(card["analogs"]) == [b["id"]] and card["analog_of"] == []
    assert ids(repo.item_card(MARK, b["id"])["analog_of"]) == [a["id"]]
    with pytest.raises(ValueError):
        repo.add_analog(MARK, a["id"], a["id"])
    assert repo.delete_item(MARK, a["id"]) is True
    assert repo.item_card(MARK, b["id"])["analog_of"] == []
    assert repo.delete_link(MARK, link["id"]) is False


@pytest.mark.parametrize("url", ["javascript:alert(1)", "example.invalid/a", "https://exa mple.invalid", ""])
def test_link_accepts_only_http_urls(url):
    with pytest.raises(ValueError):
        repo.add_link(MARK, make()["id"], {"url": url})


# ── aggregates and lookup ────────────────────────────────────────────────────

def test_summary_have_and_missing():
    make(type="care", name="Крем А", availability="in_stock")
    low = make(type="care", name="Крем Б", availability="running_low")
    out = make(type="care", name="Крем В", availability="out")
    later = make(type="shoes", name="Ботинки Б", state="wishlist", priority=3)
    first = make(type="shoes", name="Ботинки А", state="wishlist", priority=1)
    undecided = make(type="shoes", name="Ботинки В", state="wishlist")
    make(state="archived")
    result = repo.summary(MARK)
    by_type = {r["type"]: r for r in result["by_type"]}
    assert result["total"] == 6
    assert by_type["care"]["have"] == 2 and by_type["shoes"]["wishlist"] == 3 and by_type["clothing"]["have"] == 0
    assert ids(result["missing"]["running_low"]) == [low["id"]]
    assert ids(result["missing"]["out"]) == [out["id"]]
    assert ids(result["missing"]["wishlist"]) == [first["id"], undecided["id"], later["id"]]   # «low» after «not decided»


def test_summary_leaves_out_what_is_going_and_puts_the_plan_first():
    """#451: a thing on discard or for sale is not the wardrobe; within one priority the plan's waits come first."""
    kept = make(name="Куртка Тучки", purchase_price=1000, cat_risk=["шерсть"])
    make(name="Куртка Пончика", condition="discard", purchase_price=500, cat_risk=["мех"])
    make(name="Парка Рыжика", condition="selling", purchase_price=700)
    make(type="care", name="Старый крем", availability="out", condition="discard")
    result = repo.summary(MARK)
    owned = result["owned"]
    assert (owned["count"], owned["cost"], owned["priced"]) == (1, Decimal("1000.00"), 1)
    assert (owned["discard"], owned["selling"]) == (2, 1)                 # still counted apart, under their condition
    assert {r["type"]: r["have"] for r in result["by_type"]}["clothing"] == 1
    assert [r["tag"] for r in result["cat_risk"]] == ["шерсть"]
    assert result["missing"]["out"] == []
    assert kept["id"]

    newest = make(name="Очки", type="accessory", state="wishlist")
    second = make(name="Ботинки", type="shoes", state="wishlist", purchase_no=12)
    first = make(name="Боди", state="wishlist", purchase_no=1)
    waited = make(name="Сандалии", type="shoes", state="wishlist", purchase_no=9)
    target = repo.create_target(MARK, {"category": "Обувь", "target_qty": 2})
    repo.link_target_item(MARK, target["id"], waited["id"])
    order = ids(repo.summary(MARK)["missing"]["wishlist"])
    assert order == [waited["id"], first["id"], second["id"], newest["id"]]


def test_look_cost_splits_paid_estimated_and_unpriced():
    paid = make(purchase_price=100.5)
    wanted = make(state="wishlist")
    for price in (70, 50):
        repo.add_link(MARK, wanted["id"], {"url": "https://example.invalid/w", "price": price})
    unknown = make()
    cost = repo.look_cost(MARK, [paid["id"], wanted["id"], unknown["id"], paid["id"]])
    assert cost == {"count": 3, "total": Decimal("100.50"), "total_approx": False, "total_other": {},
                    "from_links": Decimal("50.00"), "from_links_approx": False, "from_links_other": {},
                    "unpriced": [unknown["id"]]}
    with pytest.raises(ValueError):
        repo.look_cost(MARK, [])


def test_lookup_by_name_brand_type_and_notes():
    sweater = make(name="Свитер ёлочный", brand="Бренд-А", notes="подарочный набор")
    perfume = make(type="perfume", name="Флакон 1", state="archived")
    assert ids(repo.lookup(MARK, "ЕЛОЧНЫЙ")) == [sweater["id"]]
    assert ids(repo.lookup(MARK, "бренд-а набор")) == [sweater["id"]]
    assert ids(repo.lookup(MARK, "парфюм")) == [perfume["id"]]
    assert repo.lookup(MARK, "бренд-а ботинки") == []
    assert repo.lookup(MARK, "%") == [] and repo.lookup(MARK, "_") == [] and repo.lookup(MARK, "  ") == []
    assert repo.lookup(OTHER, "свитер") == []


# ── routines, profile, measurements ──────────────────────────────────────────

def test_routine_crud_keeps_step_order_and_repeats():
    routine = repo.create_routine(MARK, {"name": "Вечер", "steps": ["умыться", "крем", "умыться", " "],
                                         "periodicity": "ежедневно"})
    assert [(s["order"], s["text"]) for s in routine["steps"]] == [(1, "умыться"), (2, "крем"), (3, "умыться")]
    assert repo.update_routine(MARK, routine["id"], {"notes": "заметка"})["periodicity"] == "ежедневно"
    assert repo.update_routine(OTHER, routine["id"], {"notes": "x"}) is None
    assert repo.delete_routine(MARK, routine["id"]) is True and repo.list_routines(MARK) == []


def test_profile_section_is_replaced_and_ordered():
    repo.put_profile_section(MARK, "palette", entries=["синий", "белый"])
    repo.put_profile_section(MARK, "color_type", content="черновик")
    repo.put_profile_section(MARK, "color_type", content="итог")
    sections = repo.list_profile(MARK)
    assert [s["section"] for s in sections] == ["color_type", "palette"]
    assert sections[0]["content"] == "итог" and sections[1]["entries"] == ["синий", "белый"]
    with pytest.raises(ValueError):
        repo.put_profile_section(MARK, "diet", content="x")
    assert repo.delete_profile_section(MARK, "palette") is True


def kind(name="проверочная", unit="см", user=MARK):
    return repo.add_measure_type(user, name, unit)


def test_common_types_are_seeded_with_one_unit_each_and_no_values():
    common = [t for t in repo.list_measure_types(MARK) if t["common"]]
    assert [(t["name"], t["unit"]) for t in common] == [
        ("рост", "см"), ("обхват груди", "см"), ("под грудью", "см"), ("талия", "см"), ("бёдра", "см"),
        ("ширина плеч", "см"), ("обхват плеча", "см"), ("обхват бедра", "см"),
        ("длина внутренней стороны ноги", "см"), ("длина стопы", "см"), ("размер обуви", "EU"), ("вес", "кг"), ("обхват запястья", "см"), ("длина ладони", "см")]
    assert repo.list_measurements(MARK) == []


def test_own_type_is_private_and_a_name_is_taken_once():
    mine = kind("Проверочная")
    assert mine["common"] is False and repo.list_measure_types(MARK)[-1]["id"] == mine["id"]
    assert mine["id"] not in [t["id"] for t in repo.list_measure_types(OTHER)]
    for name, unit in (("проверочная", "кг"), ("РОСТ", "мм"), ("Бедра", "см"), ("  ", "см"), ("новая", "локоть")):
        with pytest.raises(ValueError):
            repo.add_measure_type(MARK, name, unit)


def test_measurement_history_one_value_per_day_and_type():
    a, b = kind("проба а"), kind("проба б")
    repo.add_measurement(MARK, a["id"], date(2026, 1, 1), 11)
    repo.add_measurement(MARK, a["id"], date(2026, 2, 1), 12)
    repo.add_measurement(MARK, b["id"], date(2026, 2, 1), 99)
    saved = repo.add_measurement(MARK, a["id"], date(2026, 2, 1), 13, note="повтор")
    assert (saved["name"], saved["unit"], saved["note"]) == ("проба а", "см", "повтор")
    history = repo.list_measurements(MARK, a["id"])
    assert [(m["measured_on"], m["value"]) for m in history] == [
        (date(2026, 2, 1), Decimal("13.00")), (date(2026, 1, 1), Decimal("11.00"))]
    assert len(repo.list_measurements(MARK)) == 3 and repo.list_measurements(OTHER) == []
    assert repo.delete_measurement(OTHER, history[0]["id"]) is False
    assert repo.delete_measurement(MARK, history[0]["id"]) is True


@pytest.mark.parametrize("unit,good,bad", [
    ("см", ["0.5", "400"], [0, -1, 401, "1.005", "NaN"]),
    ("кг", ["1", "700"], [0, 701]),
    ("EU", ["1", "37.5", "80"], ["0.5", "37.3", 81]),
])
def test_values_are_checked_against_the_unit_of_the_type(unit, good, bad):
    own = kind(f"проба {unit}", unit)
    for value in good:
        repo.add_measurement(MARK, own["id"], date(2026, 1, 1), value)
    for value in bad:
        with pytest.raises(ValueError):
            repo.add_measurement(MARK, own["id"], date(2026, 1, 2), value)


def test_someone_elses_type_cannot_be_used():
    theirs = kind("чужая", user=OTHER)
    with pytest.raises(repo.NotFound):
        repo.add_measurement(MARK, theirs["id"], date(2026, 1, 1), 5)


def test_summary_says_nothing_about_the_body():
    own = kind("вес для проверки", "кг")
    repo.add_measurement(MARK, own["id"], date(2026, 1, 1), 5)
    assert "вес для проверки" not in str(repo.summary(MARK)) and "measure" not in str(repo.summary(MARK))


def test_list_carries_links_and_price_rule():
    item = make(state="wishlist")
    for price in (70, 50):
        repo.add_link(MARK, item["id"], {"url": "https://example.invalid/w", "price": price})
    bare = make()
    rows = {r["id"]: r for r in repo.list_items(MARK)}
    assert [link["price"] for link in rows[item["id"]]["links"]] == [Decimal("70.00"), Decimal("50.00")]
    assert rows[bare["id"]]["links"] == []
    assert repo.price_of(rows[item["id"]]) == Decimal("50.00") and repo.price_of(rows[bare["id"]]) is None


def test_summary_money_palette_cat_risk_and_analogs():
    make(purchase_price=100, color="Синий", cat_risk=["шерсть"])
    make(purchase_price=50, color="синий", condition="repair", cat_risk=["Шерсть", "когти"])
    make(color="белый")
    make(purchase_price=999, color="красный", state="archived", cat_risk=["когти"])
    out = make(type="care", name="Крем А", availability="out")
    spare = make(type="care", name="Крем Б", state="wishlist", priority=1)
    repo.add_link(MARK, spare["id"], {"url": "https://example.invalid/s", "price": 30})
    make(state="wishlist")
    repo.add_analog(MARK, out["id"], spare["id"])

    result = repo.summary(MARK)
    assert result["archived"] == 1
    assert result["owned"] == {"count": 4, "cost": Decimal("150.00"), "approx": False, "cost_other": {}, "priced": 2,
                               "in_use": 3, "repair": 1, "discard": 0, "keepsake": 0, "selling": 0}
    assert result["wishlist"] == {"count": 2, "cost": Decimal("30.00"), "approx": False, "cost_other": {},
                                  "unpriced": 1, "top_priority": 1}
    assert {r["type"]: r["cost"] for r in result["by_type"]}["clothing"] == Decimal("150.00")
    assert result["palette"] == [{"code": "blue", "label": "синий", "hex": "#2E4468", "count": 2},
                                 {"code": "white", "label": "белый / кость", "hex": "#EDE7DA", "count": 1}]
    assert [(r["tag"].lower(), r["count"]) for r in result["cat_risk"]] == [("шерсть", 2), ("когти", 1)]
    assert result["missing"]["out"][0]["analogs"] == [
        {"id": spare["id"], "name": "Крем Б", "state": "wishlist", "price": Decimal("30.00"), "currency": "RUB",
         "rub": Decimal("30.00")}]


def test_summary_of_nothing():
    result = repo.summary(MARK)
    assert result["total"] == 0 and result["archived"] == 0 and result["owned"]["cost"] == 0
    assert result["palette"] == [] and result["cat_risk"] == []
    assert result["missing"] == {"out": [], "running_low": [], "wishlist": []}
