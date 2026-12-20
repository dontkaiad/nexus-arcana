"""tests/test_obraz_import.py — lossless import on a real test database: loading, idempotency, commit,
priorities and conflicts, coverage. All documents and names are invented."""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import delete

from core.db import get_engine
from core.repos import pg_obraz_import_repo as imports
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import MATERIALS, metadata
from scripts import obraz_import

MARK = "test-obraz-import"
OTHER = "test-obraz-import-other"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id.in_([MARK, OTHER])))


def fragment(target, payload, **extra):
    return {"target_type": target, "payload": payload, "trust": "stated", **extra}


def document(*fragments, priority=1, text="Выдуманный документ.", title="Пример"):
    return {"source": {"origin": "file", "title": title, "priority": priority, "raw_text": text},
            "fragments": list(fragments)}


def load(*fragments, user=MARK, **kwargs):
    return imports.load_document(user, document(*fragments, **kwargs))


def approve_all(user=MARK):
    ids = [r["id"] for r in imports.list_staging(user, status="pending") if r["target_type"] != "unmapped"]
    imports.set_status(user, ids, "approved")
    return imports.commit(user)


def item_named(name, user=MARK):
    return next(i for i in repo.list_items(user) if i["name"] == name)


# ── loading ──────────────────────────────────────────────────────────────────

def test_load_keeps_the_whole_document_and_makes_drafts():
    text = "Раздел 1\n\nАбзац про выдуманный шампунь.\n  отступ сохранён"
    result = load(fragment("item", {"type": "care", "name": "Шампунь «Капля»"}, ref="р.1", confidence=0.4,
                           notes="неразборчиво"), text=text)
    assert result == {"source_id": result["source_id"], "new_source": True, "added": 1, "skipped": 0,
                      "excluded": 0, "priority_changed": False}
    assert imports.get_source(MARK, result["source_id"])["raw_text"] == text
    row, = imports.list_staging(MARK)
    assert (row["status"], row["source_ref"], row["notes"], row["confidence"]) == ("pending", "р.1", "неразборчиво", Decimal("0.400"))
    assert repo.list_items(MARK) == []                     # nothing reaches the working tables by itself


def test_loading_again_adds_nothing_and_new_fragments_only_add_themselves():
    first = fragment("item", {"type": "care", "name": "Шампунь «Капля»"})
    source_id = load(first)["source_id"]
    row, = imports.list_staging(MARK)
    imports.update_fragment(MARK, row["id"], {"payload": {"type": "care", "name": "Поправленное"}})
    again = load(first)
    assert (again["source_id"], again["new_source"], again["added"], again["skipped"]) == (source_id, False, 0, 1)
    assert imports.list_staging(MARK)[0]["payload"]["name"] == "Поправленное"      # edits survive
    more = load(first, fragment("unmapped", {"text": "хвост"}))
    assert (more["added"], more["skipped"], len(imports.list_staging(MARK))) == (1, 1, 2)
    assert len(imports.list_sources(MARK)) == 1
    assert load(first, priority=2)["priority_changed"] and imports.list_sources(MARK)[0]["priority"] == 2


@pytest.mark.parametrize("change, message", [
    (lambda d: d["source"].pop("priority"), "priority"),
    (lambda d: d["source"].update(origin="email"), "origin"),
    (lambda d: d["source"].update(raw_text="  "), "raw_text"),
    (lambda d: d["fragments"][0].update(target_type="outfit"), "target_type"),
    (lambda d: d["fragments"][0].update(trust="sure"), "trust"),
    (lambda d: d["fragments"][0].update(payload="text"), "payload"),
    (lambda d: d["fragments"][0].update(confidence=7), "confidence"),
    (lambda d: d["fragments"][0].update(status="excluded"), "exclude_reason"),
    (lambda d: d["fragments"][0].update(status="approved"), "excluded"),
    (lambda d: d["fragments"][0].update(exclude_reason="без статуса"), "excluded"),
])
def test_a_broken_file_loads_nothing(change, message):
    doc = document(fragment("item", {"name": "Свитер"}), fragment("unmapped", {"text": "x"}))
    change(doc)
    with pytest.raises(ValueError, match=message):
        imports.load_document(MARK, doc)
    assert imports.list_sources(MARK) == [] and imports.list_staging(MARK) == []


