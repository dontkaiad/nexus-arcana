"""Nexus and the Atelier over the module API (a fake server). Made-up things only; no storage, no model."""
from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from core import atelier
from core.atelier import AtelierRejected, AtelierUnavailable, answer
from core.atelier.api import ApiAtelier
from core.db import get_engine
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

TODAY = date(2026, 11, 18)                 # the frozen clock of the tests (tests/conftest.py)

@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    yield FakeAtelier()
    atelier.set_gateway(None)


@pytest.fixture
def api(fake):
    value = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)
    atelier.set_gateway(value)
    return value


async def test_a_question_about_a_thing_is_answered(api, fake):
    fake.add_thing("Чёрная футболка")
    found = await answer.find_for(OWNER, "какая у меня футболка?")
    assert [i["name"] for i in found] == ["Чёрная футболка"] and "Чёрная футболка" in answer.render(found)
    assert await answer.find_for(OWNER, "какой у меня зонт?") == []


def test_appearance_fact_search_summary_board_and_map(api, fake):
    assert api.add_appearance_fact(OWNER, "figure", "тестовая строка о росте") == {"section": "figure", "label": "Фигура"}
    fake.add_thing("Чёрная футболка")
    assert [f["text"] for f in api.search_appearance(OWNER, "росте")] == ["тестовая строка о росте"]
    assert api.summary(OWNER)["counts"]["total"] == 1
    piece = api.map(OWNER)
    assert piece["available"] and {s["code"]: s["count"] for s in piece["shelves"]}["owned"] == 1
    assert piece["look"] and piece["add"] and "Чёрная" not in str(piece)          # names of shelves and counts, no facts


def test_similar_things(api, fake):
    fake.add_thing("Чёрная футболка")
    assert [s["name"] for s in api.similar(OWNER, {"name": "чёрная футболка", "type": "clothing"})] == ["Чёрная футболка"]


async def test_a_thing_from_a_photo(api, fake):
    values = {"name": "Тестовые ботинки", "type": "shoes", "state": "owned", "seasons": [], "brand": None}
    item, stored = await api.create_from_photo(OWNER, values, b"image")
    assert item["name"] == "Тестовые ботинки" and stored
    assert [i["name"] for i in fake.items] == ["Тестовые ботинки"]


@pytest.mark.parametrize("kind,data", [("appearance", {}), ("item", {"name": "тестовый шампунь"}),
                                       ("routine", {"name": "тестовый уход", "steps": ["умыться", "крем"]}),
                                       ("routine", {"name": "тестовый уход", "steps": []})])
def test_a_cleanup_card_goes_to_the_atelier_and_comes_back(api, fake, kind, data):
    state = api.handover(None, OWNER, kind, "тестовая строка про волосы", data)
    holds = lambda: bool(fake.items or fake.routines or any(fake.profile.values()))                 # noqa: E731
    assert holds()
    api.revert_handover(None, OWNER, state)
    assert not holds()


def test_undo_of_an_unknown_write(api):
    assert api.undo_write(OWNER, 987654321)["outcome"] == "not_found"


# ── the Atelier does not answer ──────────────────────────────────────────────

@pytest.mark.parametrize("down", ["refused", "slow", "503", "429", "401"])
async def test_no_answer_is_never_no_such_thing(api, fake, down):
    fake.down = down
    with pytest.raises(AtelierUnavailable):
        await answer.find_for(OWNER, "какая у меня футболка?")
    message = AsyncMock()
    from nexus.handlers.obraz import handle_obraz_question
    await handle_obraz_question(message, "какая у меня футболка?", user_id=OWNER)
    message.answer.assert_awaited_once_with(atelier.CANNOT_LOOK)


def test_a_write_that_may_have_arrived_says_so_and_is_not_repeated(api, fake):
    fake.down = "slow"
    with pytest.raises(AtelierUnavailable) as e:
        api.add_appearance_fact(OWNER, "figure", "тестовая строка")
    assert e.value.sent and fake.calls == ["/appearance/fact"]
    fake.down = "refused"
    with pytest.raises(AtelierUnavailable) as e:
        api.add_appearance_fact(OWNER, "figure", "тестовая строка")
    assert not e.value.sent


