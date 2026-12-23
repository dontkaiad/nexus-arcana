"""#481: «стереть» a fact deletes its `fact_sources` rows in the same transaction; `scripts/erased_sources_clean.py` clears the ones left
by erases made before; `scripts/memory_reconcile.py` counts an erased fact that still has a source row. Fictional owner and names."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, insert, text

from core.db import get_engine
from core.repos import pg_people_repo as prepo
from core.repos.memories_table import memories
from scripts import erased_sources_clean as clean_script
from scripts import memory_reconcile as rec
from tests._people_helpers import insert_person

MARK = "test-erase-sources"
KEY = "sources: an erased fact that still has a source row"


def _wipe():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))      # the sources go with the facts (cascade)
        c.exec_driver_sql("DELETE FROM people WHERE user_id = %s", (MARK,))


@pytest.fixture(autouse=True)
def clean():
    _wipe()
    yield
    _wipe()


def fact(person_id: int, text_: str, status: str = "rejected") -> int:
    with get_engine().begin() as c:
        return c.execute(insert(memories).values(
            fact_text=text_, key_name="", category="🛒 Предпочтения", user_id=MARK, review_status=status, person_id=person_id,
            source_quote="цитата-" + text_).returning(memories.c.id)).scalar_one()


def source(fact_id: int, quote: str = "цитата") -> None:
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO fact_sources (fact_id, user_id, quote, import_batch) VALUES (:f, :u, :q, 'проект')"),
                  {"f": fact_id, "u": MARK, "q": quote})


def n_sources(*ids: int) -> int:
    with get_engine().connect() as c:
        return int(c.execute(text("SELECT count(*) FROM fact_sources WHERE fact_id = ANY(:i)"), {"i": list(ids)}).scalar_one())


def test_erase_deletes_the_sources_of_that_fact_only():
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    victim, other = fact(pid, "секрет Пончика"), fact(pid, "любит Рыжика", status="confirmed")
    source(victim)
    source(victim, "вторая")
    source(other)
    assert prepo.erase_fact(MARK, pid, victim) == "ok"
    assert n_sources(victim) == 0
    assert n_sources(other) == 1
    with get_engine().connect() as c:
        row = c.execute(text("SELECT fact_text, source_quote FROM memories WHERE id = :i"), {"i": victim}).first()
    assert row.fact_text == "" and row.source_quote is None


def test_a_refused_erase_keeps_the_sources():
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    alive = fact(pid, "любит Рыжика", status="confirmed")
    source(alive)
    assert prepo.erase_fact(MARK, pid, alive) == "not_rejected"
    assert n_sources(alive) == 1


def _reconcile() -> int:
    checks, _ = rec.run()
    return checks[KEY]


def test_the_reconciliation_sees_an_erased_fact_with_a_source_row():
    before = _reconcile()
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    victim = fact(pid, "секрет Пончика")
    source(victim)
    with get_engine().begin() as c:                       # an erase made before #481: the text is gone, the source stays
        c.execute(text("UPDATE memories SET fact_text = '', source_quote = NULL WHERE id = :i"), {"i": victim})
    assert _reconcile() == before + 1


def test_the_script_deletes_only_the_sources_of_erased_facts_and_prints_numbers_only(capsys):
    pid = insert_person(MARK, "Тучка Тестова", status="confirmed")
    victim, alive = fact(pid, "секрет Пончика"), fact(pid, "любит Рыжика", status="confirmed")
    source(victim)
    source(victim, "вторая")
    source(alive)
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET fact_text = '' WHERE id = :i"), {"i": victim})
    assert clean_script.main([]) == 0                    # dry run: nothing deleted
    assert n_sources(victim) == 2
    assert "ПРОБНЫЙ ПРОГОН" in capsys.readouterr().out
    assert clean_script.main(["--apply"]) == 0
    out = capsys.readouterr().out
    assert "НЕ совпало" not in out and "секрет" not in out and "цитата" not in out and "вторая" not in out
    assert n_sources(victim) == 0 and n_sources(alive) == 1
    assert clean_script.main(["--apply"]) == 0           # nothing left to delete: a second run is harmless
    assert n_sources(alive) == 1