def test_script_loads_a_folder_and_is_idempotent(tmp_path, capsys):
    (tmp_path / "one.json").write_text(json.dumps(document(fragment("unmapped", {"text": "x"}))), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert obraz_import.main([str(tmp_path), "--user-id", MARK]) == 1           # one file is broken
    assert obraz_import.main([str(tmp_path), "--user-id", MARK]) == 1
    out = capsys.readouterr().out
    assert "new document, 1 added" in out and "known document, 0 added, 1 already there" in out and "FAIL  bad.json" in out
    assert len(imports.list_sources(MARK)) == 1 and len(imports.list_staging(MARK)) == 1
    (tmp_path / "bad.json").unlink()
    assert obraz_import.main([str(tmp_path), "--check"]) == 0


def test_the_import_folder_is_ignored_by_git_and_docker():
    for name in (".gitignore", ".dockerignore"):
        assert "import_data/" in (ROOT / name).read_text(encoding="utf-8").splitlines(), name


# ── reviewing ────────────────────────────────────────────────────────────────

def test_edit_approve_reject_one_and_many():
    load(fragment("item", {"name": "Свитер"}), fragment("unmapped", {"text": "x"}), fragment("routine", {"name": "Утро"}))
    item, unmapped, routine = imports.list_staging(MARK)
    with pytest.raises(ValueError, match="choose a type"):
        imports.update_fragment(MARK, unmapped["id"], {"status": "approved"})
    assert imports.set_status(MARK, [item["id"], unmapped["id"], routine["id"]], "approved") == {"changed": 2, "skipped": 1}
    assert imports.set_status(MARK, [routine["id"]], "rejected")["changed"] == 1
    edited = imports.update_fragment(MARK, unmapped["id"], {"target_type": "guide", "status": "approved",
                                                            "payload": {"title": "Хвост", "body_md": "x"}})
    assert (edited["target_type"], edited["status"]) == ("guide", "approved")
    assert [r["id"] for r in imports.list_staging(MARK, target_type="item", status="approved")] == [item["id"]]
    assert imports.set_status(OTHER, [item["id"]], "rejected")["changed"] == 0
    assert imports.update_fragment(OTHER, item["id"], {"notes": "чужое"}) is None


# ── commit ───────────────────────────────────────────────────────────────────

def test_commit_writes_provenance_and_keeps_unknown_fields():
    source_id = load(fragment("item", {
        "type": "care", "name": "Шампунь «Капля»", "composition": "вода, выдумка", "volume": 250,
        "opened_on": "2026-01-10", "expires_on": "2027-01-10", "areas": ["волосы"], "usage_frequency": "через день",
        "routine_order": 2, "аромат": "полынь", "attrs": {"оттенок": "нет"},
        "links": [{"url": "https://example.invalid/a", "shop": "А", "price": 10, "price_date": "2026-02-01",
                   "verdict": "fits", "verdict_reason": "подошёл"},
                  {"shop": "лавка без сайта", "price": 7, "verdict": "rejected"}],
    }))["source_id"]
    assert approve_all() == {"committed": 1, "legacy": 0, "failed": []}
    item = item_named("Шампунь «Капля»")
    assert (item["source_id"], item["trust"], item["volume"], item["routine_order"]) == (source_id, "stated", "250", 2)
    assert item["expires_on"] == date(2027, 1, 10) and item["areas"] == ["волосы"]
    assert item["attrs"]["аромат"] == "полынь" and item["attrs"]["оттенок"] == "нет"
    assert item["attrs"]["links_from_import"][0]["shop"] == "лавка без сайта"
    link, = item["links"]
    assert (link["checked_on"], link["verdict"], link["verdict_reason"]) == (date(2026, 2, 1), "fits", "подошёл")
    assert (link["source_id"], link["trust"]) == (source_id, "stated")
    row, = imports.list_staging(MARK)
    assert (row["status"], row["result_id"]) == ("committed", item["id"])
    with pytest.raises(ValueError, match="already committed"):
        imports.update_fragment(MARK, row["id"], {"notes": "поздно"})
    assert imports.commit(MARK) == {"committed": 0, "legacy": 0, "failed": []}     # nothing twice


def test_commit_every_target():
    load(fragment("wishlist", {"type": "clothing", "name": "Ветровка «Сквозняк»", "purchase_no": 3}),
         fragment("routine", {"name": "Утро", "steps": ["умыться", "крем"], "когда": "будни"}),
         fragment("profile", {"section": "wear_rules", "content": "Правило раз.", "entries": ["а"]}),
         fragment("profile", {"section": "wear_rules", "content": "Правило два.", "entries": ["б", "А"]}),
         fragment("guide", {"title": "Как стирать", "body_md": "# Шаги", "tags": ["уход"],
                            "item_name": "ветровка «сквозняк»", "routine_name": "нет такой"}),
         fragment("measure", {"name": "талия", "value": 11, "measured_on": "2026-01-01"}),
         fragment("measure", {"name": "обхват пробы", "unit": "мм", "value": 12, "measured_on": "2026-01-01"}),
         fragment("look", {"title": "Прогулка", "scenario": "парк", "seasons": ["autumn"], "weather": "ветер",
                           "items": [{"purchase_no": 3}, {"purchase_no": 9}, {"free_text": "любые носки"},
                                     {"item_name": "Чего нет"}]}))
    assert approve_all() == {"committed": 8, "legacy": 0, "failed": []}
    jacket = item_named("Ветровка «Сквозняк»")
    assert (jacket["state"], jacket["purchase_no"], jacket["condition"]) == ("wishlist", 3, None)
    routine, = repo.list_routines(MARK)
    assert [x["text"] for x in routine["steps"]] == ["умыться", "крем"] and routine["attrs"] == {"когда": "будни"}
    section, = repo.list_profile(MARK)
    assert section["content"] == "Правило раз.\n\nПравило два." and section["entries"] == ["а", "б"]
    guide, = repo.list_guides(MARK)
    assert guide["item_id"] == jacket["id"] and guide["attrs"] == {"routine_name": "нет такой"}
    assert {(m["name"], m["unit"]) for m in repo.list_measurements(MARK)} == {("талия", "см"), ("обхват пробы", "мм")}
    look, = repo.list_looks(MARK)
    assert [e["item"]["id"] if e["item"] else None for e in look["entries"]] == [jacket["id"], None, None, None]
    assert [e["free_text"] for e in look["entries"]] == [None, None, "любые носки", "Чего нет"]


def test_analogs_of_one_batch_find_each_other_and_missing_ones_are_kept():
    load(fragment("item", {"type": "care", "name": "Крем А", "analogs": [
            {"name": "крем б", "verdict": "backup", "price": 5, "shop": "лавка"}, {"name": "Крем В"}]}),
         fragment("item", {"type": "care", "name": "Крем Б"}))
    assert approve_all()["committed"] == 2
    card = repo.item_card(MARK, item_named("Крем А")["id"])
    analog, = card["analogs"]
    assert analog["name"] == "Крем Б" and analog["pair"]["verdict"] == "backup" and analog["pair"]["price"] == 5
    assert card["attrs"]["analogs_from_import"] == [{"name": "Крем В"}]


def test_a_failed_draft_stays_with_its_reason_and_writes_nothing():
    load(fragment("item", {"name": "Без типа"}), fragment("item", {"type": "care", "name": "Кривая дата",
         "opened_on": "весной"}), fragment("item", {"type": "care", "name": "Длинный", "notes": "а" * 5000}))
    result = approve_all()
    assert result["committed"] == 0 and len(result["failed"]) == 3
    assert repo.list_items(MARK) == []
    rows = imports.list_staging(MARK)
    assert {r["status"] for r in rows} == {"approved"} and all(r["error"] for r in rows)
    assert len(rows[2]["payload"]["notes"]) == 5000        # not truncated
    assert "весной" not in rows[1]["error"]
    fixed = imports.update_fragment(MARK, rows[0]["id"], {"payload": {"type": "care", "name": "Без типа"}})
    assert fixed["error"] is None and imports.commit(MARK, ids=[fixed["id"]])["committed"] == 1


# ── priorities and conflicts ─────────────────────────────────────────────────

def old_and_current(**old_extra):
    current = fragment("item", {"type": "care", "name": "Крем «Лапка»", "volume": "50 мл"})
    old = fragment("item", {"type": "care", "name": "крем «лапка»", "volume": "30 мл", "notes": "из старого", **old_extra})
    return current, old


def test_old_document_never_overwrites_a_current_record():
    current, old = old_and_current()
    load(current)
    approve_all()
    load(old, priority=2, text="старый", title="Старое")
    assert approve_all() == {"committed": 0, "legacy": 1, "failed": []}
    item, = repo.list_items(MARK)
    assert (item["volume"], item["notes"], item["trust"]) == ("50 мл", None, "stated")
    conflict, = imports.conflicts(MARK)
    assert conflict["legacy_of"] == item["id"] and conflict["source_title"] == "Старое" and conflict["source_priority"] == 2
    assert {f["field"]: (f["current"], f["legacy"]) for f in conflict["fields"]} == {
        "volume": ("50 мл", "30 мл"), "notes": (None, "из старого")}
    row = imports.list_staging(MARK, status="legacy")[0]
    assert row["legacy_of"] == item["id"]
    with pytest.raises(ValueError, match="already committed"):
        imports.update_fragment(MARK, row["id"], {"status": "approved"})


def test_the_current_document_wins_even_when_committed_second():
    current, old = old_and_current()
    old_id = load(old, priority=2, text="старый", title="Старое")["source_id"]
    approve_all()
    assert repo.list_items(MARK)[0]["trust"] == "needs_check"      # old and nothing to compare with
    load(current)
    assert approve_all() == {"committed": 1, "legacy": 0, "failed": []}
    item, = repo.list_items(MARK)
    assert (item["volume"], item["notes"], item["trust"]) == ("50 мл", "из старого", "stated")
    assert item["source_id"] != old_id
    conflict, = imports.conflicts(MARK)
    assert conflict["source_title"] == "Старое"
    assert {"field": "volume", "current": "50 мл", "legacy": "30 мл"} in conflict["fields"]
    assert imports.coverage(MARK)["fragments"] == 2          # a kept snapshot is not a fragment of a document


def test_one_batch_commits_current_documents_first():
    current, old = old_and_current()
    load(old, priority=2, text="старый", title="Старое")
    load(current)
    assert approve_all() == {"committed": 1, "legacy": 1, "failed": []}
    assert repo.list_items(MARK)[0]["volume"] == "50 мл"


def test_hand_entered_records_are_never_overwritten():
    mine = repo.create_item(MARK, {"type": "care", "name": "Крем «Лапка»", "volume": "своё"})
    repo.put_profile_section(MARK, "figure", "Написано руками.")
    current, _ = old_and_current()
    load(current, fragment("profile", {"section": "figure", "content": "Из документа."}))
    assert approve_all() == {"committed": 1, "legacy": 1, "failed": []}
    assert repo.get_item(MARK, mine["id"])["volume"] == "своё"
    assert repo.list_profile(MARK)[0]["content"] == "Написано руками.\n\nИз документа."      # a section grows
    load(fragment("profile", {"section": "figure", "content": "Из старого."}), priority=2, text="старый")
    assert approve_all()["legacy"] == 1
    assert "Из старого." not in repo.list_profile(MARK)[0]["content"]


def test_same_name_other_brand_is_another_item_and_a_taken_number_is_a_conflict():
    repo.create_item(MARK, {"type": "care", "name": "Крем", "brand": "Бренд-А"})
    repo.create_item(MARK, {"type": "clothing", "name": "Пальто", "state": "wishlist", "purchase_no": 1})
    load(fragment("item", {"type": "care", "name": "Крем", "brand": "Бренд-Б"}),
         fragment("wishlist", {"type": "clothing", "name": "Другое пальто", "purchase_no": 1}))
    assert approve_all() == {"committed": 1, "legacy": 1, "failed": []}


def test_a_different_measured_value_is_a_conflict_not_an_overwrite():
    kind = next(t for t in repo.list_measure_types(MARK) if t["name"] == "талия")
    repo.add_measurement(MARK, kind["id"], date(2026, 1, 1), 11)
    load(fragment("measure", {"name": "талия", "value": 12, "measured_on": "2026-01-01"}),
         fragment("measure", {"name": "талия", "value": 11, "measured_on": "2026-01-01"}, ref="повтор"))
    assert approve_all() == {"committed": 1, "legacy": 1, "failed": []}
    assert [m["value"] for m in repo.list_measurements(MARK)] == [11]


def test_looks_and_guides_follow_the_same_priority_rule():
    old = (fragment("look", {"title": "Прогулка", "notes": "старые", "items": [{"free_text": "старый шарф"}]}),
           fragment("guide", {"title": "Как стирать", "body_md": "старый способ"}))
    load(*old, priority=2, text="старый", title="Старое")
    approve_all()
    load(fragment("look", {"title": "прогулка", "items": [{"free_text": "новый шарф"}]}),
         fragment("guide", {"title": "Как стирать", "body_md": "новый способ"}))
    assert approve_all() == {"committed": 2, "legacy": 0, "failed": []}
    look, = repo.list_looks(MARK)
    assert [e["free_text"] for e in look["entries"]] == ["новый шарф"] and look["notes"] == "старые"
    assert repo.list_guides(MARK)[0]["body_md"] == "новый способ"
    kept = {c["target_type"]: {f["field"] for f in c["fields"]} for c in imports.conflicts(MARK)}
    assert "items" in kept["look"] and "body_md" in kept["guide"]


def test_replacing_a_record_loses_nothing_of_the_old_one():
    url = "https://example.invalid/a"
    load(fragment("item", {"type": "care", "name": "Маска", "запах": "мята",
                           "links": [{"url": url, "price": 5}]}),
         fragment("profile", {"section": "figure", "content": "Старое мнение."}), priority=2, text="старый",
         title="Старое")
    approve_all()
    load(fragment("item", {"type": "care", "name": "Маска", "запах": "роза",
                           "links": [{"url": url, "price": 8}, {"shop": "без сайта"}]}),
         fragment("profile", {"section": "figure", "content": "Новое мнение."}))
    assert approve_all() == {"committed": 2, "legacy": 0, "failed": []}
    item = repo.item_card(MARK, item_named("Маска")["id"])
    assert item["attrs"]["запах"] == "роза" and item["attrs"]["links_from_import"] == [{"shop": "без сайта"}]
    assert [link["price"] for link in item["links"]] == [8]
    section, = repo.list_profile(MARK)
    assert section["content"] == "Новое мнение." and section["trust"] == "stated"
    kept = {c["target_type"]: {f["field"]: f["legacy"] for f in c["fields"]} for c in imports.conflicts(MARK)}
    assert kept["item"]["attrs"] == {"запах": "мята"} and kept["item"]["links"] == [{"url": url, "price": 5.0}]
    assert kept["profile"]["content"] == "Старое мнение."


def test_a_bad_verdict_fails_its_own_draft_only():
    load(fragment("item", {"type": "care", "name": "А", "analogs": [{"name": "Б", "verdict": "maybe"}]}),
         fragment("item", {"type": "care", "name": "Б"}),
         fragment("item", {"type": "care", "name": "В", "analogs": [{"name": "Б", "price": -1}]}))
    result = approve_all()
    assert result["committed"] == 2 and len(result["failed"]) == 1
    assert repo.item_card(MARK, item_named("В")["id"])["attrs"]["analogs_from_import"] == [{"name": "Б", "price": -1}]


# ── coverage ─────────────────────────────────────────────────────────────────

def test_coverage_counts_fragments_by_type_and_unmapped():
    load(fragment("item", {"name": "Свитер"}), fragment("unmapped", {"text": "раз"}),
         fragment("unmapped", {"text": "два"}), title="Полный")
    load(fragment("guide", {"title": "Т", "body_md": "т"}), text="другой", title="Чистый", priority=2)
    report = imports.coverage(MARK)
    assert (report["fragments"], report["unmapped"]) == (4, 2)
    full, clean = report["sources"]
    assert full["by_target"] == {"item": 1, "unmapped": 2} and full["unmapped"] == 2
    assert full["by_status"] == {"pending": 3} and "raw_text" not in full
    assert (clean["priority"], clean["unmapped"], clean["fragments"]) == (2, 0, 1)
    imports.set_status(MARK, [r["id"] for r in imports.list_staging(MARK, target_type="unmapped")][:1], "rejected")
    assert imports.coverage(MARK)["unmapped"] == 1
    assert imports.coverage(OTHER) == {"sources": [], "fragments": 0, "unmapped": 0}


# ── the new item fields, verdicts and formulas outside the import ────────────

def test_purchase_number_is_for_the_wishlist_unique_and_survives_the_purchase():
    coat = repo.create_item(MARK, {"type": "clothing", "name": "Пальто", "state": "wishlist", "purchase_no": 5})
    with pytest.raises(ValueError, match="taken"):
        repo.create_item(MARK, {"type": "clothing", "name": "Второе", "state": "wishlist", "purchase_no": 5})
    with pytest.raises(ValueError, match="wishlist"):
        repo.create_item(MARK, {"type": "clothing", "name": "Своё", "purchase_no": 6})
    assert repo.create_item(OTHER, {"type": "clothing", "name": "Чужое", "state": "wishlist", "purchase_no": 5})
    bought = repo.update_item(MARK, coat["id"], {"state": "owned"})
    assert bought["purchase_no"] == 5
    assert repo.update_item(MARK, coat["id"], {"purchase_no": 5, "name": "Пальто зимнее"})["purchase_no"] == 5


def test_rejected_variant_sets_no_price_and_is_not_offered():
    wanted = repo.create_item(MARK, {"type": "care", "name": "Маска", "availability": "out"})
    other = repo.create_item(MARK, {"type": "care", "name": "Замена", "state": "wishlist"})
    repo.add_link(MARK, other["id"], {"url": "https://example.invalid/cheap", "price": 1, "verdict": "rejected"})
    repo.add_link(MARK, other["id"], {"url": "https://example.invalid/ok", "price": 9})
    repo.add_analog(MARK, wanted["id"], other["id"])
    assert repo.summary(MARK)["missing"]["out"][0]["analogs"][0]["price"] == 9
    assert repo.look_cost(MARK, [other["id"]])["from_links"] == 9
    repo.add_analog(MARK, wanted["id"], other["id"], {"verdict": "rejected", "verdict_reason": "сушит"})
    assert repo.summary(MARK)["missing"]["out"][0]["analogs"] == []
    pair = repo.item_card(MARK, wanted["id"])["analogs"][0]["pair"]
    assert (pair["verdict"], pair["verdict_reason"]) == ("rejected", "сушит")


def test_deleting_an_item_leaves_its_name_in_the_formulas():
    coat = repo.create_item(MARK, {"type": "clothing", "name": "Пальто", "state": "wishlist", "purchase_no": 2})
    hat = repo.create_item(MARK, {"type": "accessory", "name": "Шляпа"})
    repo.create_look(MARK, {"title": "Выход"}, [{"purchase_no": 2}, {"item_id": hat["id"]}])
    repo.delete_item(MARK, coat["id"])
    repo.delete_item(MARK, hat["id"])
    entries = repo.list_looks(MARK)[0]["entries"]
    assert [(e["item"], e["free_text"]) for e in entries] == [(None, "Пальто"), (None, "Шляпа")]
    with pytest.raises(ValueError, match="empty entry"):
        repo.create_look(MARK, {"title": "Пусто"}, [{}])
    with pytest.raises(repo.NotFound):
        repo.create_look(MARK, {"title": "Чужая вещь"}, [
            {"item_id": repo.create_item(OTHER, {"type": "care", "name": "x"})["id"]}])


def test_profile_put_keeps_attrs_it_was_not_given():
    repo.put_profile_section(MARK, "figure", "а", attrs={"k": 1}, trust="needs_check")
    section = repo.put_profile_section(MARK, "figure", "б")
    assert section["content"] == "б" and section["attrs"] == {"k": 1} and section["trust"] == "needs_check"


# ── excluded fragments ───────────────────────────────────────────────────────

def test_excluded_counts_as_dealt_with_and_is_not_listed():
    keep = fragment("unmapped", {"text": "оглавление"})
    load(keep, fragment("item", {"type": "care", "name": "Крем"}),
         fragment("unmapped", {"text": "черновик"}, status="excluded", exclude_reason="повтор"))
    assert {r["target_type"] for r in imports.list_staging(MARK)} == {"unmapped", "item"}
    hidden, = imports.list_staging(MARK, status="excluded")
    assert hidden["exclude_reason"] == "повтор"
    report, = imports.coverage(MARK)["sources"]
    assert (report["fragments"], report["excluded"], report["unmapped"]) == (3, 1, 1)
    assert report["by_target"] == {"item": 1, "unmapped": 1} and "excluded" not in report["by_status"]
    # a later run may exclude a draft nobody touched
    again = load({**keep, "status": "excluded", "exclude_reason": "служебное"},
                 fragment("item", {"type": "care", "name": "Крем"}))
    assert (again["added"], again["excluded"]) == (0, 1) and imports.coverage(MARK)["unmapped"] == 0
    assert approve_all()["committed"] == 1


def test_excluding_one_draft_needs_a_reason_and_can_be_undone():
    load(fragment("unmapped", {"text": "хвост"}))
    row, = imports.list_staging(MARK)
    with pytest.raises(ValueError, match="why"):
        imports.update_fragment(MARK, row["id"], {"status": "excluded"})
    imports.update_fragment(MARK, row["id"], {"status": "excluded", "exclude_reason": "лишнее"})
    assert imports.set_status(MARK, [row["id"]], "rejected") == {"changed": 0, "skipped": 1}
    back = imports.update_fragment(MARK, row["id"], {"status": "pending"})
    assert (back["status"], back["exclude_reason"]) == ("pending", None)


# ── items: size, role, rejected candidates, promotions, sums ─────────────────

def test_item_extras_rejected_candidates_and_no_stored_sums():
    load(fragment("wishlist", {"type": "shoes", "name": "Кеды «Блин»", "state": "rejected", "role": "avoid",
                               "size": "00", "material": "картон", "replace_when": "никогда", "total": 999,
                               "Итого": "999 ₽",
                               "links": [{"url": "https://example.invalid/k", "price": 5, "promo_until": "2026-03-01"}]}))
    assert approve_all()["committed"] == 1
    assert repo.list_items(MARK) == []                        # a rejected candidate is not part of the wardrobe
    shoes, = repo.list_items(MARK, state="rejected")
    assert (shoes["role"], shoes["size"], shoes["material"], shoes["replace_when"]) == ("avoid", "00", "картон", "никогда")
    assert shoes["attrs"] == {} and shoes["links"][0]["promo_until"] == date(2026, 3, 1)
    totals = repo.summary(MARK)
    assert (totals["total"], totals["wishlist"]["count"], totals["wishlist"]["cost"]) == (0, 0, 0)


# ── wardrobe targets ─────────────────────────────────────────────────────────

def own(name, user=MARK, **extra):
    return repo.create_item(user, {"type": "clothing", "name": name, **extra})


def wish(name, user=MARK, **extra):
    return own(name, user, state="wishlist", **extra)


def target(category, qty, **extra):
    return repo.create_target(MARK, {"category": category, "target_qty": qty, **extra})


def targets():
    return {t["category"]: t for t in repo.summary(MARK)["targets"]}


def entry(*items, buy=(), **extra):
    return {"items": [{"name": n, "qty": q} for n, q in items], "buy": list(buy), **extra}


def test_a_target_counts_only_the_things_it_names_and_only_those_at_hand():
    own("Носки в полоску")
    own("Носки дырявые", condition="discard")
    own("Носки колючие", role="avoid")
    own("Носки кончились", availability="out")
    own("Носки в архиве", state="archived")
    own("Носки, которых нет в списке")
    wish("Носки мечты", purchase_no=7)
    target("Носки", 10)
    target("Шарфы", 1)                                     # nothing named: nothing there, whatever the words say
    own("Шарфы тёплые")
    imports.load_target_links(MARK, {"носки": entry(
        ("Носки в полоску", 4), ("носки  дырявые", 1), ("Носки колючие", 1), ("Носки кончились", 1),
        ("Носки в архиве", 1), buy=[7])})
    found = targets()
    assert (found["Носки"]["have"], [i["name"] for i in found["Носки"]["counted"]]) == (4, ["Носки в полоску"])
    assert [(i["name"], i["purchase_no"]) for i in found["Носки"]["buy"]] == [("Носки мечты", 7)]
    assert (found["Шарфы"]["have"], found["Шарфы"]["counted"], found["Шарфы"]["buy"]) == (0, [], [])


def test_a_purchase_counts_once_it_is_marked_as_owned():
    pack = wish("Платки простые, набор 4 шт")
    bundle = wish("Платки в клетку", purchase_no=2, attrs={"qty": 3})
    single = wish("Платок шёлковый", purchase_no=3, attrs={"qty": "пара-тройка"})
    target("Платки", 8)
    imports.load_target_links(MARK, {"Платки": entry(buy=[2, 3], buy_names=["Платки простые, набор 4 шт"])})
    assert (targets()["Платки"]["have"], len(targets()["Платки"]["buy"])) == (0, 3)
    for number, item in enumerate((pack, bundle, single), start=1):
        repo.update_item(MARK, item["id"], {"state": "owned"})
        assert len(targets()["Платки"]["buy"]) == 3 - number
    assert [(i["name"], i["qty"]) for i in targets()["Платки"]["counted"]] == [
        ("Платки в клетку", 3), ("Платок шёлковый", 1), ("Платки простые, набор 4 шт", 4)]
    repo.delete_item(MARK, pack["id"])                     # a removed thing leaves the count by itself
    assert targets()["Платки"]["have"] == 4


def test_loading_links_again_replaces_them_and_keeps_the_note_of_the_target():
    own("Берет")
    own("Панама")
    target("Шляпы", 2, note="из документа")
    imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1), note="только береты")})
    assert (targets()["Шляпы"]["have"], targets()["Шляпы"]["attrs"]) == (1, {"links_note": "только береты"})
    assert imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1), ("Панама", 1))}) == {"targets": 1, "links": 2}
    found = targets()["Шляпы"]
    assert (found["have"], found["note"], found["attrs"]) == (2, "из документа", {})


