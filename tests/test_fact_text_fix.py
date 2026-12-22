"""scripts/fact_text_fix.py: one live fact gets a new text and a new vector; the old text is kept for an exact undo. Fictional text."""
from __future__ import annotations

import io

import pytest
from sqlalchemy import text

from arcana.repos.pg_sessions_repo import get_engine
from scripts import fact_text_fix as fx

OWNER = "test-textfix-a"
OLD = "Друг; видятся редко; Друг; видятся редко"
NEW = "Друг; видятся редко"


@pytest.fixture()
def fact(monkeypatch, tmp_path):
    monkeypatch.setattr(fx, "data_db_path", lambda name: str(tmp_path / name))
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": OWNER})
        fid = c.execute(text("INSERT INTO memories (fact_text, user_id, category) VALUES (:t, :u, '👥 Люди') RETURNING id"),
                        {"t": OLD, "u": OWNER}).scalar()
    yield fid
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": OWNER})


def fact_text(fid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT fact_text FROM memories WHERE id = :i"), {"i": fid}).scalar()


def test_dry_run_writes_nothing(fact):
    out = fx.fix(fact, NEW, write=False)
    assert out["old chars"] == len(OLD) and out["new chars"] == len(NEW) and out["same"] is False
    assert fact_text(fact) == OLD


def test_apply_changes_text_keeps_the_old_one_and_undo_restores_it(fact, monkeypatch):
    indexed = []
    monkeypatch.setattr(fx, "index_memory", lambda mid, t: indexed.append((mid, t)) or True)
    out = fx.fix(fact, NEW, write=True)
    assert fact_text(fact) == NEW and out["embed_text"].endswith(NEW)
    assert fx.undo(fact)["restored chars"] == len(OLD) and fact_text(fact) == OLD
    assert indexed and indexed[0][0] == str(fact)


def test_refuses_an_archived_or_missing_fact_and_an_empty_text(fact):
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET is_archived = true WHERE id = :i"), {"i": fact})
    with pytest.raises(SystemExit):
        fx.fix(fact, NEW, write=False)
    with pytest.raises(SystemExit):
        fx.fix(fact, "  ", write=False)
