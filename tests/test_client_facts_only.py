"""A client's card holds client facts only; lines move between the two cards by the owner's tap, with «Вернуть» (#561).
Real test DB, made-up names."""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_client_links as cl
from core.repos import pg_client_moves_repo as moves
from core.repos import pg_people_repo as prepo
from tests._people_helpers import insert_person
from tests.test_client_person_links import MARK, OTHER, _clean, api, mk_client  # noqa: F401
from tests.test_people_api import mk_fact


@pytest.fixture(autouse=True)
def _clean_facts(_clean):  # noqa: F811
    yield
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE user_id IN (:a, :b)"), {"a": MARK, "b": OTHER})


def pair(**client):
    p = insert_person(MARK, "Тучка")
    return p, mk_client("Тучка", person_id=p, **client)


def card(cid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT notes, request FROM clients WHERE id = :i"), {"i": cid}).first()


def facts(pid):
    return [f["text"] for f in prepo.list_facts(MARK, pid)]


def test_model_gets_the_client_side_only():
    p, c = pair(notes="пиши коротко", request="про дом", birthday=date(1990, 3, 5))
    mk_fact(p, "likes", "confirmed", "любит чай", user=MARK)
    assert cl.person_context(MARK, c) == "ДР: 05.03.1990\nЗапрос: про дом\nЗаметки: пиши коротко"
    assert cl.person_context(OTHER, c) == ""
    assert not cl.is_self_client(MARK, c) and cl.is_self_client(MARK, mk_client("Я", type_="self"))


async def test_bot_card_takes_nothing_from_memory():
    from arcana.handlers import clients as handler
    p, c = pair()
    mk_fact(p, "likes", "confirmed", "любит чай", user=MARK)
    client = MagicMock(id=str(c), contact="", since="", request="", notes="")
    client.name = "Тучка"
    repo = MagicMock(find=AsyncMock(return_value=client), sessions_for=AsyncMock(return_value=[]), rituals_for=AsyncMock(return_value=[]))
    message = MagicMock(answer=AsyncMock())
    message.from_user.id = 700000002
    with patch.object(handler, "_repo", repo), patch.object(handler, "ask_claude", AsyncMock(return_value="Тучка")), \
         patch("core.memory.get_memories_for_context", AsyncMock(return_value="любит чай")) as memory:
        await handler.handle_client_info(message, "что у Тучки", MARK)
    said = message.answer.await_args.args[0]
    assert "Есть в Людях" in said and "любит чай" not in said
    memory.assert_not_awaited()


def test_a_fact_goes_to_the_client_and_back():
    p, c = pair(notes="пиши коротко")
    fid = mk_fact(p, "likes", "confirmed", "спрашивает про переезд", user=MARK)
    move = moves.to_client(MARK, c, fid)
    assert card(c).notes == "пиши коротко\nспрашивает про переезд" and facts(p) == []
    with pytest.raises(moves.MoveError):
        moves.to_client(MARK, c, fid)                       # the second tap moves nothing
    moves.undo(MARK, c, move)
    assert card(c).notes == "пиши коротко" and facts(p) == ["спрашивает про переезд"]
    with pytest.raises(moves.MoveError):
        moves.undo(MARK, c, move)


def test_a_line_goes_to_people_and_back_in_its_place():
    p, c = pair(notes="первая\nлюбит чай\nтретья", request="про дом")
    done = moves.to_person(MARK, c, "notes", "любит чай")
    assert card(c).notes == "первая\nтретья" and facts(p) == ["любит чай"] and card(c).request == "про дом"
    assert [m["text"] for m in moves.overview(MARK, c)["moved"]] == ["любит чай"]
    moves.undo(MARK, c, done["move_id"])
    assert card(c).notes == "первая\nлюбит чай\nтретья" and facts(p) == []


def test_a_fact_she_already_had_survives_the_undo():
    p, c = pair(notes="любит чай")
    first = moves.to_person(MARK, c, "notes", "любит чай")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE clients SET notes = 'любит чай' WHERE id = :i"), {"i": c})
    again = moves.to_person(MARK, c, "notes", "любит чай")
    assert not again["created"] and again["memory_id"] == first["memory_id"]
    moves.undo(MARK, c, again["move_id"])
    assert facts(p) == ["любит чай"] and card(c).notes == "любит чай"


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_a_hidden_fact_with_the_same_words_does_not_swallow_the_line(status):
    p, c = pair(notes="любит чай")
    done = moves.to_person(MARK, c, "notes", "любит чай")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE memories SET review_status = :s WHERE id = :i"), {"s": status, "i": done["memory_id"]})
        conn.execute(text("UPDATE clients SET notes = 'любит чай' WHERE id = :i"), {"i": c})
    again = moves.to_person(MARK, c, "notes", "любит чай")
    assert again["created"] and [f["text"] for f in moves.overview(MARK, c)["moved"]] == ["любит чай", "любит чай"]
    assert any(f["id"] == again["memory_id"] and f["review_status"] == "confirmed" for f in prepo.list_facts(MARK, p))


async def test_the_bot_adds_to_the_notes_and_keeps_what_is_there():
    from arcana.handlers.clients import _update_notion
    _, c = pair(notes="спрашивает про переезд")
    for notes in ("пиши коротко", "пиши коротко\nпо вечерам"):      # the collecting mode sends all it has gathered
        assert (await _update_notion(str(c), {"user_id": MARK, "notes": notes, "contacts": []}))[0]
    assert card(c).notes == "спрашивает про переезд\nпиши коротко\nпо вечерам"


def test_undo_overwrites_nothing_edited_since():
    p, c = pair(notes="любит чай")
    done = moves.to_person(MARK, c, "notes", "любит чай")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE memories SET fact_text = 'любит кофе' WHERE id = :i"), {"i": done["memory_id"]})
    with pytest.raises(moves.MoveError) as err:
        moves.undo(MARK, c, done["move_id"])
    assert err.value.code == "changed" and facts(p) == ["любит кофе"] and card(c).notes is None


def test_only_a_linked_client_of_this_owner():
    p, c = pair(notes="строка")
    fid = mk_fact(p, "likes", "confirmed", "факт", user=MARK)
    for user, cid in ((OTHER, c), (MARK, mk_client("Пончик", notes="строка")), (MARK, mk_client("Я", type_="self", person_id=insert_person(MARK, "Я", is_self=True)))):
        for call in (lambda: moves.overview(user, cid), lambda: moves.to_client(user, cid, fid),
                     lambda: moves.to_person(user, cid, "notes", "строка")):
            with pytest.raises(moves.MoveError):
                call()
    stranger = mk_fact(insert_person(MARK, "Рыжик"), "likes", "confirmed", "чужой факт", user=MARK)
    with pytest.raises(moves.MoveError):
        moves.to_client(MARK, c, stranger)                  # a fact of another person does not go onto this card
    assert card(c).notes == "строка"


def test_api_sort_move_and_undo(api):  # noqa: F811
    p, c = pair(notes="пиши коротко")
    fid = mk_fact(p, "likes", "confirmed", "любит чай", user=MARK)
    body = api.get(f"/api/arcana/clients/{c}/sort").json()
    assert body["facts"] == [{"id": fid, "text": "любит чай"}] and body["lines"] == [{"field": "notes", "text": "пиши коротко"}]
    move = api.post(f"/api/arcana/clients/{c}/sort/to-client", json={"fact_id": fid}).json()["move_id"]
    assert api.post(f"/api/arcana/clients/{c}/sort/undo", json={"move_id": move}).status_code == 200
    with patch("arcana.repos.client_sort_repo.spawn_index") as index:
        assert api.post(f"/api/arcana/clients/{c}/sort/to-person", json={"field": "notes", "line": "пиши коротко"}).status_code == 200
    index.assert_called_once()
    assert api.post(f"/api/arcana/clients/{c}/sort/to-person", json={"field": "name", "line": "Тучка"}).status_code == 409
    foreign = mk_client("Чужой", user=OTHER, notes="строка")
    assert api.get(f"/api/arcana/clients/{foreign}/sort").status_code == 404