def test_links_are_all_or_nothing_and_never_reach_another_owner():
    own("Берет")
    own("Чужая панама", user=OTHER)
    own("Двойник")
    own("Двойник")
    target("Шляпы", 2)
    target("Кепки", 1)
    imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1))})
    with pytest.raises(ValueError) as error:
        imports.load_target_links(MARK, {"Шляпы": entry(("Чужая панама", 1), ("Двойник", 1), buy=[99]),
                                         "Кепки": entry(("Берет", 1)), "Зонты": entry()})
    for part in ("«Чужая панама»: not found", "«Двойник»: 2 matches", "purchase № 99: not found", "«Зонты»: not found"):
        assert part in str(error.value)
    assert (targets()["Шляпы"]["have"], targets()["Кепки"]["have"]) == (1, 0)   # as before the failed load


@pytest.mark.parametrize("doc", [
    {}, {"Шляпы": {"buy": []}}, {"Шляпы": {"items": [{"name": ""}]}}, {"Шляпы": {"items": [{"name": "Берет", "qty": 0}]}},
    {"Шляпы": {"items": [], "buy": ["7"]}}, {"Шляпы": {"items": [], "buyy": [7]}},
])
def test_a_wrong_links_file_is_refused(doc):
    with pytest.raises(ValueError):
        imports.check_target_links(doc)


