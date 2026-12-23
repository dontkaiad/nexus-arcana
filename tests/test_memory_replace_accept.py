"""#422, 4a: an accepted replacement sends the old fact to history, taking the acceptance back brings it again — on every road of the inbox
(import review, an agent's guess, «looks like fact N», a cleanup card that holds a changed value). Fictional owner, cats Тучка, Пончик, Рыжик."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from core import memory_inbox as svc
from core.db import get_engine
from core.repos import pg_memory_inbox_repo as inbox

MARK = "test-replace-accept"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(svc, "_embed", lambda texts, input_type="document": [])
    monkeypatch.setattr("core.mcp_memory._reindex", AsyncMock())

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memory_proposals WHERE user_id = :u"), {"u": MARK})
            c.execute(text("DELETE FROM memory_cleanup_groups WHERE user_id = :u"), {"u": MARK})
            c.execute(text("UPDATE memories SET replaces_id = NULL, similar_to = NULL, merged_into = NULL WHERE user_id = :u"), {"u": MARK})
            c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": MARK})
    wipe()
    yield
    wipe()


def fact(text_, *, source="import_claude", status="pending", **cols):
    cols = {"fact_text": text_, "key_name": text_, "category": "🐾 Коты", "user_id": MARK, "source": source, "review_status": status, **cols}
    with get_engine().begin() as c:
        return c.execute(text(f"INSERT INTO memories ({', '.join(cols)}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id"), cols).scalar_one()


def current(fid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT is_current FROM memories WHERE id = :i"), {"i": fid}).scalar()


def card(ref):
    inbox.reconcile(MARK)
    with get_engine().connect() as c:
        return c.execute(text("SELECT id FROM memory_proposals WHERE user_id = :u AND ref = :r"), {"u": MARK, "r": ref}).scalar_one()


@pytest.mark.asyncio
async def test_an_imported_replacement_retires_the_old_fact_and_undo_brings_it_back():
    old = fact("Тучка ест корм А", source="manual", status="confirmed")
    new = fact("Тучка ест корм Б", replaces_id=old)
    pid = card(f"fact:{new}")
    assert current(old) is True                                    # waiting: nothing changed yet
    await svc.decide(MARK, pid, "accept")
    assert current(old) is False
    await svc.decide(MARK, pid, "undo")
    assert current(old) is True
    await svc.decide(MARK, pid, "reject")                          # rejected: the old one stays
    assert current(old) is True


@pytest.mark.asyncio
async def test_a_guess_of_an_agent_that_replaces_retires_the_old_fact_on_accept():
    old = fact("Пончик спит в коробке", source="manual", status="confirmed")
    new = fact("Пончик спит на подоконнике", source="mcp_observation", replaces_id=old)
    pid = card(f"fact:{new}")
    await svc.decide(MARK, pid, "accept")
    assert current(old) is False and current(new) is True


@pytest.mark.asyncio
async def test_looks_like_accept_keeps_both_and_undo_does_not_touch_the_old_one():
    old = fact("Рыжик любит окно", source="manual", status="confirmed")
    new = fact("Рыжик любит смотреть в окно", source="auto", similar_to=old)
    pid = card(f"fact:{new}")
    await svc.decide(MARK, pid, "accept")
    assert current(old) is True                                    # a different thing, not a replacement
    await svc.decide(MARK, pid, "undo")
    assert current(old) is True


@pytest.mark.asyncio
async def test_undo_of_one_replacement_keeps_history_while_another_accepted_one_holds_it():
    old = fact("Тучка весит четыре", source="manual", status="confirmed")
    first = fact("Тучка весит пять", replaces_id=old)
    second = fact("Тучка весит шесть", replaces_id=old)
    p1, p2 = card(f"fact:{first}"), card(f"fact:{second}")
    await svc.decide(MARK, p1, "accept")
    await svc.decide(MARK, p2, "accept")
    await svc.decide(MARK, p1, "undo")
    assert current(old) is False                                   # the second acceptance still holds it in history
    await svc.decide(MARK, p2, "undo")
    assert current(old) is True


@pytest.mark.asyncio
async def test_a_cleanup_card_that_holds_a_changed_value_retires_the_old_fact_and_undo_brings_it_back():
    old = fact("Пончик живёт у окна", source="manual", status="confirmed")
    a = fact("Пончик живёт у двери", replaces_id=old)
    b = fact("Пончик теперь живёт у двери", source="import_claude")
    with get_engine().begin() as c:
        gid = c.execute(text("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) VALUES (:u, :i, 'Пончик живёт у двери', '🐾 Коты') "
                             "RETURNING id"), {"u": MARK, "i": [a, b]}).scalar_one()
    pid = card(f"cleanup:{gid}")
    await svc.decide(MARK, pid, "accept")
    assert current(old) is False
    await svc.decide(MARK, pid, "undo")
    assert current(old) is True
