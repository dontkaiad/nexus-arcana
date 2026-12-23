"""The final consolidation of accepted facts (#424): one private plan, one transaction, one undo. Names and facts are fictional."""
import json
import os
from datetime import date

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_memory_final_repo as final
from core.repos import pg_memory_placement_repo as placement
from scripts import memory_final as script
from tests._people_helpers import insert_person

USER = "u-final"


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.all() if result.returns_rows else None


def clean():
    run_sql("DELETE FROM memory_placement_batches WHERE user_id = :u")
    for table in ("memories", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")


@pytest.fixture(autouse=True)
def env():
    clean()
    yield
    clean()


@pytest.fixture
def cards():
    return {"owner": insert_person(USER, "Хозяйка", status="confirmed", is_self=True),
            "tuchka": insert_person(USER, "Тучка", status="confirmed"),
            "ponchik": insert_person(USER, "Пончик", status="confirmed")}


def section(code: str) -> int:
    return run_sql("SELECT s.id FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
                   "WHERE t.code = :t AND s.code = :c LIMIT 1", t=code.split(".")[0], c=code.split(".")[1])[0].id


def add(person, fact, day=None, source="auto", current=True, sec=None, rel=None):
    return run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, source_message_date, "
                   "source, is_current, section_id, related_person_id) VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :d, :s, "
                   ":cur, :sec, :rel) RETURNING id", t=fact, p=person, d=day, s=source, cur=current, sec=sec, rel=rel)[0].id


def snapshot():
    """Every column of every fact of the owner, as it is stored."""
    return [dict(r._mapping) for r in run_sql("SELECT * FROM memories WHERE user_id = :u ORDER BY id")]


def expect(fact_id):
    row = run_sql("SELECT * FROM memories WHERE id = :i", i=fact_id)[0]
    return {k: final._plain(getattr(row, k)) for k in final.EXPECT}


def item(text_, person, sec, **extra):
    return {"text": text_, "person_id": person, "section_id": sec, **extra}


def make_plan(groups):
    ids = [i for g in groups for i in g["was"]]
    return {"version": 1, "sources": {str(i): expect(i) for i in ids}, "groups": groups}


@pytest.fixture
def world(cards):
    health, likes = section("health.conditions"), section("person.likes")
    a = add(cards["tuchka"], "любит груши", date(2026, 3, 1))
    b = add(cards["tuchka"], "обожает груши", date(2026, 4, 1))
    old = add(cards["tuchka"], "живёт в Казани", date(2025, 1, 5))
    wrong = add(cards["tuchka"], "дубль без смысла")
    stay = add(cards["tuchka"], "любит сливы", sec=likes)
    other = add(cards["owner"], "Пончик ей дорог", date(2026, 5, 5))
    return dict(cards, a=a, b=b, old=old, wrong=wrong, stay=stay, other=other, health=health, likes=likes)


def full_plan(w):
    return make_plan([
        {"was": [w["a"], w["b"]], "new": [item("Тучка любит груши", w["tuchka"], w["likes"])]},                  # N → 1
        {"was": [w["old"]], "new": [item("Тучка жила в Казани", w["tuchka"], w["likes"], history=True, valid_from="2025-01-05"),
                                    item("Тучка живёт в Пскове", w["tuchka"], w["likes"], chain=True)]},       # history + chain
        {"was": [w["wrong"]], "new": []},                                                                       # dropped
        {"was": [w["stay"]], "new": [item("любит сливы", w["tuchka"], w["likes"])]},                            # nothing to do
        {"was": [w["other"]], "new": [item("Пончик ей дорог", w["ponchik"], w["likes"])]},                      # to another card
    ])


def test_a_dry_run_checks_and_counts_and_writes_nothing(world):
    before = snapshot()
    result = final.apply(USER, full_plan(world))
    assert result["batch"] is None and result["embed"] == []
    assert (result["sources"], result["created"], result["created_history"], result["dropped"], result["unchanged"]) == (6, 3, 1, 1, 1)
    assert snapshot() == before
    assert run_sql("SELECT count(*) AS n FROM memory_placement_batches WHERE user_id = :u")[0].n == 0