def test_the_owner_counts_a_thing_by_hand_and_takes_it_out():
    knit = own("Водолазка чёрная")
    pack = wish("Водолазки, набор 2 шт")
    target("Водолазки", 3)
    repo.link_target_item(MARK, targets()["Водолазки"]["id"], knit["id"])
    repo.link_target_item(MARK, targets()["Водолазки"]["id"], pack["id"])       # the pack size is the default
    found = targets()["Водолазки"]
    assert (found["have"], found["counted"]) == (1, [{"id": knit["id"], "name": "Водолазка чёрная", "qty": 1,
                                                      "manual": True}])
    assert [(i["name"], i["qty"]) for i in found["buy"]] == [("Водолазки, набор 2 шт", 2)]
    repo.link_target_item(MARK, found["id"], knit["id"], qty=2)                 # again: only the quantity changes
    assert targets()["Водолазки"]["have"] == 2
    assert repo.unlink_target_item(MARK, found["id"], knit["id"]) is True
    assert (targets()["Водолазки"]["have"], targets()["Водолазки"]["counted"]) == (0, [])
    assert repo.unlink_target_item(MARK, found["id"], knit["id"]) is False      # already out
    repo.link_target_item(MARK, found["id"], knit["id"])                        # back in, with the quantity it had
    assert targets()["Водолазки"]["have"] == 2


