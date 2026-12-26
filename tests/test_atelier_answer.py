"""tests/test_atelier_answer.py — «какой у меня шампунь» from the bot is answered from the Atelier by code (#348).

A fake Atelier keeps the things; the model is mocked to fail if it is called. All data is invented.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core import atelier, classifier
from core.atelier import answer as obraz_answer
from core.atelier.api import ApiAtelier
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

MARK = OWNER
FAKE = {}


@pytest.fixture(autouse=True)
def _wardrobe():
    FAKE["it"] = FakeAtelier()
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=FAKE["it"].transport))
    yield
    atelier.set_gateway(None)


def make(**values):
    values.setdefault("type", "care")
    name = values.pop("name")
    return FAKE["it"].add_thing(name, **values)


@pytest.mark.parametrize("text,words", [
    ("какой у меня шампунь?", ["шампун"]),
    ("Какие у меня ботинки", ["ботинк"]),
    ("что у меня из обуви", ["обув"]),
    ("а какая моя тушь сейчас", ["туш"]),
    ("какой у меня шампунь для волос", ["шампун", "волос"]),
])
def test_question_words(text, words):
    assert obraz_answer.question_words(text) == words


@pytest.mark.parametrize("text", [
    "какой у меня кз номер", "какие у меня задачи на завтра", "какой у меня баланс", "какой у меня план на день",
    "купить шампунь", "шампунь закончился", "есть ли у меня ибупрофен", "какой корм у кота", "какой у меня корм для кота",
])
def test_other_questions_are_not_the_ateliers(text):
    assert obraz_answer.question_words(text) is None


def test_find_matches_name_brand_type_and_areas_and_orders_what_is_at_hand_first():
    old = make(name="Шампунь Тучка", state="archived")
    wanted = make(name="Шампунь Пончик", state="wishlist")
    low = make(name="Шампунь Рыжик", availability="running_low")
    fine = make(name="Шампунь ромашка", brand="Бренд-А", areas=["волосы"])
    make(name="Бальзам", areas=["волосы"])
    found = obraz_answer.find(MARK, ["шампун"])
    assert [i["id"] for i in found] == [fine["id"], low["id"], wanted["id"], old["id"]]
    assert [i["id"] for i in obraz_answer.find(MARK, ["шампун", "волос"])] == [fine["id"]]
    assert obraz_answer.find(MARK, ["бренд-а"])[0]["id"] == fine["id"]
    boots = make(type="shoes", name="Ботинки высокие")
    assert [i["id"] for i in obraz_answer.find(MARK, ["обув"])] == [boots["id"]]
    assert obraz_answer.find("test-obraz-answer-nobody", ["шампун"]) == []


def test_render_marks_state_and_stock_and_counts_the_rest():
    items = [make(name=f"Крем {n}") for n in range(7)]
    items[0]["availability"] = "out"
    text = obraz_answer.render(sorted(items, key=lambda i: i["id"]))
    assert text.startswith("🪞 В ателье:") and "закончилось" in text and "…и ещё 2" in text
    assert obraz_answer.render([make(name="<b>x</b>", state="wishlist")]).endswith("&lt;b&gt;x&lt;/b&gt;</b> — в вишлисте")


def _classify(text):
    with patch.object(classifier, "ask_claude", AsyncMock(side_effect=AssertionError("model called"))):
        return asyncio.run(classifier.classify(text, tz_offset=3, user_id=MARK))


def test_the_bot_routes_the_question_to_the_atelier_without_the_model():
    make(name="Шампунь Тучка")
    assert _classify("какой у меня шампунь?") == [{"type": "obraz_question", "text": "какой у меня шампунь?"}]


def test_nothing_in_the_atelier_leaves_the_question_where_it_went():
    with patch.object(classifier, "ask_claude", AsyncMock(return_value='{"type":"memory_search","query":"шампунь"}')) as ask:
        items = asyncio.run(classifier.classify("какой у меня шампунь?", tz_offset=3, user_id=MARK))
    ask.assert_awaited()
    assert items[0]["type"] == "memory_search"


def test_the_handler_answers_from_the_atelier_or_falls_back_to_memory():
    from nexus.handlers import obraz as handler

    msg = MagicMock(); msg.answer = AsyncMock()
    make(name="Шампунь Тучка")
    asyncio.run(handler.handle_obraz_question(msg, "какой у меня шампунь", user_id=MARK))
    assert "Шампунь Тучка" in msg.answer.await_args.args[0]
    with patch("nexus.handlers.memory.handle_memory_search", AsyncMock()) as memory:
        asyncio.run(handler.handle_obraz_question(msg, "какой у меня крем", user_id=MARK))
    memory.assert_awaited_once()
    assert memory.await_args.args[1] == {"text": "какой у меня крем"}


def test_an_atelier_that_does_not_answer_is_said_not_read_as_nothing():
    FAKE["it"].down = "refused"
    with pytest.raises(atelier.AtelierUnavailable):
        asyncio.run(obraz_answer.find_for(MARK, "какой у меня шампунь"))
