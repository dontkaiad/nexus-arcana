"""«Что меняли помощники» (#495): one feed over the journals of assistants' writes, and their undo. All made up."""
from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core import assistant_writes, atelier, mcp_memory, memory_domains
from core.atelier.api import ApiAtelier
from core.db import get_engine
from core.repos import pg_mcp_memory_repo, pg_nexus_lists_mcp_repo, pg_nexus_lists_repo
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import assistants as route
from nexus.repos import pg_notes_repo
from tests._atelier_fake import READ, WRITE, FakeAtelier

MARK, OTHER = "test-assistants", "test-assistants-other"
TABLES = ("mcp_memory_writes", "memories", "mcp_note_writes", "notes", "nexus_lists_mcp_writes", "nexus_lists",
          "arcana_inventory")
W = "тучкобрикс"


def _sql(query, **params):
    with get_engine().begin() as c:
        return c.execute(text(query), params)


def _clean():
    for table in TABLES:
        _sql(f"DELETE FROM {table} WHERE user_id IN (:a, :b)", a=MARK, b=OTHER)


@pytest.fixture(autouse=True)
def fake(monkeypatch, tmp_path):
    monkeypatch.setattr(memory_domains, "data_db_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(mcp_memory, "_reindex", AsyncMock())

    async def user_id(tg_id):
        return {1: MARK, 2: OTHER}.get(tg_id)

    monkeypatch.setattr(route, "get_user_id", user_id)
    wardrobe = FakeAtelier()
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, MARK, transport=wardrobe.transport))
    _clean()
    yield wardrobe
    _clean()
    atelier.set_gateway(None)
    app.dependency_overrides.pop(current_user_id, None)


def client(tg_id=1) -> TestClient:
    app.dependency_overrides[current_user_id] = lambda: tg_id
    return TestClient(app)


def feed(tg_id=1, cursor=None):
    r = client(tg_id).get("/api/assistants/writes", params={"cursor": cursor} if cursor else None)
    assert r.status_code == 200, r.text
    return r.json()


def undo(*keys, tg_id=1):
    r = client(tg_id).post("/api/assistants/undo", json={"keys": list(keys)})
    assert r.status_code == 200, r.text
    return {x["key"]: x for x in r.json()["results"]}


def memory_write(user=MARK, fact=f"любит чай {W}", key=f"k-{W}"):
    return pg_mcp_memory_repo.write_fact(user_id=user, fact=fact, key=key, category="💡 Инсайт", related_to="",
                                         person_id=None, cat_id=None, cat_block=None, status="confirmed")


def idea(user=MARK, title=f"подкаст {W}"):
    note = _sql("INSERT INTO notes (title, user_id, is_archived) VALUES (:t, :u, false) RETURNING id", t=title, u=user).scalar_one()
    write = _sql("INSERT INTO mcp_note_writes (user_id, note_id) VALUES (:u, :n) RETURNING id", u=user, n=note).scalar_one()
    return note, write


def thing(name=f"Кабель {W}", user=MARK):
    return pg_nexus_lists_mcp_repo.add_inventory(user, [{"name": name}])


def wardrobe_row(number, *, actor="assistant", minutes=0, **over):
    at = _sql("SELECT now()").scalar() - timedelta(minutes=minutes)          # the database clock: the test one is frozen
    return {"id": number, "action": "item_edit", "actor": actor, "at": at.isoformat(), "title": "чёрная футболка",
            "changes": [{"field": "notes", "was": None, "now": "стирать отдельно"}], "undone": False, "expired": False,
            "changed": False, **over}


def test_one_feed_newest_first_with_plain_words(fake):
    memory_write()
    idea()
    thing()
    fake.feed = [wardrobe_row(5, actor=None, minutes=60)]
    body = feed()
    assert [r["source"] for r in body["rows"]] == ["lists", "idea", "memory", "atelier"]
    lists, note, fact, item = body["rows"]
    assert (lists["action"], lists["title"], lists["actor"]) == ("Добавил в инвентарь", f"Кабель {W}", "assistant")
    assert (note["action"], note["state"]) == ("Записал идею", "open")
    assert fact["changes"] == [{"label": "", "was": None, "now": f"любит чай {W}"}]
    assert item["actor"] == "unknown" and item["changes"] == [{"label": "заметки", "was": "пусто", "now": "стирать отдельно"}]
    assert body["next"] is None and body["unavailable"] == []