def test_a_hand_link_never_reaches_another_owner_or_takes_a_bad_quantity():
    mine = own("Берет")
    theirs = own("Чужая панама", user=OTHER)
    target("Шляпы", 2)
    hats = targets()["Шляпы"]["id"]
    alien = repo.create_target(OTHER, {"category": "Шляпы", "target_qty": 1})
    with pytest.raises(repo.NotFound):
        repo.link_target_item(MARK, hats, theirs["id"])
    with pytest.raises(repo.NotFound):
        repo.link_target_item(MARK, alien["id"], mine["id"])
    with pytest.raises(ValueError):
        repo.link_target_item(MARK, hats, mine["id"], qty=0)
    assert repo.unlink_target_item(OTHER, hats, mine["id"]) is False
    assert targets()["Шляпы"]["counted"] == []


def test_reloading_the_links_file_keeps_what_the_owner_set_by_hand():
    beret, panama, cap = own("Берет"), own("Панама"), own("Кепка")
    target("Шляпы", 3)
    imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1), ("Панама", 1))})
    hats = targets()["Шляпы"]["id"]
    repo.link_target_item(MARK, hats, cap["id"])                                # added by hand
    repo.unlink_target_item(MARK, hats, panama["id"])                           # taken out by hand
    repo.link_target_item(MARK, hats, beret["id"], qty=2)                       # a file link changed by hand
    assert imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1), ("Панама", 1))}) == {"targets": 1, "links": 2}
    found = targets()["Шляпы"]
    assert [(i["name"], i["qty"], i["manual"]) for i in found["counted"]] == [("Берет", 2, True), ("Кепка", 1, True)]
    imports.load_target_links(MARK, {"Шляпы": entry()})                         # the file names nothing now
    assert [i["name"] for i in targets()["Шляпы"]["counted"]] == ["Берет", "Кепка"]