@pytest.mark.parametrize("kind,data", [("appearance", {}), ("item", {"name": "тестовый шампунь"}),
                                       ("routine", {"name": "тестовый уход", "steps": ["умыться"]})])
def test_a_card_accepted_again_after_a_lost_answer_is_one_record(api, fake, kind, data):
    card = lambda: api.handover(None, OWNER, kind, "тестовая строка про волосы", {**data, "card": 7})   # noqa: E731
    count = lambda: len(fake.items) + len(fake.routines) + sum(len(v) for v in fake.profile.values())   # noqa: E731
    fake.down = "lost"
    with pytest.raises(AtelierUnavailable) as e:
        card()
    assert e.value.sent and count() == 1
    fake.down = None
    state = card()
    assert count() == 1
    api.revert_handover(None, OWNER, state)
    assert count() == 0


def test_the_last_piece_of_the_map_outlives_the_module(api, fake):
    fake.add_thing("Чёрная футболка")
    api.map(OWNER)
    fake.down = "refused"
    again = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)      # after a restart
    piece = again.map(OWNER)
    assert piece["available"] is False and piece["shelves"]


def test_another_user_sees_and_writes_nothing(api, fake):
    fake.add_thing("Чёрная футболка")
    assert api.find_things("someone-else") == [] and api.similar("someone-else", {"name": "футболка"}) == []
    assert api.board("someone-else", TODAY)["look"] is None and api.search_appearance("someone-else", None) == []
    assert api.map("someone-else")["shelves"] == [] and api.export_extra("someone-else") is None
    assert api.undo_write("someone-else", 1) == {"outcome": "not_found"}
    for call in (lambda: api.summary("someone-else"), lambda: api.board_act("someone-else", {"action": "other"}), lambda: api.add_appearance_fact("someone-else", "figure", "х"),
                 lambda: api.handover(None, "someone-else", "appearance", "х", {})):
        with pytest.raises(AtelierRejected):
            call()
    assert fake.calls == []


def test_the_link_to_the_page_is_the_public_one(fake):
    inside = ApiAtelier("http://atelier:8000", READ, WRITE, OWNER, transport=fake.transport,
                        public_url="https://atelier.example")
    assert inside.board(OWNER, TODAY)["url"] == inside.today(OWNER, date(2026, 1, 5))["url"] == "https://atelier.example/"
    plain = ApiAtelier("http://atelier:8000", READ, WRITE, OWNER, transport=fake.transport)
    assert plain.board(OWNER, TODAY)["url"] == "http://atelier:8000/"


@pytest.mark.parametrize("down", ["404", "409", "302"])
async def test_a_refused_read_is_not_an_empty_wardrobe(api, fake, down):
    fake.down = down
    with pytest.raises(AtelierUnavailable):
        await answer.find_for(OWNER, "какая у меня футболка?")


async def test_a_forgotten_owner_setting_is_not_an_empty_wardrobe(fake):
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, "", transport=fake.transport))
    with pytest.raises(AtelierUnavailable):
        await answer.find_for(OWNER, "какая у меня футболка?")


def test_a_card_that_never_went_to_the_atelier_is_undone(api):
    api.revert_handover(None, OWNER, {})


@pytest.mark.parametrize("down,words", [("slow", "не знаю"), ("refused", "осталась как была")])
def test_a_card_says_what_happened_to_it(api, fake, down, words):
    from core.repos.pg_memory_consolidate_repo import _to_atelier
    fake.down = down
    with pytest.raises(atelier.CardError, match=words):
        _to_atelier(None, OWNER, "item", "тестовая строка", {"name": "тестовый шампунь"})


def test_a_card_accepted_before_the_move_is_not_written_back(api):
    with pytest.raises(ValueError, match="переехала"):
        api.revert_handover(None, OWNER, {"item": 1})


