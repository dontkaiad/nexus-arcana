"""One contract, two executors: every test runs on the local Atelier and on the module API (a fake server). Made-up things
only; no storage, no model."""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import text

from core import atelier, cloudinary_client
from core.atelier import AtelierRejected, AtelierUnavailable, answer
from core.atelier.api import ApiAtelier
from core.atelier.local import LocalAtelier
from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

pytestmark = pytest.mark.usefixtures("_clean")
TABLES = ("obraz_mcp_writes", "obraz_items", "obraz_routines", "obraz_profile")


@pytest.fixture
def _clean():
    def wipe():
        with get_engine().begin() as c:
            for t in TABLES:
                c.execute(text(f"DELETE FROM {t} WHERE user_id = :u"), {"u": OWNER})
    wipe()
    yield
    atelier.set_gateway(None)
    wipe()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return FakeAtelier()


@pytest.fixture(params=["local", "api"])
def gate(request, fake):
    value = LocalAtelier() if request.param == "local" else ApiAtelier("http://atelier.test", READ, WRITE, OWNER,
                                                                         transport=fake.transport)
    atelier.set_gateway(value)
    return value


def _thing(**over):
    return repo.create_item(OWNER, {"name": "Чёрная футболка", "type": "clothing", **over})


async def test_a_question_about_a_thing_is_answered(gate):
    _thing()
    found = await answer.find_for(OWNER, "какая у меня футболка?")
    assert [i["name"] for i in found] == ["Чёрная футболка"] and "Чёрная футболка" in answer.render(found)
    assert await answer.find_for(OWNER, "какой у меня зонт?") == []


def test_appearance_fact_search_summary_card_and_map(gate):
    assert gate.add_appearance_fact(OWNER, "figure", "тестовая строка о росте") == {"section": "figure", "label": "Фигура"}
    _thing()
    assert [f["text"] for f in gate.search_appearance(OWNER, "росте")] == ["тестовая строка о росте"]
    assert gate.summary(OWNER)["counts"]["owned"] == 1
    assert gate.card(OWNER)["total"] == 1
    piece = gate.map(OWNER)
    assert piece["available"] and {s["code"]: s["count"] for s in piece["shelves"]}["owned"] == 1
    assert piece["look"] and piece["add"] and "Чёрная" not in str(piece)          # names of shelves and counts, no facts


def test_similar_things(gate):
    _thing()
    assert [s["name"] for s in gate.similar(OWNER, {"name": "Футболка чёрная", "type": "clothing"})] == ["Чёрная футболка"]


async def test_a_thing_from_a_photo(gate):
    values = {"name": "Тестовые ботинки", "type": "shoes", "state": "owned", "seasons": [], "brand": None}
    with patch.object(cloudinary_client, "is_configured", return_value=True), \
         patch.object(cloudinary_client, "upload_private", AsyncMock(return_value="obraz/test")):
        item, stored = await gate.create_from_photo(OWNER, values, b"image")
    assert item["name"] == "Тестовые ботинки" and stored
    assert [i["name"] for i in repo.list_items(OWNER)] == ["Тестовые ботинки"]


@pytest.mark.parametrize("kind,data", [("appearance", {}), ("item", {"name": "тестовый шампунь"}),
                                       ("routine", {"name": "тестовый уход", "steps": ["умыться", "крем"]}),
                                       ("routine", {"name": "тестовый уход", "steps": []})])
def test_a_cleanup_card_goes_to_the_atelier_and_comes_back(gate, kind, data):
    with get_engine().begin() as c:
        state = gate.handover(c, OWNER, kind, "тестовая строка про волосы", data)
    holds = lambda: bool(repo.list_items(OWNER) or repo.list_routines(OWNER)                        # noqa: E731
                         or any(r["entries"] for r in repo.list_profile(OWNER)))
    assert holds()
    with get_engine().begin() as c:
        gate.revert_handover(c, OWNER, state)
    assert not holds()


def test_undo_of_an_unknown_write(gate):
    assert gate.undo_write(OWNER, 987654321)["outcome"] == "not_found"


# ── the Atelier does not answer (the API executor only) ───────────────────────

@pytest.fixture
def api(fake):
    value = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)
    atelier.set_gateway(value)
    return value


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
    count = lambda: (len(repo.list_items(OWNER)) + len(repo.list_routines(OWNER))                       # noqa: E731
                     + sum(len(r["entries"]) for r in repo.list_profile(OWNER)))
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
    _thing()
    api.map(OWNER)
    fake.down = "refused"
    again = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)      # after a restart
    piece = again.map(OWNER)
    assert piece["available"] is False and piece["shelves"]


def test_another_user_sees_and_writes_nothing(api, fake):
    _thing()
    assert api.find_things("someone-else") == [] and api.similar("someone-else", {"name": "футболка"}) == []
    assert api.card("someone-else")["total"] == 0 and api.search_appearance("someone-else", None) == []
    assert api.map("someone-else")["shelves"] == [] and api.export_extra("someone-else") is None
    assert api.undo_write("someone-else", 1) == {"outcome": "not_found"}
    for call in (lambda: api.summary("someone-else"), lambda: api.add_appearance_fact("someone-else", "figure", "х"),
                 lambda: api.handover(None, "someone-else", "appearance", "х", {})):
        with pytest.raises(AtelierRejected):
            call()
    assert fake.calls == []


def test_the_link_to_the_page_is_the_public_one(fake):
    inside = ApiAtelier("http://atelier:8000", READ, WRITE, OWNER, transport=fake.transport,
                        public_url="https://atelier.example")
    assert inside.card(OWNER)["url"] == inside.today(OWNER, date(2026, 1, 5))["url"] == "https://atelier.example/"
    plain = ApiAtelier("http://atelier:8000", READ, WRITE, OWNER, transport=fake.transport)
    assert plain.card(OWNER)["url"] == "http://atelier:8000/"


@pytest.mark.parametrize("down", ["404", "409", "302"])
async def test_a_refused_read_is_not_an_empty_wardrobe(api, fake, down):
    fake.down = down
    with pytest.raises(AtelierUnavailable):
        await answer.find_for(OWNER, "какая у меня футболка?")


async def test_a_forgotten_owner_setting_is_not_an_empty_wardrobe(fake):
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, "", transport=fake.transport))
    with pytest.raises(AtelierUnavailable):
        await answer.find_for(OWNER, "какая у меня футболка?")


def test_a_card_that_never_went_to_the_atelier_is_undone(gate):
    gate.revert_handover(None, OWNER, {})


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