def test_pages_walk_every_journal_once(fake, monkeypatch):
    monkeypatch.setattr(assistant_writes, "PAGE", 2)
    monkeypatch.setattr(assistant_writes.feed, "__defaults__", (None, 2))
    for n in range(3):
        idea(title=f"идея {n} {W}")
        thing(f"вещь {n} {W}")
    fake.feed = [wardrobe_row(n, minutes=10 - n) for n in (1, 2, 3)]      # ids grow with time, as in the journal
    keys, cursor = [], None
    for _ in range(10):
        body = feed(cursor=cursor)
        keys += [r["key"] for r in body["rows"]]
        cursor = body["next"]
        if not cursor:
            break
    assert len(keys) == len(set(keys)) == 9


def test_another_owner_sees_and_undoes_nothing(fake):
    write = memory_write()["write_id"]
    _, note_write = idea()
    lists = thing()["write_id"]
    fake.feed = [wardrobe_row(5)]
    fake.writes[5] = lambda: None
    assert feed(tg_id=2)["rows"] == []
    got = undo(f"memory:{write}", f"idea:{note_write}", f"lists:{lists}", "atelier:5", tg_id=2)
    assert {r["outcome"] for r in got.values()} == {"not_found"}
    assert fake.writes[5] is not None and {r["state"] for r in feed()["rows"]} == {"open"}


def test_arcana_inventory_never_shows_and_cannot_be_undone_here():
    res = pg_nexus_lists_mcp_repo.add_arcana_inventory(MARK, [{"name": f"свеча {W}"}])
    assert feed()["rows"] == []
    assert undo(f"lists:{res['write_id']}")[f"lists:{res['write_id']}"]["outcome"] == "not_found"
    assert _sql("SELECT count(*) FROM arcana_inventory WHERE user_id = :u", u=MARK).scalar() == 1


def test_a_group_is_undone_and_a_second_time_is_safe(fake):
    first = memory_write()["write_id"]
    second = memory_write(fact=f"любит кофе {W}")["write_id"]          # the same record: newest comes back first
    _, note_write = idea()
    lists = thing()["write_id"]
    keys = [f"memory:{first}", f"memory:{second}", f"idea:{note_write}", f"lists:{lists}"]
    assert all(r["done"] for r in undo(*keys).values())
    again = undo(*keys)
    assert {r["outcome"] for r in again.values()} == {"already_undone"}
    assert {r["state"] for r in feed()["rows"]} == {"undone"}


def test_an_expired_row_stays_and_is_not_undone():
    _, write = idea()
    _sql("UPDATE mcp_note_writes SET created_at = '2020-01-01' WHERE id = :w", w=write)
    assert feed()["rows"][0]["state"] == "expired"
    assert undo(f"idea:{write}")[f"idea:{write}"]["outcome"] == "expired"


def test_her_later_change_is_shown_and_kept(fake):
    fact = memory_write()
    _sql("UPDATE memories SET fact_text = :t WHERE id = :i", t=f"её правка {W}", i=fact["memory_id"])
    note, note_write = idea()
    _sql("UPDATE notes SET title = title || ' правка', updated_at = now() + interval '5 seconds' WHERE id = :i", i=note)
    added = thing()
    pg_nexus_lists_repo._nl_update_sync(str(added["added"][0]["id"]), MARK, location="ящик")
    fake.feed, fake.refuses = [wardrobe_row(5, changed=True)], {5: "changed"}
    assert {r["state"] for r in feed()["rows"]} == {"changed"}
    got = undo(f"memory:{fact['write_id']}", f"idea:{note_write}", f"lists:{added['write_id']}", "atelier:5")
    assert {r["outcome"] for r in got.values()} == {"changed"} and not any(r["done"] for r in got.values())
    assert _sql("SELECT fact_text FROM memories WHERE id = :i", i=fact["memory_id"]).scalar() == f"её правка {W}"
    assert _sql("SELECT is_archived FROM notes WHERE id = :i", i=note).scalar() is False


def test_old_list_rows_take_the_name_from_the_live_row_or_say_it_is_lost():
    kept, gone = thing(f"Шнур {W}"), thing(f"Мышь {W}")
    _sql("UPDATE nexus_lists_mcp_writes SET item_names = NULL WHERE user_id = :u", u=MARK)
    _sql("DELETE FROM nexus_lists WHERE id = :i", i=gone["added"][0]["id"])
    titles = {r["id"]: r["title"] for r in feed()["rows"]}
    assert titles == {kept["write_id"]: f"Шнур {W}", gone["write_id"]: "название не сохранилось"}