async def test_an_appearance_fact_with_an_unknown_outcome_is_not_copied_to_memory(api, fake):
    import json
    from unittest.mock import AsyncMock
    from core import memory
    from core.repos.memories_table import memories
    from sqlalchemy import func, select

    fake.down = "slow"
    reply = json.dumps({"fact": "у меня тестовая тату на руке", "category": "💡 Инсайт", "связь": "я", "ключ": "тату_x"},
                       ensure_ascii=False)
    with patch.object(memory, "ask_claude", AsyncMock(return_value=reply)):
        result = await memory.parse_and_store("у меня тестовая тату на руке", OWNER, bot_label="☀️ Nexus")
    assert result["kind"] == "obraz_unknown"
    with get_engine().connect() as c:
        assert c.execute(select(func.count()).select_from(memories).where(memories.c.user_id == OWNER)).scalar_one() == 0


async def test_the_same_words_again_are_not_parsed_anew_and_not_added_twice(api, fake, tmp_path, monkeypatch):
    import json
    from unittest.mock import AsyncMock
    from core import memory, pending_kv

    monkeypatch.setattr(pending_kv, "_DB_PATH", str(tmp_path / "pending.db"))
    words = "у меня тестовый шрам на колене"
    replies = [json.dumps({"fact": f, "category": "💡 Инсайт", "связь": "я", "ключ": "шрам_x"}, ensure_ascii=False)
               for f in ("у меня тестовый шрам на колене", "Тестовый шрам: колено")]
    model = AsyncMock(side_effect=replies)
    with patch.object(memory, "ask_claude", model):
        fake.down = "slow"
        assert (await memory.parse_and_store(words, OWNER, bot_label="☀️ Nexus"))["kind"] == "obraz_unknown"
        fake.down = None
        assert (await memory.parse_and_store(words, OWNER, bot_label="☀️ Nexus"))["kind"] == "obraz"
    assert model.await_count == 1
    assert [f["text"] for f in api.search_appearance(OWNER, "шрам")] == ["у меня тестовый шрам на колене"]


async def test_an_unknown_outcome_answers_424_so_the_offline_queue_goes_on(api, fake):
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from miniapp.backend.routes import writes

    with patch.object(writes, "get_user_id", AsyncMock(return_value=OWNER)), \
         patch("core.memory.parse_and_store", AsyncMock(return_value={"kind": "obraz_unknown"})):
        with pytest.raises(HTTPException) as refused:
            await writes._memory_create(writes.NoteBody(text="тестовый факт"), 1)
    assert refused.value.status_code == 424


def test_a_card_whose_record_she_changed_says_so(api, fake):
    from core.repos.pg_memory_consolidate_repo import _to_atelier
    fake.route = lambda path, body: httpx.Response(409, json={"detail": {"code": "written_already"}})
    with pytest.raises(atelier.CardError, match="уже записана"):
        _to_atelier(None, OWNER, "item", "тестовая строка", {"name": "тестовый шампунь", "card": 1})


# ── the section of the Mini App ──────────────────────────────────────────────

@pytest.fixture
def section(api, fake, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import shell

    async def owner(tg_id):
        return OWNER
    monkeypatch.setattr(shell, "_owner", owner)
    app = FastAPI()
    app.include_router(shell.router, prefix="/api")
    app.dependency_overrides[current_user_id] = lambda: 1
    return TestClient(app)


def test_the_section_shows_the_board_and_a_tap_changes_it_in_the_atelier(section, fake):
    shampoo = fake.add_thing("тестовый шампунь", type="care", availability="running_low")
    seen = section.get("/api/shell/atelier").json()
    assert seen["available"] and seen["attention"][0]["id"] == shampoo["id"] and seen["url"]
    assert "items" not in seen                                       # the list of things is only in the Atelier
    after = section.post("/api/shell/atelier/act", json={"action": "bought", "item_id": shampoo["id"]})
    assert after.status_code == 200 and after.json()["attention"] == [] and shampoo["availability"] == "in_stock"


def test_a_look_changed_on_the_other_screen_and_a_bad_tap(section, fake):
    assert section.post("/api/shell/atelier/act", json={"action": "wear", "look_id": 2, "shown": [1]}).status_code == 409
    assert section.post("/api/shell/atelier/act", json={"action": "burn"}).status_code == 422


@pytest.mark.parametrize("down", ["refused", "slow", "503"])
def test_a_silent_atelier_shows_the_last_board_with_its_time(section, fake, down):
    fake.add_thing("тестовый шампунь", type="care", availability="running_low")
    before = section.get("/api/shell/atelier").json()
    fake.down = down
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport))        # after a restart
    seen = section.get("/api/shell/atelier").json()
    assert before["generated_at"] and seen == {**before, "available": False}


