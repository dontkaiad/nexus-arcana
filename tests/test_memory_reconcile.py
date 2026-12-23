"""tests/test_memory_reconcile.py — `scripts/memory_reconcile.py` (#425): reads the new columns against the old ones, prints numbers only.

Real database. The test compares the counts BEFORE and AFTER its own rows, so rows of other tests do not matter. Each break below is a
drift the trigger would leave if it stopped working: the check must see it. Names are fictional; the output carries no text and no id."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, insert, text

from core.db import get_engine
from core.repos.memories_table import memories
from scripts import memory_reconcile as rec
from tests._people_helpers import insert_person

MARK = "test-reconcile"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.execute(text("DELETE FROM cats WHERE user_id = :u"), {"u": MARK})
        c.exec_driver_sql("DELETE FROM people WHERE user_id = %s", (MARK,))


@pytest.fixture(autouse=True)
def clean():
    _clean()
    yield
    _clean()


def fact(**kw) -> int:
    base = dict(fact_text="факт", key_name="", category="🛒 Предпочтения", user_id=MARK, review_status="confirmed")
    base.update(kw)
    with get_engine().begin() as c:
        return c.execute(insert(memories).values(**base).returning(memories.c.id)).scalar_one()


def delta(before: dict, after: dict) -> dict:
    return {k: after[k] - before[k] for k in after if after[k] != before[k]}


def now():
    checks, extra = rec.run()
    return {**checks, **{"info " + k: v for k, v in extra.items()}}


def test_clean_rows_match_everywhere():
    before = now()
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    with get_engine().begin() as c:
        cid = c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, 'Рыжик') RETURNING id"), {"u": MARK}).scalar_one()
    a = fact(person_id=pid)
    fact(cat_id=cid, review_status="pending")
    fact(person_id=pid, is_archived=True)
    fact(source_quote="цитата", source_chat_id=7, quote_author="kai")
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO fact_sources (fact_id, user_id, platform, chat_id, message_date, quote, quote_author, import_batch) "
                       "SELECT id, user_id, NULL, source_chat_id, NULL, source_quote, quote_author, NULL FROM memories "
                       "WHERE user_id = :u AND source_quote IS NOT NULL"), {"u": MARK})
    d = delta(before, now())
    assert {k: v for k, v in d.items() if not k.startswith("info")} == {}        # nothing drifted
    assert d["info facts in total"] == 4 and a


def test_each_kind_of_drift_is_seen():
    before = now()
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    other = insert_person(MARK, "Пончик Образцов", status="confirmed")
    f1 = fact(person_id=pid)
    f2 = fact(person_id=pid)
    f3 = fact(source_quote="цитата", source_chat_id=7)
    f4 = fact(source_quote="другая", source_chat_id=8)
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET status_id = NULL WHERE id = :i"), {"i": f1})                       # no status
        c.execute(text("UPDATE memories SET subject_id = (SELECT subject_id FROM people WHERE id = :o) WHERE id = :i"),
                  {"o": other, "i": f2})                                                                         # subject of another person
        c.execute(text("INSERT INTO fact_sources (fact_id, user_id, chat_id, quote) VALUES (:i, :u, 8, 'не та цитата')"),
                  {"i": f4, "u": MARK})                                                                         # first row differs
    d = delta(before, now())
    assert d["status: facts without a status"] == 1
    assert d["subject: person_id set, subject differs from the person's"] == 1
    assert d["sources: a fact with source columns and no source row"] == 1       # f3
    assert d["sources: the source rows differ from the columns"] == 1       # f4
    assert f3 and f4


def test_a_later_import_repeat_is_a_normal_state_and_a_lost_batch_is_not():
    before = now()
    f = fact(source_quote="цитата", source_chat_id=7, import_sources=["проект-А"])
    g = fact(source_quote="другая", source_chat_id=8, import_sources=["проект-Б"])
    with get_engine().begin() as c:
        # the bot wrote the quote first; a later import repeat added a row of its own with the batch
        for fid, chat, quote in ((f, 7, "цитата"), (g, 8, "другая")):
            c.execute(text("INSERT INTO fact_sources (fact_id, user_id, chat_id, quote) VALUES (:i, :u, :c, :q)"),
                      {"i": fid, "u": MARK, "c": chat, "q": quote})
        c.execute(text("INSERT INTO fact_sources (fact_id, user_id, import_batch) VALUES (:i, :u, 'проект-А')"), {"i": f, "u": MARK})
    d = delta(before, now())
    assert d.get("sources: the source rows differ from the columns") == 1        # only g: its batch has no row


def test_a_status_that_disagrees_with_the_flags_is_seen():
    before = now()
    f = fact()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET status_id = (SELECT id FROM memory_statuses WHERE code = 'archived') WHERE id = :i"), {"i": f})
    assert delta(before, now())["status: status differs from the flags"] == 1


def test_main_prints_numbers_only_and_the_exit_code_follows_the_checks(capsys, monkeypatch):
    f = fact(fact_text="СЕКРЕТНЫЙ ТЕКСТ ФАКТА")
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET status_id = NULL WHERE id = :i"), {"i": f})
    code = rec.main([])
    out = capsys.readouterr().out
    assert code == 1 and "НЕ совпало" in out and "СЕКРЕТНЫЙ" not in out
    assert all(line.split(":")[0] for line in out.splitlines())
    monkeypatch.setattr(rec, "run", lambda: ({"status: x": 0}, {"facts in total": 5}))
    assert rec.main([]) == 0
    assert "итог: совпало" in capsys.readouterr().out
