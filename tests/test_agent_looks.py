"""What a place of the map gives the agent for a question: everything that was asked about, the days counted by code, and
«показано N из M» when it does not fit. Invented things only."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa

from core import atelier, module_map
from core.asked_period import period
from core.atelier import AtelierUnavailable
from core.db import get_engine
from nexus.agent import brain, look

U = "looks-owner"
MSK = timezone(timedelta(hours=3))
NOW = datetime(2026, 3, 12, 15, 0, tzinfo=MSK)                       # a Thursday


def asked(words: str):
    module_map.ask(words, NOW)


async def opened(place: str, **args):
    return await look.run(U, "look", {"place": place, **args}, cap=4000)


@pytest.mark.parametrize("words, first, last", [
    ("что горит сегодня по саду?", (3, 12), (3, 12)), ("а завтра что по саду?", (3, 13), (3, 13)),
    ("что было вчера", (3, 11), (3, 11)), ("хлопоты недели", (3, 9), (3, 15)),
    ("а на следующей неделе?", (3, 16), (3, 22)), ("сад в выходные", (3, 14), (3, 15)),
    ("полив в этом месяце", (3, 1), (3, 31)), ("полив через неделю", (3, 16), (3, 22)),
    ("полив на той неделе", (3, 2), (3, 8)), ("полив месяц назад", (2, 1), (2, 28)), ("полив в следующем месяце", (4, 1), (4, 30)), ("что по саду в пятницу?", (3, 13), (3, 13)), ("а полив 20.03?", (3, 20), (3, 20))])
def test_the_days_of_a_question(words, first, last):
    assert period(words, NOW.date()) == (date(2026, *first), date(2026, *last))


def test_a_question_without_days():
    assert period("покажи рецепт пирога", NOW.date()) is None and period("неделимый остаток", NOW.date()) is None


# ── tasks ────────────────────────────────────────────────────────────────────

def _task(title, due="", ring="", repeat="Нет", whole=False):
    return SimpleNamespace(title=title, deadline=due, reminder=ring, repeat=repeat, deadline_all_day=whole, category="")


def _tasks(monkeypatch, rows):
    from core.repos import pg_tasks_repo
    monkeypatch.setattr(pg_tasks_repo, "_list_active_sync", lambda uid, progress: rows)


WEEK = [_task("старое", "2026-03-05T09:00:00+00:00"), _task("полить фикус", ring="2026-03-12T10:00:00+00:00", repeat="Ежедневно"),
        _task("в пятницу", "2026-03-13T09:15:00+00:00"), _task("в понедельник", "2026-03-16T09:00:00+00:00"),
        _task("без даты"), *[_task(f"дальнее {n}", "2026-05-01T09:00:00+00:00") for n in range(25)],
        _task("воскресное", "2026-03-15T09:00:00+00:00")]


async def test_the_week_is_whole_and_ends_on_sunday_on_her_clock(monkeypatch):
    _tasks(monkeypatch, WEEK)
    asked("перечисли хлопоты этой недели")
    out = await opened("tasks", query="на этой неделе")
    assert "Дела на 09.03 пн — 15.03 вс: 4 из 31" in out and "Без срока ещё 1: без даты" in out
    assert "воскресное" in out and "в понедельник" not in out and "дальнее" not in out
    assert "срок 13.03 пт 12:15" in out                                       # 09:15 UTC
    assert out.index("старое") < out.index("полить фикус")                    # overdue first


async def test_what_burns_today_holds_the_reminders_and_the_overdue(monkeypatch):
    _tasks(monkeypatch, WEEK)
    asked("что горит сегодня по саду?")
    out = await opened("tasks")
    assert "полить фикус · СЕГОДНЯ, напоминание 12.03 чт 13:00, повтор ежедневно" in out and "старое · ПРОСРОЧЕНО" in out
    assert "в пятницу" not in out


async def test_a_question_about_a_thing_is_not_narrowed_to_days(monkeypatch):
    _tasks(monkeypatch, WEEK)
    asked("когда поливать фикус?")
    out = await opened("tasks", query="фикус")
    assert "по словам «фикус» — 1 из 31" in out and out.split("\n")[1].startswith("полить фикус")


async def test_a_word_of_the_model_that_is_in_no_title_does_not_drop_the_days(monkeypatch):
    _tasks(monkeypatch, WEEK)
    asked("что горит сегодня по саду?")
    out = await opened("tasks", query="срочные")
    assert "Дела на 12.03 чт" in out and "дальнее" not in out


# ── notes and lists ──────────────────────────────────────────────────────────

async def test_every_note_is_there(monkeypatch):
    from nexus.repos import pg_notes_repo
    rows = [SimpleNamespace(title=f"мысль {n}", tags=[], date="2026-03-01") for n in range(26)]
    monkeypatch.setattr(pg_notes_repo, "_list_recent_sync", lambda uid, limit: rows)
    asked("покажи рецепт пирога")
    out = await opened("notes")
    assert "всего 26" in out and "мысль 25" in out


@pytest.mark.parametrize("query", ["инструменты", "отвёртки"])
async def test_nothing_under_the_word_shows_the_whole_list(monkeypatch, query):
    from core import mcp_lists
    items = [{"name": f"вещь {n}"} for n in range(60)] + [{"name": "отвёртка крестовая"}, {"name": "Шуруповёрт"}]
    monkeypatch.setattr(mcp_lists, "list_inventory", lambda uid, limit: {"items": items})
    asked("что есть из инструментов?")
    out = await opened("inventory", query=query)
    assert "отвёртка крестовая" in out and "Шуруповёрт" in out
    assert ("из 62" in out) or ("вот все — 62" in out)


async def test_what_does_not_fit_is_counted(monkeypatch):
    from core import mcp_lists
    monkeypatch.setattr(mcp_lists, "list_shopping",
                        lambda uid, limit: {"items": [{"name": f"очень длинное название покупки {n}"} for n in range(300)]})
    asked("перечисли, что купить для сада")
    out = await opened("purchases")
    assert len(out) <= 4000 and "из 300, это не всё" in out


# ── the Atelier ──────────────────────────────────────────────────────────────

def _thing(n, name, kind, state="owned", **over):
    return {"id": n, "name": name, "type": kind, "state": state, "brand": "", "color": "", "material": "", "areas": [],
            "availability": "", **over}


THINGS = [_thing(1, "Ботинки высокие", "shoes", color="чёрный"), _thing(2, "Свитер", "clothing", material="шерсть"),
          _thing(3, "Крем для рук", "care", brand="Тучка"), _thing(4, "Старый плащ", "clothing", "archived"),
          _thing(5, "Юбка длинная", "clothing", "wishlist", color="бордовый"), _thing(6, "Кеды", "shoes", "wishlist"),
          *[_thing(10 + n, f"Бальзам номер {n}", "care", "wishlist") for n in range(30)]]


@pytest.fixture
def wardrobe():
    gate = MagicMock()
    gate.find_things.return_value = THINGS
    gate.map.return_value = {"available": True, "shelves": [
        {"code": "things", "title": "вещи", "count": 3}, {"code": "wishlist", "title": "вишлист", "count": 32},
        {"code": "looks", "title": "образы", "count": 4}]}
    atelier.set_gateway(gate)
    yield gate
    atelier.set_gateway(None)


@pytest.mark.parametrize("words, args, inside, outside", [
    ("покажи весь мой вишлист", {"shelf": "wishlist"}, ["Юбка", "Кеды", "Бальзам номер 29", "всего 32"], ["Свитер", "плащ"]),
    ("а одежда из вишлиста?", {"shelf": "things", "query": "вишлист одежда"}, ["Юбка", "одежда — 1"],
     ["Кеды", "Бальзам"]),
    ("а обувь какая есть?", {"shelf": "things", "query": "обувь"}, ["Ботинки", "обувь — 1"], ["Кеды", "Свитер"]),
    ("найди чёрное", {"shelf": "things", "query": "чёрные"}, ["Ботинки"], ["Свитер"]),
    ("есть что-то от Тучки?", {"shelf": "things", "query": "Тучка"}, ["Крем для рук"], ["Свитер"]),
    ("найди шерстяное", {"query": "шерстяное"}, ["Свитер"], ["Ботинки"]),
    ("перечисли косметику", {"shelf": "things", "query": "косметика"}, ["Крем для рук"], ["Ботинки"]),
    ("что из обуви в горошек?", {"shelf": "things", "query": "обувь горошек"}, ["Не подошло: «горошек»", "Ботинки"], ["Свитер"]),
    ("а одежда в архиве?", {"shelf": "things", "query": "одежда"}, ["Старый плащ"], ["Свитер"])])
async def test_the_wardrobe_by_state_and_kind(wardrobe, words, args, inside, outside):
    asked(words)
    out = await opened("atelier", **args)
    assert all(x in out for x in inside), out
    assert not any(x in out for x in outside), out


async def test_a_long_wishlist_says_how_much_is_shown(wardrobe):
    wardrobe.find_things.return_value = [_thing(n, f"Очень длинное название желанной вещи из вымышленного магазина номер {n}", "care", "wishlist")
                                         for n in range(84)]
    asked("покажи желания")
    out = await opened("atelier", shelf="wishlist")
    assert "всего 84" in out, out[:200]
    assert "из 84, это не всё" in out, f"{len(out)} {out[-200:]}"
    assert len(out) <= 4000


async def test_only_shelves_that_open_are_offered(wardrobe):
    asked("покажи полки ателье")
    out = await opened("atelier")
    assert "открываются: вещи 3, вишлист 32" in out and "не открываются" in out and "образы 4" in out


async def test_a_silent_atelier_is_not_an_empty_one(wardrobe):
    wardrobe.find_things.side_effect = AtelierUnavailable()
    asked("покажи желания")
    assert await opened("atelier", shelf="wishlist") == look.FAILED


# ── booking ──────────────────────────────────────────────────────────────────

@pytest.fixture
def booked():
    def add(start: datetime, status: str):
        with get_engine().begin() as c:
            c.execute(sa.text("INSERT INTO booking (user_id, context, start_at, end_at, status, token) "
                              "VALUES (:u, 'friends', :s, :e, :st, md5(random()::text))"),
                      {"u": U, "s": start, "e": start + timedelta(hours=1), "st": status})

    def clean():
        with get_engine().begin() as c:
            c.execute(sa.text("DELETE FROM booking WHERE user_id = :u"), {"u": U})

    clean()
    add(datetime(2026, 3, 10, 18, 0, tzinfo=MSK), "completed")
    add(datetime(2026, 3, 11, 12, 0, tzinfo=MSK), "cancelled_by_owner")
    add(datetime(2026, 3, 13, 19, 0, tzinfo=MSK), "confirmed")
    add(datetime(2026, 3, 20, 19, 0, tzinfo=MSK), "pending")
    yield
    clean()


async def test_the_week_holds_what_has_passed(booked):
    asked("кто у меня записан на неделе?")
    out = await opened("booking", query="на этой неделе")
    assert "10.03 вт 18:00–19:00, уже было" in out and "13.03 пт 19:00–20:00, впереди" in out
    assert "отменённых за эти дни: 1" in out and "20.03" not in out and "11.03" not in out


async def test_without_days_only_what_is_ahead(booked):
    asked("кто ко мне записан?")
    out = await opened("booking")
    assert "13.03" in out and "20.03" in out and "ждёт подтверждения" in out and "10.03" not in out


# ── her allergies ────────────────────────────────────────────────────────────

async def test_allergies_come_first_and_as_a_list(monkeypatch):
    async def found(user_id, name, args, *, cap):
        return '["она (Кай): не ест варёный лук", "она (Кай): аллергия на клубнику"]'

    monkeypatch.setattr(look, "run", found)
    said = (await brain._own_limits(U))["input"]["text"]
    assert said == "Аллергии:\n• аллергия на клубнику\n\nНе ешь и не любишь:\n• не ест варёный лук"


def test_a_cherry_colour_is_not_the_wishlist():
    from core.atelier_map import _state
    assert _state("things", "найди вишнёвый шарф") == "owned" and _state("вишлист", "") == "wishlist"


@pytest.mark.parametrize("text,asks", [
    ("что мне можно приготовить на ужин?", True), ("Что приготовить на ужин?", True), ("а какие у меня дела завтра?", True),
    ("что мне надо сделать сегодня?", True), ("что мне приготовить на ужин", True), ("где зонт? и сколько у меня ламп?", True),
    ("у меня есть зонт?", True),
    ("надо купить зонт?", False), ("завтра в 15 стоматолог. что приготовить на ужин?", False),
    ("запиши: что приготовить на ужин?", False), ("напомни завтра спросить, где зонт?", False),
    ("что если сделать лампу из банки?", False), ("что купить: зонт, лампа", False), ("когда буду в центре, забрать зонт", False),
    ("что мне сказали: пить воду", False), ("забрать зонт завтра", False), ("", False)])
def test_what_is_only_a_question(text, asks):
    from nexus.agent import brain
    assert brain.only_asks(text) is asks


async def test_a_question_never_becomes_a_record(monkeypatch):
    from nexus.agent import brain, tools
    from tests.test_agent_brain import U as BU, Model, offered, thought, use
    model = Model(monkeypatch, [use("add_task", title="Что приготовить на ужин")])
    got = await brain.plan(BU, thought("что мне можно приготовить на ужин?"))
    assert not set(tools.ADD) & set(offered(model.requests[0])) and got["actions"] == []
    model = Model(monkeypatch, [use("add_task", title="Забрать зонт")])
    got = await brain.plan(BU, thought("завтра забрать зонт. что приготовить на ужин?"))
    assert set(tools.ADD) <= set(offered(model.requests[0])) and [a["tool"] for a in got["actions"]] == ["add_task"]


async def test_the_wishlist_is_open_before_the_first_call(monkeypatch, wardrobe):
    from nexus.agent import brain
    from tests.test_agent_brain import U as BU, Model, thought, use
    model = Model(monkeypatch, [use("answer", text="вот")])
    got = await brain.plan(BU, thought("что у меня из одежды в вишлисте?"))
    said = model.requests[0]["messages"][0]["content"]
    assert "Вишлист: всего" in said and "из них" in said and got["calls"] == 1
    assert {"place": "atelier", "shelf": "wishlist", "query": "одежды"} in [c["input"] for c in got["looked"]]
    await brain.plan(BU, thought("что купить из еды?"))
    assert "Вишлист" not in model.requests[1]["messages"][0]["content"]


@pytest.mark.parametrize("text,yes", [("что мне можно приготовить на ужин", True), ("что бы поесть?", True),
                                      ("что приготовить для гостей?", False), ("чем покормить кота на ужин?", False),
                                      ("что мне нельзя есть на завтрак?", False), ("где зонт?", False)])
def test_when_she_asks_for_dishes(text, yes):
    from nexus.agent import brain
    assert brain.wants_dishes(text) is yes


async def test_a_dinner_is_answered_with_dishes_and_not_with_her_own_bans(monkeypatch):
    from nexus.agent import brain
    from tests.test_agent_brain import U as BU, Model, thought, use
    bad = "Ограничения (из limits):\n- Не ест тыкву."
    model = Model(monkeypatch, [use("answer", text=bad)], [use("answer", "t2", text="Рис с курицей или омлет.")])
    got = await brain.plan(BU, thought("что мне можно приготовить на ужин"))
    said = model.requests[0]["messages"][0]["content"]
    assert brain.DISHES in said and brain.HOW_TO_ANSWER in said and "food_tastes" not in said.split("Уже открыто")[0]
    assert [a["input"]["text"] for a in got["actions"]] == ["Рис с курицей или омлет."] and got["calls"] == 2


async def test_an_answer_that_retells_twice_is_still_given(monkeypatch):
    from nexus.agent import brain
    from tests.test_agent_brain import U as BU, Model, thought, use
    Model(monkeypatch, [use("answer", text="Кай не ест тыкву.")])
    got = await brain.plan(BU, thought("что мне можно приготовить на ужин"))
    assert [a["tool"] for a in got["actions"]] == ["answer"] and got["status"] == "planned" and got["calls"] == 2


def test_what_is_a_retelling():
    from nexus.agent import brain
    assert brain.retells("Она не ест тыкву, поэтому рис.", []) and brain.retells("Список:\n- Не ест: тыкву", [])
    for fine in ("Рис с курицей. Тыквы нет, её ты не ешь.", "Из покупок: зонт", "Фильм Talk Radio в заметках"):
        assert not brain.retells(fine, [])
    assert not brain.retells("Тучка не ест рыбу", [])
    assert not brain.retells("- Не ест рыбу", [{"tool": "look", "input": {"place": "cats", "about": "Тучка"}}])
