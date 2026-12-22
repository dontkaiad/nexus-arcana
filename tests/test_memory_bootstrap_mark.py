"""#467: `scripts/memory_bootstrap_mark.py` files facts into a section and sets the mark «offered only to a direct question»;
undo restores exactly what it changed. Fictional facts only."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_memory_taxonomy_repo as repo
from scripts import memory_bootstrap_mark as mark

U = "test-bootstrap-mark"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(mark, "_manifest_dir", lambda: str(tmp_path))
    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": U})
    wipe()
    yield
    wipe()


def fact(section="about.general"):
    sid = repo.sections()[section].id
    with get_engine().begin() as c:
        return c.execute(text("INSERT INTO memories (fact_text, user_id, section_id) VALUES ('вымышленный факт', :u, :s) RETURNING id"),
                         {"u": U, "s": sid}).scalar()


def state(i):
    with get_engine().connect() as c:
        return tuple(c.execute(text("SELECT section_id, offer_unasked FROM memories WHERE id=:i"), {"i": i}).one())


def test_dry_run_changes_nothing_and_apply_then_undo_restores_exactly():
    a, b, other = fact(), fact("work.current"), fact()
    before = {i: state(i) for i in (a, b, other)}
    p = mark.plan(U, [a, b], "about.who", False)
    assert len(p["new"]) == 2 and {i: state(i) for i in (a, b, other)} == before
    mark.apply(U, p)
    who = repo.sections()["about.who"].id
    assert state(a) == (who, False) and state(b) == (who, False) and state(other) == before[other]
    mark.undo()
    assert {i: state(i) for i in (a, b, other)} == before
    with pytest.raises(SystemExit):
        mark.undo()


def test_only_a_mark_keeps_the_section_and_a_fact_that_already_has_it_is_not_counted():
    a = fact("health.allergies")
    p = mark.plan(U, [a], None, False)
    assert [(n[1], n[2]) for n in p["new"]] == [(state(a)[0], False)]
    mark.apply(U, p)
    assert mark.plan(U, [a], None, False)["new"] == []
    assert mark.plan(U, [a, 999999999], None, True)["missing"] == [999999999]


def test_a_wrong_section_stops_the_script():
    with pytest.raises(SystemExit):
        mark.plan(U, [fact()], "about.nowhere", None)
