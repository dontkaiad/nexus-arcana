"""A fact the agent writes against what Memory already holds: the owner sees what was changed and is asked about the similar.
The database and the write path are real; the verdict of the model that compares two facts is given. Every word is invented."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from core import memory_rag, memory_repeats
from tests._people_helpers import insert_person
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _message, _sql, world  # noqa: F401 — the fixture

OLD = "любит чай"


@pytest.fixture
def memory(world, monkeypatch):  # noqa: F811
    def clean():
        for table in ("memory_proposals", "memories", "people"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()
    insert_person(U, "Кай", is_self=True, status="confirmed")
    vector = [1.0] + [0.0] * 1023
    monkeypatch.setattr(memory_repeats, "_embed", lambda texts, **k: [vector for _ in texts])
    monkeypatch.setattr(memory_rag, "_embed", lambda texts, **k: [vector for _ in texts])

    async def say(new, verdict=None, **more):
        async def compare(system, user):
            old = _sql("SELECT id FROM memories WHERE user_id = :u AND fact_text = :f", u=U, f=OLD)[0].id
            return json.dumps([{"n": 1, "verdict": verdict, "id": old, **more}])

        monkeypatch.setattr(memory_repeats, "ask_model", compare if verdict else AsyncMock(return_value="[]"))
        Model(monkeypatch, [use("remember", about="я", fact=new)])
        before = len(world.texts())
        await world.say(new)
        return world.texts()[before:]

    yield say
    clean()


def _now():
    return {r.fact_text for r in _sql("SELECT fact_text FROM memories WHERE user_id = :u AND is_current AND NOT is_archived", u=U)}


async def test_a_changed_fact_says_what_it_was_and_goes_back(world, memory):  # noqa: F811
    await memory(OLD)
    said = await memory("разлюбила чай", "changed")
    assert len(said) == 1 and f"было (ушло в историю): {OLD}" in said[0] and _now() == {"разлюбила чай"}
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _now() == {OLD}


async def test_a_detail_says_what_it_was_added_to(world, memory):  # noqa: F811
    await memory(OLD)
    said = await memory("любит чай зелёный", "detail", merged="любит чай зелёный")
    assert len(said) == 1 and f"дописал к тому, что уже было: {OLD}" in said[0] and _now() == {"любит чай зелёный"}


async def test_the_same_fact_is_said_to_be_there(world, memory):  # noqa: F811
    await memory(OLD)
    assert "это уже было" in (await memory(OLD))[0] and _now() == {OLD}


async def _asked(world, memory):  # noqa: F811
    """The model's merged text invents a word, so code does not merge: she is asked."""
    await memory(OLD)
    said = await memory("любит чай с лимоном", "detail", merged="любит чай с лимоном по утрам")
    assert len(said) == 2 and "Объединить?" in said[1] and OLD in said[1] and _now() == {OLD, "любит чай с лимоном"}
    return world.buttons()


async def test_a_similar_fact_is_asked_about(world, memory):  # noqa: F811
    assert set(await _asked(world, memory)) == {"🔗 Объединить", "Оставить отдельно"}


