"""Steps 2 and 3 of the consolidation (#424): groups from the model, texts and history by code. The model is faked;
names and facts are fictional."""
from datetime import date

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_memory_taxonomy_repo
from tests._people_helpers import insert_person

USER = "u-merge"


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.all() if result.returns_rows else None


@pytest.fixture(autouse=True)
def env():
    for table in ("memories", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")
    yield
    for table in ("memories", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")


def sections():
    return pg_memory_taxonomy_repo.sections()


def add(person, fact, day=None, source="bot"):
    return run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, source_message_date, "
                   "source) VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :d, :s) RETURNING id",
                   t=fact, p=person, d=day, s=source)[0].id


def placed_as(codes):
    return {str(i): {"section": code, "about": "", "whose": "", "new_section": "", "name": "", "steps": []}
            for i, code in codes.items()}


def statuses(*ids):
    return {i: ("status", "", 0) for i in ids}


@pytest.fixture
def card():
    return insert_person(USER, "Пончик", status="confirmed")


def cut_fact(card):
    fact = run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, source_message_date, "
                   "source, source_quote, import_sources) VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :d, 'bot', :q, :s) "
                   "RETURNING id", t="Марк работает в пекарне, живёт в Казани", p=card, d=date(2026, 3, 1), q="цитата", s=["проект"])[0].id
    placed = placed_as({fact: "person.general"})
    placed[str(fact)]["parts"] = [{"text": "Марк работает в пекарне", "section": "person.work"},
                                  {"text": "Марк живёт в Пскове", "section": "person.lives"}]
    return fact, placed


def story(card, texts):
    """facts of one person with their dates; → ids in the order given"""
    return [add(card, t, d) for t, d in texts]


def direct(card, value, written):
    """a fact the owner said herself (her «запомни»): dated by the day it was written"""
    return run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, created_at, source) "
                   "VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :c, 'mcp') RETURNING id", t=value, p=card, c=written)[0].id


def one_current(items, section):
    return [i for i in items if i.section == section and not i.check]


def test_with_whom_is_a_set_one_fact_for_each_and_repeats_merged():
    s = sections()
    assert not s["home.with_whom"].single_current and s["home.where"].single_current


