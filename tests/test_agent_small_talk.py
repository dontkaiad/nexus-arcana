"""#647: small talk is not a note, «надо» and a due date make a task, a phrase with several things loses none.
Model replies are written by hand (tests/test_agent_brain.py's fake transport): no network and no money."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core import manner
from nexus.agent import brain
from test_agent_brain import U, Model, _clean, thought, use  # noqa: F401 — _clean is the fixture

NOW = datetime(2027, 3, 1, 12, 0, tzinfo=timezone(timedelta(hours=3)))


@pytest.mark.parametrize("said", ["привет", "Доброе утро!", "спасибо, ты молодец", "ахаха ну и день", "спасибо большое 🌙"])
async def test_small_talk_costs_nothing_and_writes_nothing(monkeypatch, said):
    model = Model(monkeypatch, [use("add_note", text=said, to="notes")])
    got = await brain.plan(U, thought(said))
    assert (got["status"], got["actions"], got["calls"], model.requests) == ("small_talk", [], 0, [])


@pytest.mark.parametrize("said", ["привет, купи корм", "ахаха Пончик уронил ёлку", "день рождения Рыжика в мае", "спасибо соседке за ключи отдать коробку"])
def test_a_thought_with_a_greeting_is_still_a_thought(said):
    assert not manner.small_talk(said)


@pytest.mark.parametrize("said", ["надо разобрать шкаф", "не забыть перенести цветы в ванную", "до понедельника отправить анкету",
                                  "в четверг в 19 сдать работу по керамике", "надо разобрать ящик с проводами",
                                  "Надо купить корм", "купить корм завтра", "купи корм завтра",
                                  "в четверг в 19 занятие по керамике", "27 ноября в 15:00 примерка"])
async def test_must_and_a_due_date_make_a_task(monkeypatch, said):
    Model(monkeypatch, [use("add_note", text=said, to="notes")])
    got = await brain.plan(U, thought(said))
    assert [(a["tool"], a["input"]["title"]) for a in got["actions"]] == [("add_task", said)]


@pytest.mark.parametrize("said", ["идея: надо бы придумать сервис", "сегодня хороший свет на кухне", "вчера в 5 Тучка чихала",
                                  "рецепт лимонада с мятой",
                                  "не нужно покупать корм", "не надо звонить в банк", "ну надо же, какая красота",
                                  "код от домофона 14:20", "магазин работает до 21:00", "поезд в 14:20 с Московского",
                                  "Тучка любит вставать в 9:00", "мне нужно больше света в кадре",
                                  "не надо звонить в банк завтра"])
def test_a_note_stays_a_note(said):
    assert not brain.reads_as_task(said, 3, NOW)


async def test_an_extra_answer_is_sent_back_and_the_fact_is_written(monkeypatch):
    said = "так ну значит купить корм и ещё завтра в два забрать посылку а и Пончик не ест курицу"
    buy = use("add_to_list", "t1", list="buy", items=[{"name": "корм"}])
    task = use("add_task", "t2", title="забрать посылку", when_words="завтра в два")
    model = Model(monkeypatch, [buy, task, use("answer", "t3", text="Пончик ест рыбу")],
                  [buy, use("remember", "t4", about="Пончик", fact="не ест курицу")])
    got = await brain.plan(U, thought(said))
    assert [a["tool"] for a in got["actions"]] == ["add_to_list", "add_task", "remember"]
    assert got["status"] == "planned" and len(model.requests) == 2
    assert "ничего не спрошено" in str(model.requests[1]["messages"][-1])


async def test_an_answer_that_comes_again_is_dropped_and_the_records_stay(monkeypatch):
    reply = [use("add_task", "t1", title="полить цветы"), use("answer", "t2", text="хорошо")]
    model = Model(monkeypatch, reply, reply)
    got = await brain.plan(U, thought("полить цветы, и всё на этом"))
    assert [a["tool"] for a in got["actions"]] == ["add_task"] and len(model.requests) == 2