async def test_after_a_merge_the_undo_does_not_claim_more_than_it_did(world, memory):  # noqa: F811
    from core import mcp_memory, memory_write
    await _asked(world, memory)
    proposal = _sql("SELECT id FROM memory_proposals WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    assert await memory_write.answer(U, proposal, "merge") == "done"
    write = _sql("SELECT id FROM mcp_memory_writes WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    assert (await mcp_memory.undo_write(U, write))["outcome"] == "changed_since"


# ── whom a fact is about, and what never goes to Memory ──────────────────────

@pytest.fixture
def people(world, memory, monkeypatch):  # noqa: F811
    """One friend, two namesakes and a cat."""
    from core import memory_clash
    from core.repos import pg_cats_repo, pg_people_repo

    def clean():
        for table in ("notes", "tasks", "cats"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()
    monkeypatch.setattr(memory_clash, "ask_model", AsyncMock(return_value="[]"))
    pg_people_repo.create(U, "Вымышляна", [], status="confirmed")
    for who in ("первая", "вторая"):
        pg_people_repo.create(U, "Выдуманна", [], status="confirmed", about=who)
    pg_cats_repo.create(U, "Тучка")

    async def say(words, *calls):
        model = Model(monkeypatch, [use("remember", f"t{i}", about=a, fact=f) for i, (a, f) in enumerate(calls)])
        before = len(world.texts())
        await world.say(words)
        return world.texts()[before:], model

    yield say
    clean()


def _facts():
    return [tuple(r) for r in _sql(
        "SELECT m.fact_text, p.about, p.name, c.name FROM memories m LEFT JOIN people p ON p.id = m.person_id "
        "LEFT JOIN cats c ON c.id = m.cat_id WHERE m.user_id = :u AND m.is_current AND NOT m.is_archived ORDER BY m.id", u=U)]


def _notes():
    return [r.title for r in _sql("SELECT title FROM notes WHERE user_id = :u AND NOT is_archived ORDER BY id", u=U)]


@pytest.mark.parametrize("about, row", [("я", (None, "Кай", None)), ("Вымышляна", (None, "Вымышляна", None)),
                                        ("Тучка", (None, None, "Тучка"))])
async def test_a_fact_goes_to_whom_it_is_about_once_and_goes_back(world, people, about, row):  # noqa: F811
    await people(f"{about}: выдуманная привычка", (about, "боится выдуманного"))
    assert _facts() == [("боится выдуманного", *row)] and _notes() == []
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _facts() == []


async def test_of_namesakes_she_is_asked_and_the_button_writes_to_that_card(world, people):  # noqa: F811
    said, model = await people("Выдуманна любит мяту", ("Выдуманна", "любит мяту"))
    assert "О ком это" in said[0] and _facts() == [] and _notes() == []
    buttons = world.buttons()
    assert {"Выдуманна · первая", "Выдуманна · вторая", "Записать заметкой"} <= set(buttons)
    await world.press(buttons["Выдуманна · вторая"])
    assert _facts() == [("любит мяту", "вторая", "Выдуманна", None)] and _notes() == [] and len(model.requests) == 1
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _facts() == []


async def test_of_namesakes_a_note_keeps_the_name(world, people):  # noqa: F811
    await people("Выдуманна любит мяту", ("Выдуманна", "любит мяту"))
    await world.press(world.buttons()["Записать заметкой"])
    assert _notes() == ["Выдуманна: любит мяту"] and _facts() == []
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _notes() == []


def _cards():
    return [r.name for r in _sql("SELECT name FROM people WHERE user_id = :u AND status <> 'rejected' AND NOT is_self "
                                 "ORDER BY id", u=U)]


async def test_an_unknown_name_is_asked_about_and_nothing_is_made_without_her(world, people):  # noqa: F811
    from nexus.repos import agent_repo
    said, _ = await people("Незнакомыч любит шахматы", ("Незнакомыч", "любит шахматы"))
    assert "Создать карточку?" in said[0] and {"Создать карточку", "Записать заметкой"} <= set(world.buttons())
    assert "Незнакомыч" not in _cards() and _facts() == [] and _notes() == []
    assert await agent_repo.unsorted(U) == ["Незнакомыч любит шахматы"]          # unanswered: the words are in the pile


async def test_the_button_makes_the_card_and_the_fact_and_the_undo_takes_both(world, people):  # noqa: F811
    _, model = await people("Незнакомыч любит шахматы и туман", ("Незнакомыч", "любит шахматы"), ("Незнакомыч", "любит туман"))
    await world.press(world.buttons()["Создать карточку"])
    assert _cards().count("Незнакомыч") == 1 and len([r for r in model.requests if r.get("tools")]) == 1   # no new plan
    assert [(f[0], f[2]) for f in _facts()] == [("любит шахматы", "Незнакомыч"), ("любит туман", "Незнакомыч")]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _facts() == [] and "Незнакомыч" not in _cards()


async def test_a_card_with_something_else_on_it_stays(world, people):  # noqa: F811
    from core import mcp_memory
    from core.memory_map import scope
    await people("Незнакомыч любит шахматы", ("Незнакомыч", "любит шахматы"))
    await world.press(world.buttons()["Создать карточку"])
    under = world.buttons()["↩️ Вернуть"]
    await mcp_memory.remember(U, fact="коллекционирует значки", about="Незнакомыч", scope=scope())
    await world.press(under)
    assert "Незнакомыч" in _cards() and [f[0] for f in _facts()] == ["коллекционирует значки"]
    assert "уже есть другое" in world.texts()[-1]


async def test_a_note_instead_of_a_card_keeps_the_name(world, people):  # noqa: F811
    await people("Незнакомыч любит шахматы", ("Незнакомыч", "любит шахматы"))
    await world.press(world.buttons()["Записать заметкой"])
    assert _notes() == ["Незнакомыч: любит шахматы"] and "Незнакомыч" not in _cards()


@pytest.mark.parametrize("asked", ["Вымышлянна", "Вымышляна Придуманная"])
async def test_a_close_name_is_the_first_button_and_takes_the_fact(world, people, asked):  # noqa: F811
    await people(f"{asked} любит шахматы", (asked, "любит шахматы"))
    assert list(world.buttons())[:2] == ["Вымышляна", "Создать карточку"]
    await world.press(world.buttons()["Вымышляна"])
    assert [(f[0], f[2]) for f in _facts()] == [("любит шахматы", "Вымышляна")] and _cards().count("Вымышляна") == 1


async def test_two_facts_of_one_message_both_go_back(world, people):  # noqa: F811
    await people("люблю туман и не люблю гвозди", ("я", "любит туман"), ("я", "не любит гвозди"))
    assert [f[0] for f in _facts()] == ["любит туман", "не любит гвозди"]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _facts() == []


async def test_an_allergy_is_kept_as_an_allergy_and_goes_back(world, people):  # noqa: F811
    await people("у меня аллергия на выдуманный орех", ("я", "аллергия на выдуманный орех"))
    got = _sql("SELECT s.code FROM memories m JOIN memory_sections s ON s.id = m.section_id WHERE m.user_id = :u", u=U)
    assert [r.code for r in got] == ["allergies"]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _facts() == []


async def test_a_repeat_writes_nothing_and_its_undo_keeps_the_fact(world, people):  # noqa: F811
    await people("люблю росу", ("я", "любит росу"))
    said, _ = await people("люблю росу", ("я", "любит росу"))
    assert "это уже было" in said[0] and len(_facts()) == 1
    await world.press(world.buttons()["↩️ Вернуть"])
    assert len(_facts()) == 1


@pytest.mark.parametrize("words", ["пароль от вайфая: Zaq12wsxQ", "запомни пин карты 4821"])
async def test_a_password_reaches_no_model_and_no_table(world, people, words):  # noqa: F811
    said, model = await people(words, ("я", words))
    assert model.requests == [] and world.old == [] and "менеджер паролей" in said[0]
    assert words.split()[-1] not in said[0]
    assert _facts() == [] and _notes() == []
    assert words not in [r.text for r in _sql("SELECT text FROM inbox_thoughts WHERE user_id = :u", u=U)]


async def test_the_other_messages_beside_a_password_are_still_read(world, people, monkeypatch):  # noqa: F811
    model = Model(monkeypatch, [use("remember", about="я", fact="любит туман")])
    from nexus.agent import live
    from nexus.handlers import inbox
    for n, words in enumerate(["люблю туман", "запомни пин карты 4821"]):
        msg = _message(world.bot, words, message_id=800 + n, from_bot=False)
        inbox.take(msg, U, "text", words)
        assert await live.take(msg, words, U)
    await inbox.drain()
    await live.drain()
    assert "4821" not in json.dumps(model.requests, ensure_ascii=False, default=str) and [f[0] for f in _facts()] == ["любит туман"]


async def test_forwarded_words_are_never_offered_to_memory(world, people, monkeypatch):  # noqa: F811
    from datetime import datetime, timezone

    from aiogram.types import MessageOriginHiddenUser

    from nexus.agent import live
    from nexus.handlers import inbox
    words = "я обожаю кабачки, запиши"
    model = Model(monkeypatch, [use("add_note", text=words, to="notes")])
    origin = MessageOriginHiddenUser(date=datetime.now(timezone.utc), sender_user_name="кто-то")
    msg = _message(world.bot, words, from_bot=False).model_copy(update={"forward_origin": origin}).as_(world.bot)
    inbox.take(msg, U, "text", words)
    assert await live.take(msg, words, U)
    await inbox.drain()
    await live.drain()
    assert "remember" not in [t["name"] for t in model.requests[0]["tools"]] and _facts() == []


# ── the model respells a name ────────────────────────────────────────────────

@pytest.fixture
def plush(people):
    from core.repos import pg_people_repo
    return pg_people_repo.create(U, "Плюхзя 🌵", ["плюш"], status="confirmed")


async def test_a_name_the_model_respelled_goes_to_the_card_she_named(world, people, plush):  # noqa: F811
    said, _ = await people("запомни что у плюша зелёный зонт", ("Плёш", "у Плюша зелёный зонт"))
    assert [f[2] for f in _facts()] == ["Плюхзя 🌵"] and "Создать карточку" not in said[0]


async def test_a_respelled_name_never_picks_between_two_or_a_far_word(world, people, plush):  # noqa: F811
    from nexus.agent import act
    assert act._as_she_said(U, "Выдуменна", "выдуманна любит мяту") == "Выдуменна"          # two namesakes: she is asked
    assert act._as_she_said(U, "Незнакомыч", "у незнакомыча есть плюш") == "Незнакомыч"      # her word is there as it is
    assert act._as_she_said(U, "Гриша", "у него и плюша зонт") == "Гриша"
    assert act._as_she_said(U, "я", "плюш и я") == "я"


async def test_a_close_other_name_is_offered(world, people, plush):  # noqa: F811
    await people("плющ любит дождь", ("Плющ", "любит дождь"))
    assert "Плюхзя 🌵" in world.buttons() and _facts() == []


async def test_a_name_typed_under_the_question_works_as_its_button(world, people, plush, monkeypatch):  # noqa: F811
    from nexus.agent import live
    await people("Незнакомыч любит дождь", ("Незнакомыч", "любит дождь"))
    model = Model(monkeypatch, [])
    thought = _sql("SELECT id FROM inbox_thoughts WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    await live.answer(_message(world.bot, "это плюш", from_bot=False), U, thought, "это плюш")
    assert [f[:1] + f[2:3] for f in _facts()] == [("любит дождь", "Плюхзя 🌵")] and model.requests == []
    assert _sql("SELECT count(*) FROM agent_rules WHERE user_id = :u", u=U)[0][0] == 0