def test_apply_makes_the_new_facts_archives_the_sources_and_keeps_every_link(world):
    w = world
    result = final.apply(USER, full_plan(w), write=True)
    assert result["batch"] and len(result["embed"]) == 4
    row = lambda i: run_sql("SELECT * FROM memories WHERE id = :i", i=i)[0]  # noqa: E731
    made = {r.fact_text: r for r in run_sql("SELECT * FROM memories WHERE user_id = :u AND source = 'memory_cleanup'")}
    assert set(made) == {"Тучка любит груши", "Тучка жила в Казани", "Тучка живёт в Пскове", "Пончик ей дорог"}
    pears, past, now, moved = (made[k] for k in ("Тучка любит груши", "Тучка жила в Казани", "Тучка живёт в Пскове", "Пончик ей дорог"))
    # N → 1: both sources archived under the new fact, its date is the newest one
    assert [(row(i).is_archived, row(i).merged_into) for i in (w["a"], w["b"])] == [(True, pears.id)] * 2
    assert pears.source_message_date == date(2026, 4, 1) and pears.review_status == "confirmed" and pears.is_current
    assert pears.person_id == w["tuchka"] and pears.section_id == w["likes"] and pears.mention_count == 2
    # history: the older value is not current and has its own start; the current one replaces it
    assert past.is_current is False and past.valid_from == date(2025, 1, 5) and now.replaces_id == past.id and now.is_current
    assert (row(w["old"]).is_archived, row(w["old"]).merged_into) == (True, now.id)
    # to another card: the new fact is on the other person
    assert moved.person_id == w["ponchik"] and moved.related_to == "Пончик" and row(w["other"]).is_archived
    # dropped: rejected, not archived; unchanged: not touched
    assert (row(w["wrong"]).review_status, row(w["wrong"]).is_archived) == ("rejected", False)
    assert (row(w["stay"]).is_archived, row(w["stay"]).review_status) == (False, "confirmed")


def test_a_fact_that_only_changes_its_place_keeps_its_row(world):
    w = world
    plan = make_plan([{"was": [w["wrong"]], "new": [item("дубль без смысла", w["tuchka"], w["likes"], related_person_id=w["ponchik"])]}])
    result = final.apply(USER, plan, write=True)
    row = run_sql("SELECT * FROM memories WHERE id = :i", i=w["wrong"])[0]
    assert result["moved"] == 1 and result["created"] == 0
    assert (row.section_id, row.related_person_id, row.is_archived) == (w["likes"], w["ponchik"], False)


def test_one_changed_source_stops_the_whole_batch_and_nothing_is_written(world):
    w = world
    plan = full_plan(w)
    run_sql("UPDATE memories SET fact_text = 'любит яблоки' WHERE id = :i", i=w["b"])      # she edited it after the plan was cut
    before = snapshot()
    with pytest.raises(final.Changed) as stopped:
        final.apply(USER, plan, write=True)
    assert stopped.value.ids == [w["b"]]
    assert snapshot() == before
    assert run_sql("SELECT count(*) AS n FROM memory_placement_batches WHERE user_id = :u")[0].n == 0


def test_a_section_moved_by_hand_or_an_archived_source_also_stops_it(world):
    w = world
    plan = full_plan(w)
    run_sql("UPDATE memories SET section_id = :s WHERE id = :i", s=w["health"], i=w["a"])
    with pytest.raises(final.Changed):
        final.apply(USER, plan, write=True)
    run_sql("UPDATE memories SET section_id = NULL, is_archived = true WHERE id = :i", i=w["a"])
    with pytest.raises(final.Changed):
        final.apply(USER, plan, write=True)