def test_the_script_loads_links_and_the_folder_run_leaves_them_alone(tmp_path, capsys):
    own("Берет")
    target("Шляпы", 2)
    path = tmp_path / "links.json"
    path.write_text(json.dumps({"Шляпы": entry(("Берет", 1))}, ensure_ascii=False), encoding="utf-8")
    assert obraz_import.run(tmp_path, MARK) == 0
    assert "skip  links.json" in capsys.readouterr().out
    assert obraz_import.main(["--target-links", str(path), "--check"]) == 0
    assert obraz_import.main(["--target-links", str(path), "--user-id", MARK]) == 0
    out = capsys.readouterr().out
    assert "Шляпы | 2 | 1" in out and "итого: засчитано 1 из 2, норм с нулём: 0" in out
    assert obraz_import.main(["--target-links", str(tmp_path / "нет.json"), "--user-id", MARK]) == 1


def test_the_owner_keeps_the_plan_by_hand():
    earrings = target("Серьги", 2, spec="маленькие", type="jewelry")
    assert (earrings["type"], earrings["source_id"], earrings["import_key"]) == ("jewelry", None, None)
    with pytest.raises(ValueError, match="target exists"):
        target("  серьги ", 5, spec="Маленькие")                                # case, ё and spacing are ignored
    changed = repo.update_target(MARK, earrings["id"], {"category": "Кольца", "target_qty": 3, "note": "из серебра",
                                                        "type": "jewelry", "spec": None})
    assert (changed["category"], changed["spec"], changed["target_qty"], changed["note"]) == ("Кольца", None, 3, "из серебра")
    assert repo.update_target(MARK, earrings["id"], {"note": None})["note"] is None
    for bad in ({"category": " "}, {"target_qty": 0}, {"target_qty": None}, {"type": "food"}, {}):
        with pytest.raises(ValueError):
            repo.update_target(MARK, earrings["id"], bad)
    target("Шампуни", 1, type="care")
    with pytest.raises(ValueError, match="target exists"):
        repo.update_target(MARK, earrings["id"], {"category": "шампуни"})
    assert repo.update_target(OTHER, earrings["id"], {"note": "чужое"}) is None
    assert repo.remove_target(OTHER, earrings["id"]) is False
    assert {t["category"]: t["type"] for t in repo.list_targets(MARK)} == {"Кольца": "jewelry", "Шампуни": "care"}


