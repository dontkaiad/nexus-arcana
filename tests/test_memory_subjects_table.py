"""Subjects of memory (ADR-0058 §1, #420): every fact gets one, the old rows by backfill. Fictional names only."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from core import memory as mem
from core.db import get_engine
from core.repos import pg_cats_repo, pg_people_repo as prepo, pg_subjects_repo
from tests._people_helpers import insert_person

USER = "u-subjects"


def rows(sql, **params):
    with get_engine().connect() as c:
        return c.execute(text(sql), {"u": USER, **params}).all()


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.scalar() if result.returns_rows else None


def clean():
    for table in ("memories", "clients", "cats", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")
    run_sql("DELETE FROM subject_kinds WHERE code = 'garden'")


@pytest.fixture(autouse=True)
def env():
    clean()
    yield
    clean()


def kind_of(subject_id):
    return run_sql("SELECT k.code FROM subjects s JOIN subject_kinds k ON k.id = s.kind_id WHERE s.id = :s", s=subject_id)


def subject_of(table, row_id):
    return run_sql(f"SELECT subject_id FROM {table} WHERE id = :i", i=row_id)


def add_fact(text_="факт", category="🛒 Предпочтения", **cols):
    cols = {"fact_text": text_, "key_name": text_, "category": category, "user_id": USER, "review_status": "confirmed",
            **cols}
    names = ", ".join(cols)
    return run_sql(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id", **cols)


def fact(fact_id):
    return rows("SELECT subject_id, related_subject_id, section_id FROM memories WHERE id = :i", i=fact_id)[0]


def people_and_cat():
    me = insert_person(USER, "Кай", is_self=True, status="confirmed")
    friend = insert_person(USER, "Пончик", status="confirmed", aliases=["Пончик"])
    cat = pg_cats_repo.create(USER, "Тучка")
    return me, friend, cat["id"] if isinstance(cat, dict) else cat


def test_every_card_gets_a_subject_of_its_kind():
    me, friend, cat = people_and_cat()
    assert [kind_of(subject_of("people", me)), kind_of(subject_of("people", friend)),
            kind_of(subject_of("cats", cat))] == ["self", "person", "cat"]


def test_a_fact_follows_the_card_it_is_moved_to():
    me, friend, cat = people_and_cat()
    fid = add_fact(person_id=friend, related_person_id=me)
    assert fact(fid).subject_id == subject_of("people", friend)
    assert fact(fid).related_subject_id == subject_of("people", me)
    run_sql("UPDATE memories SET person_id = NULL, cat_id = :c, related_person_id = NULL WHERE id = :i", c=cat, i=fid)
    assert (fact(fid).subject_id, fact(fid).related_subject_id) == (subject_of("cats", cat), None)
    run_sql("UPDATE memories SET cat_id = NULL WHERE id = :i", i=fid)
    assert fact(fid).subject_id is None


def test_a_deleted_card_takes_its_subject():
    _, friend, _ = people_and_cat()
    fid = add_fact(person_id=friend)
    subject = subject_of("people", friend)
    run_sql("DELETE FROM people WHERE id = :i", i=friend)
    assert kind_of(subject) is None and fact(fid).subject_id is None


def test_merged_cards_keep_who_a_fact_is_about():
    me, friend, _ = people_and_cat()
    twin = insert_person(USER, "Рыжик", status="confirmed")
    fid = add_fact(person_id=me, related_person_id=twin)
    prepo.merge_people(USER, twin, friend)
    assert fact(fid).related_subject_id == subject_of("people", friend)


def test_backfill_fills_old_rows_and_undo_takes_it_back(tmp_path, monkeypatch):
    from scripts import memory_subjects_backfill as script
    me, friend, cat = people_and_cat()
    about_friend = add_fact("a", person_id=friend)
    general = add_fact("про котов вообще", category="🐾 Коты")
    nobody = add_fact("ничей")
    setting = add_fact("лимит", category="💰 Лимит", key_name="лимит_x")
    with get_engine().begin() as c:                     # the state before #420
        c.execute(text("UPDATE memories SET subject_id = NULL WHERE user_id = :u"), {"u": USER})
        for table in ("people", "cats"):
            c.execute(text(f"UPDATE {table} SET subject_id = NULL WHERE user_id = :u"), {"u": USER})
        c.execute(text("DELETE FROM subjects WHERE user_id = :u"), {"u": USER})

    assert pg_subjects_repo.missing(USER) == {"people": 2, "cats": 1, "facts": 1, "related": 0, "general_cats": 1}
    assert [r.id for r in script.left_without_subject(USER)] == [nobody]
    assert setting not in [r.id for r in script.left_without_subject(USER)]

    rollback = tmp_path / "rollback.json"
    script.apply(USER, str(rollback))
    assert fact(about_friend).subject_id == subject_of("people", friend)
    assert fact(general).subject_id == subject_of("people", me)
    assert run_sql("SELECT t.code FROM memories m JOIN memory_sections s ON s.id = m.section_id "
                   "JOIN memory_topics t ON t.id = s.topic_id WHERE m.id = :i", i=general) == "cats_general"
    assert fact(nobody).subject_id is None
    assert set(pg_subjects_repo.missing(USER).values()) == {0}
    with pytest.raises(FileExistsError):
        script.apply(USER, str(rollback))

    pg_subjects_repo.undo(USER, json.loads(rollback.read_text()))
    assert (fact(about_friend).subject_id, fact(general).subject_id, fact(general).section_id) == (None, None, None)
    assert rows("SELECT id FROM subjects WHERE user_id = :u") == []


def test_report_lists_unlinked_clients_with_candidates():
    from scripts import memory_subjects_backfill as script
    people_and_cat()
    run_sql("INSERT INTO clients (user_id, name, type_id) VALUES (:u, 'Пончик', "
            "(SELECT id FROM client_type WHERE code = 'paid'))")
    assert "Пончик: Пончик" in script.report(USER)


def test_a_new_kind_of_subject_is_a_row():
    kind = run_sql("INSERT INTO subject_kinds (code, name) VALUES ('garden', 'Сад') RETURNING id")
    subject = run_sql("INSERT INTO subjects (user_id, kind_id) VALUES (:u, :k) RETURNING id", k=kind)
    assert fact(add_fact(subject_id=subject)).subject_id == subject


@pytest.mark.parametrize("text_, expect", [("у меня свежий батон", "sure"), ("батон свежий", "undo"),
                                            ("она ест батон", "ask")])
def test_a_confirmed_suggestion_gets_its_subject(monkeypatch, text_, expect):
    from core import memory_repeats, memory_write
    me = insert_person(USER, "Кай", is_self=True, status="confirmed")
    monkeypatch.setattr(mem, "_parse_fact", AsyncMock(return_value=(text_, "🏠 Быт", "", "батон")))
    monkeypatch.setattr(memory_write, "load_sections", lambda: {})
    monkeypatch.setattr(memory_repeats, "check", AsyncMock(return_value=memory_repeats.Verdict("new")))

    async def save(fact_, category, link, key):
        return str(add_fact(fact_, category=category))

    message, keyboard = asyncio.run(mem.store_suggested(text_, USER, save, "Запомнил"))
    row = rows("SELECT id, person_id, subject_id FROM memories WHERE user_id = :u")[0]
    if expect == "sure":                                # первое лицо: ни вопроса, ни отмены
        assert keyboard is None and row.person_id == me
    elif expect == "undo":
        assert row.person_id == me and keyboard.inline_keyboard[0][0].callback_data == f"mr:undo:{row.id}"
    else:
        assert row.subject_id is None
        assert keyboard.inline_keyboard[0][0].callback_data == f"mr:at:{row.id}:{me}"
        assert pg_subjects_repo.attach(USER, row.id, person_id=me)
        assert fact(row.id).subject_id == subject_of("people", me)
        assert not pg_subjects_repo.attach(USER, row.id, person_id=me)