def test_what_a_tap_changed_is_what_is_kept(section, fake):
    shampoo = fake.add_thing("тестовый шампунь", type="care", availability="running_low")
    section.get("/api/shell/atelier")
    section.post("/api/shell/atelier/act", json={"action": "bought", "item_id": shampoo["id"]})
    fake.down = "refused"
    assert section.get("/api/shell/atelier").json()["attention"] == []


def test_the_look_of_another_day_is_not_shown_as_todays(api, fake):
    fake.add_thing("тестовый шампунь", type="care", availability="running_low")
    assert api.board(OWNER, TODAY)["look"]
    fake.down = "refused"
    later = api.board(OWNER, TODAY + timedelta(days=1))
    assert later["look"] is None and later["attention"] and later["generated_at"].startswith(TODAY.isoformat())
    assert api.board("someone-else", TODAY)["attention"] == []


@pytest.mark.parametrize("down", ["refused", "slow", "503"])
def test_a_silent_atelier_never_read_before(section, fake, down):
    fake.down = down
    seen = section.get("/api/shell/atelier").json()
    assert seen["available"] is False and seen["look"] is None and seen["generated_at"] is None and seen["url"]
    assert section.post("/api/shell/atelier/act", json={"action": "other"}).status_code == 503
    assert fake.calls.count("/board/act") == 1                       # a tap is never repeated by itself


def test_the_inventory_shows_what_she_has_in_the_atelier(section, fake):
    fake.add_thing("Чёрная футболка", brand="Тест")
    fake.add_thing("тестовый шампунь", type="care", availability="running_low")
    fake.add_thing("Хочу такое", state="wishlist")
    seen = section.get("/api/shell/atelier/things").json()
    assert [(x["name"], x["shelf"], x["about"]) for x in seen["items"]] == [
        ("Чёрная футболка", "Гардероб", "одежда · Тест"), ("тестовый шампунь", "Уход", "уход · заканчивается")]
    fake.down = "refused"
    silent = section.get("/api/shell/atelier/things").json()
    assert silent == {**seen, "available": False} and seen["generated_at"]


def test_what_runs_out_and_the_urgent_wishes_are_to_buy(section, fake):
    cream = fake.add_thing("тестовый крем", type="care", availability="running_low")
    shampoo = fake.add_thing("тестовый шампунь", type="care", availability="out")
    boots = fake.add_thing("Ботинки", type="shoes", state="wishlist", priority=1)
    fake.add_thing("тестовое мыло", type="care", availability="in_stock")
    fake.add_thing("Шарф", type="accessory", state="wishlist", priority=2)
    rows = section.get("/api/shell/atelier/to-buy").json()["items"]
    assert [(r["name"], r["wish"], r["about"]) for r in rows] == [
        ("тестовый шампунь", False, "уход · закончилось"), ("Ботинки", True, "обувь · срочно"), ("тестовый крем", False, "уход · заканчивается")]

    undo = section.post("/api/shell/atelier/bought", json={"item_id": boots["id"], "wish": True}).json()["undo_id"]
    section.post("/api/shell/atelier/bought", json={"item_id": shampoo["id"], "wish": False})
    section.post("/api/shell/atelier/bought", json={"item_id": cream["id"], "wish": False})
    assert boots["state"] == "owned" and shampoo["availability"] == cream["availability"] == "in_stock"
    assert section.get("/api/shell/atelier/to-buy").json()["items"] == []

    assert section.post("/api/shell/atelier/bought/undo", json={"undo_id": undo}).json() == {"outcome": "undone"}
    assert [r["name"] for r in section.get("/api/shell/atelier/to-buy").json()["items"]] == ["Ботинки"]
    fake.down = "refused"
    assert section.post("/api/shell/atelier/bought", json={"item_id": boots["id"], "wish": True}).status_code == 503