def test_removing_a_target_keeps_its_things_and_takes_the_counting_away():
    beret, cap = own("Берет"), wish("Кепка", purchase_no=4)
    hats = target("Шляпы", 2)
    repo.link_target_item(MARK, hats["id"], beret["id"])
    repo.link_target_item(MARK, hats["id"], cap["id"])
    assert repo.remove_target(MARK, hats["id"]) is True
    assert "Шляпы" not in targets()
    assert repo.get_item(MARK, beret["id"]) and repo.get_item(MARK, cap["id"])     # the things stay
    assert repo.remove_target(MARK, hats["id"]) is False                       # already removed
    assert repo.update_target(MARK, hats["id"], {"note": "поздно"}) is None
    with pytest.raises(repo.NotFound):
        repo.link_target_item(MARK, hats["id"], beret["id"])
    assert target("Шляпы", 1)["id"] != hats["id"]                              # the name is free again
    # the links file still names the old target: it is passed over, the new one of the same name gets the links
    assert imports.load_target_links(MARK, {"Шляпы": entry(("Берет", 1))}) == {"targets": 1, "links": 1}
    assert targets()["Шляпы"]["have"] == 1


def test_the_import_again_keeps_what_the_owner_changed_or_removed():
    plan = (fragment("target", {"category": "Носки", "target_qty": 7}),
            fragment("target", {"category": "Шарфы", "spec": "шерсть", "target_qty": 2}),
            fragment("target", {"category": "Перчатки", "target_qty": 2}),
            fragment("target", {"category": "Помады", "target_qty": 3, "type": "care"}))
    load(*plan, priority=2, text="план старый")
    assert approve_all()["committed"] == 4
    found = targets()
    assert found["Помады"]["type"] == "care" and found["Носки"]["import_key"] == "носки\n"
    repo.update_target(MARK, found["Носки"]["id"], {"category": "Носки чёрные", "target_qty": 10})
    repo.update_target(MARK, found["Шарфы"]["id"], {"target_qty": 4})
    repo.remove_target(MARK, found["Перчатки"]["id"])
    imports.load_target_links(MARK, {"Перчатки": entry()})                     # a removed target is passed over
    # the same plan again, now as a current document that would outrank an untouched import
    load(fragment("target", {"category": "носки", "target_qty": 5}),
         fragment("target", {"category": "Шарфы", "spec": "Шерсть", "target_qty": 1}),
         fragment("target", {"category": "Перчатки", "target_qty": 1}),
         fragment("target", {"category": "Помады", "target_qty": 6, "type": "care"}), text="план новый")
    assert approve_all() == {"committed": 1, "legacy": 3, "failed": []}
    found = targets()
    assert {k: v["target_qty"] for k, v in found.items()} == {"Носки чёрные": 10, "Помады": 6, "Шарфы": 4}
    assert all(c["exists"] is False for c in imports.conflicts(MARK) if c["title"] == "Перчатки")


def test_a_newer_document_changes_a_target_and_keeps_the_old_number():
    load(fragment("target", {"category": "носки", "target_qty": 5}), priority=2, text="старый")
    approve_all()
    load(fragment("target", {"category": "Носки", "target_qty": 8, "note": "на неделю"}), text="новый")
    assert approve_all()["committed"] == 1
    target, = repo.list_targets(MARK)
    assert (target["target_qty"], target["note"], target["trust"]) == (8, "на неделю", "stated")
    conflict, = imports.conflicts(MARK)
    assert {"field": "target_qty", "current": 8, "legacy": 5} in conflict["fields"]


# ── services ─────────────────────────────────────────────────────────────────

def test_services_are_imported_and_a_bad_address_of_a_page_is_kept():
    load(fragment("service", {"kind": "atelier", "name": "Ателье «Игла»", "url": "спросить", "address": "улица Пробная",
                              "price_note": "по договорённости", "valid_until": "2026-12-31", "пометка": "с 10"}),
         fragment("service", {"kind": "зоопарк", "name": "Не сервис"}))
    result = approve_all()
    assert (result["committed"], len(result["failed"])) == (1, 1)
    service, = repo.list_services(MARK)
    assert (service["status"], service["url"], service["valid_until"]) == ("found", None, date(2026, 12, 31))
    assert service["attrs"] == {"пометка": "с 10", "url_from_import": "спросить"}
    load(fragment("service", {"kind": "atelier", "name": "ателье «игла»", "status": "used"}), priority=2, text="старый")
    assert approve_all()["legacy"] == 1 and repo.list_services(MARK)[0]["status"] == "found"