def test_the_appearance_line_memory_sent_is_in_the_feed_and_comes_back(fake):
    fake.profile["figure"] = [f"высокая талия {W}"]
    row = memory_domains._keep(MARK, "figure", f"высокая талия {W}")
    assert feed()["rows"][0]["changes"] == [{"label": "строка", "was": None, "now": f"высокая талия {W}"}]
    assert undo(f"appearance:{row}")[f"appearance:{row}"]["done"] is True
    assert fake.lines("figure") == [] and feed()["rows"][0]["state"] == "undone"


@pytest.mark.parametrize("down", ["refused", "slow", "503"])
def test_a_silent_atelier_leaves_the_rest_of_the_feed(fake, caplog, down):
    caplog.set_level(logging.DEBUG)
    _, note_write = idea()
    fake.down = down
    body = feed()
    assert [r["source"] for r in body["rows"]] == ["idea"] and body["unavailable"] == ["atelier"]
    got = undo("atelier:5", f"idea:{note_write}")
    assert got["atelier:5"]["outcome"] == "unavailable" and got[f"idea:{note_write}"]["done"]
    assert W not in caplog.text


@pytest.mark.parametrize("request_", [
    ("get", "/api/assistants/writes?cursor=memory:x", None), ("get", "/api/assistants/writes?cursor=arcana:1", None),
    ("post", "/api/assistants/undo", {"keys": []}), ("post", "/api/assistants/undo", {"keys": ["arcana:1"]}),
    ("post", "/api/assistants/undo", {"keys": ["memory:1"], "user_id": OTHER}),
])
def test_bad_requests_are_refused(request_):
    method, path, body = request_
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client(), method)(path, **kwargs).status_code == 422


def test_without_a_session_there_is_no_feed():
    assert TestClient(app).get("/api/assistants/writes").status_code == 401
    assert TestClient(app).post("/api/assistants/undo", json={"keys": ["idea:1"]}).status_code == 401


def test_the_assistants_own_later_write_is_not_her_change():
    first = memory_write()["write_id"]
    second = memory_write(fact=f"любит кофе {W}")["write_id"]
    assert [r["state"] for r in feed()["rows"]] == ["open", "open"]
    got = undo(f"memory:{first}", f"memory:{second}")                 # asked oldest first, done newest first
    assert all(r["done"] for r in got.values())


@pytest.mark.parametrize("change", ["review_status = 'confirmed'", "review_status = 'rejected'", "is_current = false",
                                    "category = '🏠 Быт'"])
def test_her_decision_about_a_fact_is_not_undone(change):
    def write(fact):
        return pg_mcp_memory_repo.write_fact(user_id=MARK, fact=fact, key=f"k-{W}", category="💡 Инсайт", related_to="",
                                             person_id=None, cat_id=None, cat_block=None, status="pending")
    write(f"раз {W}")
    second = write(f"два {W}")
    _sql(f"UPDATE memories SET {change} WHERE id = :i", i=second["memory_id"])
    assert undo(f"memory:{second['write_id']}")[f"memory:{second['write_id']}"]["outcome"] == "changed"
    assert _sql("SELECT fact_text FROM memories WHERE id = :i", i=second["memory_id"]).scalar() == f"два {W}"


def test_a_group_keeps_the_order_of_the_screen(fake):
    fake.profile["figure"] = [f"строка {W}"]
    appearance = memory_domains._keep(MARK, "figure", f"строка {W}")
    fake.writes[5] = lambda: None
    fake.calls.clear()
    client(1).post("/api/assistants/undo", json={"keys": ["atelier:5", f"appearance:{appearance}"]})
    assert fake.calls[0] == "/wardrobe/write/undo"                     # the newer Atelier row first, as shown


@pytest.mark.parametrize("change", ["review_status = 'rejected'", "review_status = 'pending'", "key_name = 'другой ключ'"])
def test_her_decision_about_a_confirmed_fact_is_not_undone(change):
    memory_write(fact=f"раз {W}")
    second = memory_write(fact=f"два {W}")
    _sql(f"UPDATE memories SET {change} WHERE id = :i", i=second["memory_id"])
    assert undo(f"memory:{second['write_id']}")[f"memory:{second['write_id']}"]["outcome"] == "changed"
    assert _sql("SELECT fact_text FROM memories WHERE id = :i", i=second["memory_id"]).scalar() == f"два {W}"