def test_undo_puts_the_whole_table_back_exactly_as_it_was(world):
    w = world
    before = snapshot()
    batch = final.apply(USER, full_plan(w), write=True)["batch"]
    assert snapshot() != before
    assert final.undo(USER, batch) == {"restored": 6, "removed": 4}
    assert snapshot() == before, "every column, including the sections, dates, «о ком», the history and updated_at"
    with pytest.raises(ValueError, match="already_undone"):
        final.undo(USER, batch)


def test_the_owners_lock_on_a_source_stays_on_the_new_fact_and_the_undo_is_exact(world):
    w = world
    run_sql("UPDATE memories SET locked = true WHERE id = :i", i=w["b"])
    before = snapshot()
    batch = final.apply(USER, full_plan(w), write=True)["batch"]
    made = {r.fact_text: r for r in run_sql("SELECT * FROM memories WHERE user_id = :u AND source = 'memory_cleanup'")}
    assert made["Тучка любит груши"].locked is True                      # one of its two sources was locked
    assert all(r.locked is False for k, r in made.items() if k != "Тучка любит груши")
    final.undo(USER, batch)
    assert snapshot() == before


def test_undo_keeps_the_subject_columns_of_a_fact_that_moved_to_another_card(world):
    w = world
    run_sql("UPDATE memories SET related_person_id = :r WHERE id = :i", r=w["tuchka"], i=w["other"])
    before = snapshot()
    batch = final.apply(USER, make_plan([{"was": [w["other"]], "new": [item("Пончик ей дорог", w["ponchik"], w["likes"])]}]),
                        write=True)["batch"]
    final.undo(USER, batch)
    assert snapshot() == before


def test_undo_stops_when_a_touched_row_was_changed_after_the_batch(world):
    w = world
    batch = final.apply(USER, full_plan(w), write=True)["batch"]
    made = run_sql("SELECT id FROM memories WHERE user_id = :u AND fact_text = 'Тучка любит груши'")[0].id
    run_sql("UPDATE memories SET is_archived = true WHERE id = :i", i=made)               # she archived the new fact by hand
    snap = snapshot()
    with pytest.raises(final.Changed) as stopped:
        final.undo(USER, batch)
    assert stopped.value.ids == [made] and snapshot() == snap


def test_a_plan_is_applied_once(world):
    plan = full_plan(world)
    final.apply(USER, plan, write=True)
    with pytest.raises(final.Changed):
        final.apply(USER, plan, write=True)


def test_a_bad_plan_is_refused_before_anything_is_written(world):
    w = world
    twice = {"version": 1, "sources": {str(w["a"]): expect(w["a"])},
             "groups": [{"was": [w["a"]], "new": []}, {"was": [w["a"]], "new": []}]}
    with pytest.raises(final.BadPlan):
        final.apply(USER, twice, write=True)
    with pytest.raises(final.BadPlan):                                                      # a source with no group
        final.apply(USER, {"version": 1, "sources": {str(w["a"]): expect(w["a"])}, "groups": []})
    ghost = make_plan([{"was": [w["a"]], "new": [item("x", 99999999, w["likes"])]}])
    with pytest.raises(final.BadPlan):
        final.apply(USER, ghost, write=True)


def test_a_batch_of_this_kind_is_not_undone_as_a_batch_of_sections(world):
    batch = final.apply(USER, full_plan(world), write=True)["batch"]
    with pytest.raises(LookupError):
        placement.undo(USER, batch)
    assert placement.batches(USER)[0]["facts"] == 6


def test_the_plan_file_must_be_private_and_the_price_is_counted_without_a_call(world, tmp_path):
    plan = full_plan(world)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    os.chmod(path, 0o644)
    with pytest.raises(SystemExit):
        script.load_plan(str(path))
    os.chmod(path, 0o600)
    assert script.load_plan(str(path))["version"] == 1
    note = script.price(plan)
    assert "4 новых фактов" in note and "платных вызовов нет" in note