# ── routine schedules and steps ──────────────────────────────────────────────

def test_routine_schedule_and_steps_find_their_items():
    load(fragment("item", {"type": "care", "name": "Крем «Туча»"}),
         fragment("routine", {"name": "Маска", "schedule_kind": "every_n_days", "every_n_days": 3,
                              "condition": "если сухо", "steps": [
                                  {"order": 2, "text": "нанести", "item_name": "крем «туча»"},
                                  {"order": 1, "text": "умыться"},
                                  {"order": 3, "item_name": "Чего нет"},
                                  {"order": 4, "text": "смыть", "item_name": "Тоже нет", "минут": 10}]}))
    assert approve_all()["committed"] == 2
    cream = item_named("Крем «Туча»")
    routine, = repo.list_routines(MARK)
    assert (routine["schedule_kind"], routine["every_n_days"], routine["condition"]) == ("every_n_days", 3, "если сухо")
    assert routine["steps"] == [{"order": 1, "text": "умыться"}, {"order": 2, "text": "нанести", "item_id": cream["id"]},
                                {"order": 3, "text": "Чего нет"}, {"order": 4, "text": "смыть"}]
    assert routine["items"] == [{"id": cream["id"], "name": cream["name"]}]
    assert routine["attrs"]["steps_from_import"] == [{"order": 4, "text": "смыть", "item_name": "Тоже нет", "минут": 10}]
    with get_engine().connect() as conn:      # the previous code version still reads the texts
        assert conn.exec_driver_sql("SELECT steps FROM obraz_routines WHERE id = %s", (routine["id"],)).scalar() == [
            "умыться", "нанести", "Чего нет", "смыть"]


def test_a_step_cannot_use_a_foreign_item():
    foreign = repo.create_item(OTHER, {"type": "care", "name": "Чужой крем"})
    with pytest.raises(repo.NotFound):
        repo.create_routine(MARK, {"name": "Утро", "steps": [{"text": "нанести", "item_id": foreign["id"]}]})
    assert repo.list_routines(MARK) == []


# ── date precision ───────────────────────────────────────────────────────────

def test_an_approximate_date_stays_approximate():
    load(fragment("measure", {"name": "обхват запястья", "value": 11, "measured_on": "2020-01-01",
                              "date_precision": "approx"}),
         fragment("measure", {"name": "длина ладони", "value": 12, "measured_on": "2020-01-01"}))
    assert approve_all()["committed"] == 2
    assert {m["name"]: m["date_precision"] for m in repo.list_measurements(MARK)} == {
        "обхват запястья": "approx", "длина ладони": "exact"}


# ── materials ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("note, material, composition", [
    ("серебро", "серебро", None), ("Лен", "лён", None), ("рипстоп", "нейлон/рипстоп", None),
    ("бархат", "бархат", None), ("натуральная замша", "натуральная замша", None),
    ("хлопок 95%, эластан 5%", "хлопок", "хлопок 95%, эластан 5%"),
    ("95% хлопок, 5% эластан", "хлопок", "95% хлопок, 5% эластан"),
    ("натуральная кожа, матовая", "натуральная кожа", "натуральная кожа, матовая"),
    ("хлопок с эластаном, интерлок от 180 г/м²", "хлопок", "хлопок с эластаном, интерлок от 180 г/м²"),
    ("лён с хлопком или рипстоп", None, "лён с хлопком или рипстоп"),
    ("футер от 300 г/м²", None, "футер от 300 г/м²"),
    ("  ", None, None), (None, None, None),
])
def test_a_material_note_is_split_without_losing_anything(note, material, composition):
    assert imports.split_material(note) == (material, composition)


def test_committing_an_item_splits_the_material_and_keeps_the_composition():
    load(fragment("item", {"type": "clothing", "name": "Майка", "material": "модал 80%, эластан 20%"}),
         fragment("wishlist", {"type": "clothing", "name": "Юбка", "material": "лён или хлопок", "composition": "без подкладки"}),
         fragment("item", {"type": "clothing", "name": "Берет", "material": "бархат"}))
    assert approve_all()["committed"] == 3
    shirt, skirt, hat = item_named("Майка"), item_named("Юбка"), item_named("Берет")
    assert (shirt["material"], shirt["composition"]) == ("модал", "модал 80%, эластан 20%")
    assert (skirt["material"], skirt["composition"]) == (None, "без подкладки\nлён или хлопок")
    assert (hat["material"], hat["composition"]) == ("бархат", None)


def test_the_page_offers_the_same_materials_as_the_server():
    source = (ROOT / "miniapp/frontend/src/atelier/logic.js").read_text(encoding="utf-8")
    block = source.split("export const MATERIALS = [", 1)[1].split("]", 1)[0]
    assert tuple(re.findall(r'"([^"]+)"', block)) == MATERIALS


def test_a_draft_of_a_thing_names_similar_things_already_there():
    repo.create_item(MARK, {"type": "clothing", "name": "Кожаная куртка оверсайз"})
    repo.create_item(MARK, {"type": "clothing", "name": "Боди чёрное"})
    load(fragment("item", {"type": "clothing", "name": "Кожаную куртку"}),
         fragment("item", {"type": "clothing", "name": "Боди чёрное"}),
         fragment("profile", {"section": "figure", "content": "песочные часы"}))
    rows = {r["payload"].get("name") or r["target_type"]: r for r in imports.list_staging(MARK)}
    assert [i["name"] for i in rows["Кожаную куртку"]["similar"]] == ["Кожаная куртка оверсайз"]
    assert rows["Боди чёрное"]["similar"] == []           # the same name is updated by the commit, not copied
    assert "similar" not in rows["profile"]
