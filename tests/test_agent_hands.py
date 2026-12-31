"""The agent at work (#552, step C2): what it writes, says and takes back. Messages and buttons are real aiogram objects,
the database is real, the model answers are recorded: no network. Every word here is invented."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import AsyncMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User
from sqlalchemy import text

from core import deeds, llm_budget
from core.db import get_engine
from core import manner
from nexus.agent import act, brain, live
from nexus.handlers import agent_ui, inbox
from nexus.repos import agent_repo, pg_agent_repo
from nexus.repos.pg_notes_repo import PgNotesRepo
from tests.test_agent_brain import Model, use

U, TG, BOT = "agent-hands-owner", 5531, 999
_ids = count(1000)


class FakeBot:
    id = BOT

    def __init__(self):
        self.sent = []

    async def __call__(self, method, request_timeout=None):
        self.sent.append(method)
        got = _message(self, getattr(method, "text", None) or "", message_id=next(_ids))
        if getattr(method, "text", None):
            self.last_id = got.message_id
        return got


def _message(bot, words, *, message_id=None, from_bot=True, reply_to=None) -> Message:
    return Message(message_id=message_id or next(_ids), date=datetime.now(timezone.utc), chat=Chat(id=TG, type="private"),
                   from_user=User(id=BOT if from_bot else TG, is_bot=from_bot, first_name="x"), text=words,
                   reply_to_message=reply_to).as_(bot)


def _sql(query, **params):
    with get_engine().begin() as c:
        got = c.execute(text(query), params)
        return got.all() if got.returns_rows else []


def _clean():
    for table in ("agent_writes", "agent_rules", "inbox_thought_parts", "inbox_thoughts", "notes", "tasks", "nexus_lists",
                  "nexus_lists_mcp_writes"):
        _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)


def _replies(planned, parsed):
    """The answers of the model below the wrapper: the plan of the agent, then the parser of purchases."""
    from anthropic.types import Message as Reply
    base = {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "usage": {"input_tokens": 10, "output_tokens": 5}}
    return [Reply.model_validate({**base, "content": planned, "stop_reason": "tool_use"}),
            Reply.model_validate({**base, "content": [{"type": "text", "text": parsed}], "stop_reason": "end_turn"})]


class World:
    def __init__(self):
        self.bot, self.old, self.reactions = FakeBot(), [], []

    def texts(self):
        return [m.text for m in self.bot.sent if getattr(m, "text", None)]

    def buttons(self):
        markup = next(m.reply_markup for m in reversed(self.bot.sent) if getattr(m, "reply_markup", None))
        return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}

    async def say(self, words, *, reply_to=None) -> bool:
        msg = _message(self.bot, words, from_bot=False, reply_to=reply_to)
        inbox.take(msg, U, "text", words)
        taken = await live.take(msg, words, U)
        await inbox.drain()
        await live.drain()
        return taken

    async def press(self, data):
        under = next((m.reply_markup for m in reversed(self.bot.sent) if getattr(m, "reply_markup", None)
                      and any(b.callback_data == data for row in m.reply_markup.inline_keyboard for b in row)), None)
        shown = _message(self.bot, "под кнопкой").model_copy(update={"reply_markup": under}).as_(self.bot)
        call = CallbackQuery(id="1", from_user=User(id=TG, is_bot=False, first_name="x"), chat_instance="c",
                             message=shown, data=data).as_(self.bot)
        await agent_ui.on_button(call, user_id=U)


@pytest.fixture
def world(monkeypatch):
    _clean()
    w = World()
    monkeypatch.setenv("NEXUS_INBOX", "1")
    monkeypatch.setenv("AGENT_KINDS", ",".join(live.KINDS))
    monkeypatch.setattr(live, "WAIT", 0.05)
    monkeypatch.setattr(live, "ASKED_WAIT", live.WAIT)
    monkeypatch.setattr(manner, "_records", {"nexus": 0, "arcana": 0})     # a remark under every third record: from zero in each test
    monkeypatch.setattr(llm_budget, "agent_may_run", lambda: True)
    monkeypatch.setattr(act, "_haiku_task_category", AsyncMock(return_value="💳 Прочее"))
    w.tags = AsyncMock(return_value=["🧠 Мысль"])                   # the small call for the tags of a note
    monkeypatch.setattr(act, "pick_tags", w.tags)
    monkeypatch.setattr(deeds.ports, "jobs", None)
    monkeypatch.setattr("core.list_manager.search_memory_categories", AsyncMock(return_value={}))
    w.categories = AsyncMock(return_value=[])                     # the small call for the category of new purchases
    monkeypatch.setattr(act, "parse_buy_text", w.categories, raising=False)

    async def old(msg, words, user_id):
        w.old.append(words)

    async def react(msg, emoji):
        w.reactions.append((emoji, len(_sql("SELECT 1 FROM agent_writes WHERE user_id = :u", u=U))))

    monkeypatch.setattr(live, "_old_path", old)
    monkeypatch.setattr("nexus.handlers.utils.react", react)
    yield w
    _clean()


async def test_without_kinds_the_agent_takes_nothing(world, monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", "")
    assert await world.say("купить свечи") is False and not world.bot.sent


async def test_at_the_money_ceiling_the_agent_stands_and_the_words_stay(world, monkeypatch):
    monkeypatch.setattr(llm_budget, "agent_may_run", lambda: False)
    assert await world.say("купить свечи") is False
    assert _sql("SELECT text FROM inbox_thoughts WHERE user_id = :u", u=U) == [("купить свечи",)]


async def test_a_task_is_written_then_said_then_taken_back(world, monkeypatch):
    model = Model(monkeypatch, [use("add_task", title="Забрать посылку", when_words="завтра в 14", remind_words="")])
    assert await world.say("завтра в 14 забрать посылку")
    assert len(model.requests) == 1 and world.old == []
    title, status, deadline = _sql("SELECT t.title, s.code, t.deadline FROM tasks t JOIN task_status s ON s.id = t.status_id "
                                   "WHERE t.user_id = :u", u=U)[0]
    assert (title, status) == ("Забрать посылку", "Not started") and deadline is not None
    assert world.texts()[0].startswith("<b>Забрать посылку</b>\n") and "14:00" in world.texts()[0]
    assert world.reactions[-1] == ("✍️", 1)                       # the reaction of «done» comes after the record
    thought = _sql("SELECT id FROM inbox_thoughts WHERE user_id = :u", u=U)[0].id
    assert _sql("SELECT thought_id, kind FROM agent_writes WHERE user_id = :u", u=U) == [(thought, "task")]

    await world.press(world.buttons()["↩️ Вернуть"])
    assert _sql("SELECT s.code FROM tasks t JOIN task_status s ON s.id = t.status_id WHERE t.user_id = :u", u=U) == [("Archived",)]
    await world.press(f"ag:u:{thought}")                          # a second press takes back nothing more
    assert _sql("SELECT count(*) FROM agent_writes WHERE user_id = :u AND undone_at IS NOT NULL", u=U) == [(1,)]


async def test_a_list_and_a_note_in_one_thought_keep_the_words_as_sent(world, monkeypatch):
    words = "купить свечи и спички, а ещё мысль про окно у Тучки"
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}, {"name": "спички"}]),
                        use("add_note", "t2", text="Окно у Тучки", to="notes")])
    await world.say(words)
    assert {r.name for r in _sql("SELECT name FROM nexus_lists WHERE user_id = :u", u=U)} == {"свечи", "спички"}
    assert _sql("SELECT title, body FROM notes WHERE user_id = :u", u=U) == [("Окно у Тучки", words)]
    assert _sql("SELECT text FROM inbox_thought_parts WHERE user_id = :u", u=U) == [(words,)]
    assert len(world.texts()) == 1 and len(world.texts()[0].split("\n\n")) == 2       # a card per record, one reply


@pytest.mark.parametrize("on,plan", [
    ("notes", [use("add_task", title="Позвонить", when_words="", remind_words="")]),
    ("notes,tasks", [use("add_note", text="мысль", to="notes"), use("leave_to_old", "t2")]),
])
async def test_what_is_not_switched_on_goes_the_old_way_whole(world, monkeypatch, on, plan):
    monkeypatch.setenv("AGENT_KINDS", on)
    Model(monkeypatch, plan)
    await world.say("позвонить и потратила на такси")
    assert world.old == ["позвонить и потратила на такси"] and not world.bot.sent
    assert not _sql("SELECT 1 FROM tasks WHERE user_id = :u", u=U) and not _sql("SELECT 1 FROM notes WHERE user_id = :u", u=U)


@pytest.mark.parametrize("words,kept", [("ночник приложение для полки у Тучки", True), ("привет, ночник для полки у Тучки", True)])
async def test_the_old_way_did_not_understand_the_agent_did_a_note_instead_of_a_question(world, monkeypatch, words, kept):
    """Notes are off, so the plan goes the old way; «Не понял, что сделать?» is asked only when the agent does not know either."""
    monkeypatch.setenv("AGENT_KINDS", "tasks,lists,links")
    Model(monkeypatch, [use("add_note", text="Ночник для полки", to="notes")])
    asked = []

    async def old(msg, _text, _user):
        asked.append(await live.instead_of_question(msg))

    monkeypatch.setattr(live, "_old_path", old)
    await world.say(words)
    assert asked == [kept] and live._spare == {}
    assert _sql("SELECT title, body FROM notes WHERE user_id = :u", u=U) == ([("Ночник для полки", words)] if kept else [])
    if kept:
        assert len(world.texts()) == 1 and "↩️ Вернуть" in world.buttons()
        await world.press(world.buttons()["↩️ Вернуть"])
        assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(True,)]


@pytest.mark.parametrize("words", ["спасибо, ты молодец", "ахаха ну и день"])
async def test_small_talk_gets_a_word_back_and_no_question(world, monkeypatch, words):
    """#647, #658: not even «Что сделать?»: no model, no old way, no note; one of his own lines."""
    monkeypatch.setenv("AGENT_KINDS", "tasks,lists,links")
    model = Model(monkeypatch, [use("add_note", text=words, to="notes")])
    await world.say(words)
    lines = manner.LINES["nexus"]
    assert model.requests == [] and world.old == []
    assert len(world.texts()) == 1 and world.texts()[0] in lines["thanks"] + lines["laugh"]
    assert _sql("SELECT 1 FROM notes WHERE user_id = :u", u=U) == []


async def test_a_nod_gets_a_reaction_only(world, monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", "tasks,lists,links")
    model = Model(monkeypatch, [use("add_note", text="ок", to="notes")])
    await world.say("ок")
    assert model.requests == [] and world.old == [] and not world.texts()


async def test_the_old_way_took_it_no_second_record(world, monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", "tasks")
    Model(monkeypatch, [use("add_note", text="Ночник", to="notes")])
    await world.say("ночник для полки")
    assert world.old == ["ночник для полки"] and live._spare == {}
    assert _sql("SELECT 1 FROM notes WHERE user_id = :u", u=U) == []


async def test_one_question_answered_by_a_button_makes_a_rule(world, monkeypatch):
    model = Model(monkeypatch, [use("ask", question="Это дело или мысль?", options=["Дело", "Мысль"])],
                  [use("add_note", text="Окно", to="notes")])
    await world.say("окно у Тучки")
    assert _sql("SELECT 1 FROM notes WHERE user_id = :u", u=U) == []
    data = world.buttons()["Мысль"]
    await world.press(data)
    assert _sql("SELECT title FROM notes WHERE user_id = :u", u=U) == [("Окно",)]
    assert [r["text"] for r in pg_agent_repo.list_rules(U)] == ["«окно у Тучки» → Мысль"]
    assert "ask" not in {t["name"] for t in model.requests[1]["tools"]}
    said = [type(m).__name__ for m in world.bot.sent if type(m).__name__ in ("SendMessage", "EditMessageText")]
    assert said == ["SendMessage", "EditMessageText"]          # the answer takes the place of the question
    await world.press(data)                                       # a second press is not paid and writes nothing
    assert len(model.requests) == 2 and len(_sql("SELECT 1 FROM notes WHERE user_id = :u", u=U)) == 1


async def test_the_question_is_answered_in_words_too(world, monkeypatch):
    Model(monkeypatch, [use("ask", question="Что это?", options=["Дело", "Мысль"])], [use("add_note", text="Окно", to="notes")])
    await world.say("окно")
    asked = int(_sql("SELECT result->>'question_message' AS m FROM inbox_thoughts WHERE user_id = :u", u=U)[0].m)
    assert await world.say("просто запиши", reply_to=_message(world.bot, "вопрос", message_id=asked))
    assert _sql("SELECT title FROM notes WHERE user_id = :u", u=U) == [("Окно",)]


async def test_not_there_moves_the_words_without_a_model(world, monkeypatch):
    model = Model(monkeypatch, [use("add_note", text="свечи", to="notes")])
    await world.say("свечи")
    await world.press(world.buttons()["✏️ Изменить"])
    await world.press(world.buttons()["📂 Переложить"])
    await world.press(world.buttons()["Купить"])
    assert len(model.requests) == 1 and world.categories.await_count == 1
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(True,)]
    assert _sql("SELECT name FROM nexus_lists WHERE user_id = :u", u=U) == [("свечи",)]
    assert pg_agent_repo.list_rules(U)[0]["text"] == "«свечи» → Купить"


async def test_undo_leaves_a_note_she_changed_after_the_agent(world, monkeypatch):
    Model(monkeypatch, [use("add_note", text="окно", to="notes")])
    await world.say("окно")
    (note_id,), = _sql("SELECT id FROM notes WHERE user_id = :u", u=U)
    (thought,), = _sql("SELECT thought_id FROM agent_writes WHERE user_id = :u", u=U)
    await PgNotesRepo().update_tags(str(note_id), [], U)

    done, stayed = await act.undo(U, thought)

    assert done == [] and stayed == ["окно: ты уже меняла сама"]
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(False,)]
    assert _sql("SELECT undone_at FROM agent_writes WHERE user_id = :u", u=U) == [(None,)]


async def test_practice_is_kept_as_a_note_for_arcana(world, monkeypatch):
    Model(monkeypatch, [use("add_note", text="Ритуал на новолуние", to="arcana")])
    await world.say("ритуал на новолуние")
    assert "для Арканы" in world.texts()[0] and not _sql("SELECT 1 FROM tasks WHERE user_id = :u", u=U)


async def test_a_failure_is_said_with_her_words(world, monkeypatch):
    monkeypatch.setattr(brain, "plan", AsyncMock(side_effect=RuntimeError("boom")))
    await world.say("купить свечи")
    assert "купить свечи" in world.texts()[0] and "boom" not in world.texts()[0]
    assert agent_repo and pg_agent_repo.unsorted(U) == ["купить свечи"]


async def test_a_write_that_failed_is_named(world, monkeypatch):
    monkeypatch.setattr(act.mcp_lists, "add_shopping", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])
    await world.say("купить свечи")
    assert world.texts() == ["Не записал: свечи"]


async def test_a_link_sent_again_and_a_closed_page_cost_nothing(world, monkeypatch):
    async def closed(url):
        from core.link_preview import Preview, link_key
        return Preview(url=url, key=link_key(url), site="shop.example", reason="closed")

    monkeypatch.setattr("core.link_preview.preview", closed)
    model = Model(monkeypatch)
    await world.say("https://shop.example/thing")
    assert _sql("SELECT title FROM notes WHERE user_id = :u", u=U) == [("ссылка с shop.example",)]
    assert "открыть не смог" in world.texts()[0] and "Купить" in world.buttons()
    await world.say("https://shop.example/thing")
    assert world.texts()[-1].startswith("Уже есть") and model.requests == []


async def test_the_answer_about_a_closed_page_moves_the_note_without_a_model(world, monkeypatch):
    async def closed(url):
        from core.link_preview import Preview, link_key
        return Preview(url=url, key=link_key(url), site="shop.example", reason="closed")

    monkeypatch.setattr("core.link_preview.preview", closed)
    model = Model(monkeypatch)
    await world.say("https://shop.example/other")
    await world.press(world.buttons()["Купить"])
    assert model.requests == []
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(True,)]
    assert _sql("SELECT name FROM nexus_lists WHERE user_id = :u", u=U) == [("по ссылке с shop.example",)]
    assert [r["text"] for r in pg_agent_repo.list_rules(U)] == ["ссылки с shop.example → Купить"]


async def test_nothing_written_means_no_buttons_and_no_done(world, monkeypatch):
    _sql("INSERT INTO nexus_lists (user_id, list_type, status, name, category) VALUES (:u, 'покупки', 'not_started', 'свечи', '')", u=U)
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])
    await world.say("купить свечи")
    assert world.texts() == ["<b>свечи</b>\nуже есть"] and world.bot.sent[-1].reply_markup is None
    assert world.reactions == [("👀", 0)] or all(e != "✍️" for e, _n in world.reactions)


async def test_rules_are_hers_to_remove_and_keep_the_first_request_small(world):
    for n in range(40):
        pg_agent_repo.add_rule(U, f"«выдуманная вещь номер {n}» → Заметка")
    assert len(pg_agent_repo.list_rules(U)) == 30
    block = brain.rules_block([r["text"] for r in pg_agent_repo.list_rules(U)] + ["магазины одежды → Ателье"], "одежды")
    assert "Ателье" in block and "выдуманная" not in block          # only the rules about these words
    mine = pg_agent_repo.list_rules(U)[0]["id"]
    assert pg_agent_repo.delete_rule("someone-else", mine) is False
    await world.press(f"ag:r:{mine}")
    assert mine not in {r["id"] for r in pg_agent_repo.list_rules(U)}


async def test_anothers_button_finds_nothing(world, monkeypatch):
    Model(monkeypatch, [use("add_note", text="моё", to="notes")])
    await world.say("моё")
    thought = _sql("SELECT id FROM inbox_thoughts WHERE user_id = :u", u=U)[0].id
    assert await act.undo("someone-else", thought) == ([], [])
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(False,)]


async def test_a_reply_lost_to_a_restart_is_told_once(world):
    msg = _message(world.bot, "мысль", from_bot=False)
    inbox.take(msg, U, "text", "мысль")
    await inbox.drain()
    held = pg_agent_repo.hold(U, TG, msg.message_id)
    assert pg_agent_repo.move(U, held, "unsorted", frm=("new",))       # the restart came in the middle of the work
    _sql("UPDATE inbox_thoughts SET last_part_at = now() - interval '10 years' WHERE user_id = :u", u=U)
    sender = AsyncMock()
    assert await live.sweep(sender) == 1 and await live.sweep(sender) == 0
    assert "мысль" in sender.send_message.call_args.args[1]


async def test_an_answer_that_leaves_to_the_old_way_writes_nothing_twice(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}]),
                        use("ask", "t2", question="Что с Рыжиком?", options=["Дело", "Деньги"])],
          [use("leave_to_old")])
    await world.say("купить свечи и решить с Рыжиком")
    await world.press(world.buttons()["Деньги"])
    assert world.old == [] and len(_sql("SELECT 1 FROM nexus_lists WHERE user_id = :u", u=U)) == 1
    assert "Остальное не разобрал" in world.texts()[-1] and "Деньги" in world.texts()[-1]


@pytest.mark.parametrize("off", ["ceiling", "kinds"])
async def test_an_answer_costs_nothing_when_the_agent_stands(world, monkeypatch, off):
    model = Model(monkeypatch, [use("ask", question="Что это?", options=["Дело", "Мысль"])])
    await world.say("окно")
    if off == "ceiling":
        monkeypatch.setattr(llm_budget, "agent_may_run", lambda: False)
    else:
        monkeypatch.setenv("AGENT_KINDS", "")
    await world.press(world.buttons()["Мысль"])
    assert len(model.requests) == 1 and "окно" in world.texts()[-1] and pg_agent_repo.unsorted(U) == ["окно"]


async def test_return_does_not_claim_what_she_changed(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])
    await world.say("купить свечи")
    _sql("UPDATE nexus_lists SET status = 'done', updated_at = now() + interval '1 hour' WHERE user_id = :u", u=U)
    await world.press(world.buttons()["↩️ Вернуть"])
    assert "меняла" in world.texts()[-1]
    assert _sql("SELECT count(*) FROM agent_writes WHERE user_id = :u AND undone_at IS NULL", u=U) == [(1,)]


async def test_the_time_from_her_answer_counts(world, monkeypatch):
    Model(monkeypatch, [use("ask", question="Когда?", options=["завтра в 14", "без срока"])],
          [use("add_task", title="Забрать посылку", when_words="завтра в 14", remind_words="")])
    await world.say("забрать посылку")
    await world.press(world.buttons()["завтра в 14"])
    assert "14:00" in world.texts()[-1]


async def test_evening_is_evening_and_a_reply_finds_the_task(world, monkeypatch):
    Model(monkeypatch, [use("add_task", title="Позвонить", when_words="завтра в 9 вечера", remind_words="")])
    await world.say("позвонить завтра в 9 вечера")
    assert "21:00" in world.texts()[0]
    from core.message_pages import get_message_page
    ref = _sql("SELECT ref FROM agent_writes WHERE user_id = :u", u=U)[0].ref
    page = await get_message_page(TG, world.bot.last_id)
    assert page and page["page_id"] == ref


async def test_a_long_list_is_written_whole(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": f"вещь {n}"} for n in range(40)])])
    await world.say("купить много всего")
    assert _sql("SELECT count(*) FROM nexus_lists WHERE user_id = :u", u=U) == [(40,)]


async def test_a_thought_with_a_failed_write_stays_in_the_pile(world, monkeypatch):
    monkeypatch.setattr(act.mcp_lists, "add_shopping", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])
    await world.say("купить свечи")
    assert pg_agent_repo.unsorted(U) == ["купить свечи"]


async def test_the_wrong_keyboard_layout_is_read_as_meant(world, monkeypatch):
    model = Model(monkeypatch, [use("add_note", text="купить свечи", to="notes")])
    await world.say("regbnm cdtxb")
    assert "купить свечи" in str(model.requests[0]["messages"][0])
    assert _sql("SELECT text FROM inbox_thought_parts WHERE user_id = :u", u=U) == [("regbnm cdtxb",)]


def test_a_rule_goes_only_with_a_thought_about_it():
    rules = ["«молоко» → Купить", "«позвонить маме» → Дело"]
    assert "молоко" in brain.rules_block(rules, "купи молока")
    assert "маме" not in brain.rules_block(rules, "купи молока")      # «купить» of the label matches nothing
    assert brain.rules_block(rules, "позвонить врачу") == ""


def test_rules_that_do_not_fit_are_counted_in_the_log_without_words(caplog):
    rules = [f"«молоко из лавки номер {n}, что у самого дальнего угла» → Купить" for n in range(30)]
    with caplog.at_level("INFO", logger="nexus.agent"):
        block = brain.rules_block(rules, "молоко")
    assert block and brain.tokens(block) <= brain.RULES_TOKENS
    said = [r.getMessage() for r in caplog.records if "did not fit" in r.getMessage()]
    assert said == [f"agent rules that did not fit: {30 - block.count('«')}"]


@pytest.mark.parametrize("address", ["https://youtu.be/dQw4w9WgXcQ", "https://clck.ru/3Fkqz", "t.me/some/15"])
def test_a_short_address_is_not_read_in_the_other_layout(address):
    assert live._as_meant(address) == address
    assert live._as_meant(f"regbnm cdtxb {address}") == f"купить свечи {address}"


async def test_a_repeat_said_in_the_answer_is_written(world, monkeypatch):
    Model(monkeypatch, [use("ask", question="Когда?", options=["каждый понедельник", "без срока"])],
          [use("add_task", title="Полить цветы", when_words="", remind_words="")])
    await world.say("полить цветы")
    await world.press(world.buttons()["каждый понедельник"])
    assert world.old == [] and "еженедельно Пн" in world.texts()[-1]


async def test_not_there_after_a_partial_undo_says_what_went_and_keeps_the_thought_in_the_pile(world, monkeypatch):
    Model(monkeypatch, [use("add_note", text="окно", to="notes"), use("add_to_list", "t2", list="buy", items=[{"name": "свечи"}])])
    await world.say("окно и купить свечи")
    _sql("UPDATE nexus_lists SET status = 'done', updated_at = now() + interval '1 hour' WHERE user_id = :u", u=U)
    await world.press(world.buttons()["✏️ Изменить"])
    await world.press(world.buttons()["📂 Переложить"])
    await world.press(world.buttons()["Дело"])
    assert "Убрал: окно" in world.texts()[-1] and "меняла" in world.texts()[-1]
    assert "↩️ Вернуть" in world.buttons()
    assert pg_agent_repo.unsorted(U) == ["окно и купить свечи"]


async def test_not_there_reads_the_wrong_layout_as_meant(world, monkeypatch):
    Model(monkeypatch, [use("add_note", text="купить свечи", to="notes")])
    await world.say("regbnm cdtxb")
    await world.press(world.buttons()["✏️ Изменить"])
    await world.press(world.buttons()["📂 Переложить"])
    await world.press(world.buttons()["Купить"])
    assert _sql("SELECT name FROM nexus_lists WHERE user_id = :u", u=U) == [("купить свечи",)]


@pytest.mark.parametrize("branch", ["rest not read", "agent stands"])
async def test_the_buttons_of_what_is_written_come_back_after_an_answer(world, monkeypatch, branch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}]),
                        use("ask", "t2", question="Что с Рыжиком?", options=["Дело", "Деньги"])],
          [use("leave_to_old")])
    await world.say("купить свечи и решить с Рыжиком")
    if branch == "agent stands":
        monkeypatch.setattr(llm_budget, "agent_may_run", lambda: False)
    await world.press(world.buttons()["Деньги"])
    last = [m for m in world.bot.sent if getattr(m, "text", None)][-1]
    assert [b.text for row in last.reply_markup.inline_keyboard for b in row] == ["↩️ Вернуть", "✏️ Изменить"]


async def test_new_purchases_of_a_thought_get_a_category_in_one_call(world, monkeypatch):
    _sql("INSERT INTO nexus_lists (user_id, list_type, status, name, category) VALUES (:u, 'покупки', 'done', 'корм', '🐾 Коты')", u=U)
    world.categories.return_value = [{"name": "молоко", "category": "🍜 Продукты"}, {"name": "мыло", "category": "🏠 Жильё"}]
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "молоко"}, {"name": "корм"}]),
                        use("add_to_list", "t2", list="buy", items=[{"name": "мыло"}])])
    await world.say("купить молоко, корм и мыло")
    assert world.categories.await_count == 1 and world.categories.await_args.args[0] == "молоко\nмыло"
    got = dict(_sql("SELECT name, category FROM nexus_lists WHERE user_id = :u AND status != 'done'", u=U))
    assert got == {"молоко": "🍜 Продукты", "корм": "🐾 Коты", "мыло": "🏠 Жильё"}


async def test_a_category_call_that_fails_loses_nothing(world, monkeypatch):
    world.categories.side_effect = RuntimeError("x")
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "молоко"}])])
    await world.say("купить молоко")
    assert _sql("SELECT name, category FROM nexus_lists WHERE user_id = :u", u=U) == [("молоко", "💳 Прочее")]


async def test_the_category_call_is_in_the_spend_log(world, monkeypatch):
    from core import claude_client, lists_parser, llm_usage
    logged = []
    monkeypatch.setattr(llm_usage, "record", lambda label, *a, **k: logged.append(label))
    monkeypatch.setattr(act, "parse_buy_text", lists_parser.parse_buy_text)
    monkeypatch.setattr(claude_client, "_create_message", AsyncMock(side_effect=_replies(
        [use("add_to_list", list="buy", items=[{"name": "молоко"}])], '{"items":[{"name":"молоко","category":"🍜 Продукты"}]}')))
    await world.say("купить молоко")
    assert "agent:category" in logged
    assert _sql("SELECT category FROM nexus_lists WHERE user_id = :u", u=U) == [("🍜 Продукты",)]


async def test_the_agents_category_call_is_on_its_own_model_and_the_old_way_is_not(monkeypatch):
    from core import claude_client, lists_parser
    sent = []

    async def answer(**kwargs):
        sent.append(kwargs["model"])
        return _replies([], '{"items":[]}')[1]

    monkeypatch.setattr(claude_client, "_create_message", answer)
    monkeypatch.setattr("core.list_manager.search_memory_categories", AsyncMock(return_value={}))
    monkeypatch.setattr(llm_budget, "agent_may_run", lambda: True)
    ctx = act.Ctx(U, TG, TG, 0, "x", [], 3)
    await act.new_categories(ctx, [{"tool": "add_to_list", "input": {"list": "buy", "items": [{"name": "мыло"}]}}])
    await lists_parser.parse_buy_text("мыло")
    assert sent == ["claude-haiku-5-5", "claude-haiku-4-5-20251001"]


async def test_how_to_talk_is_never_cut(monkeypatch):
    from nexus.agent import look
    long = ["говорить коротко и по делу"] * 300
    monkeypatch.setattr(look, "_open", AsyncMock(return_value=long))
    got = await look.run(U, "look", {"place": "talk"}, cap=500)
    assert look.CUT not in got and got.count("коротко") == 300


@pytest.mark.parametrize("words", ["пришла зарплата", "купила молоко, вычеркни", "напиши Придуманне что опоздаю",
                                   "отдала долг Вымыславу", "отметь что посылку забрала"])
async def test_money_changes_and_messages_go_the_old_way_without_a_model(world, monkeypatch, words):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k not in ("changes", "money", "debts", "budget")))
    model = Model(monkeypatch, [use("add_note", text="x", to="notes")])
    await world.say(words)
    assert world.old == [words] and model.requests == []


@pytest.mark.parametrize("words", ["купить свечи", "долгий разговор с Тучкой", "надо отправить анкету", "написать письмо",
                                   "полка над батареей"])
def test_the_rule_of_the_old_way_leaves_ordinary_words_to_the_agent(words):
    assert not live.old_by_code(words)


# ── what the old way takes, decided by its own checks (core/classifier.old_intent) ──

@pytest.mark.parametrize("words", [
    "купила молоко", "купила молоко 89", "сделала уборку", "помыла лоток", "сходила к врачу", "убери молоко из списка",
    "убрать встречу", "сдвинь врача на среду", "перенести врача на вторник", "такси 450", "кофе 300р", "погасила кредит",
    "удалить задачу про окно"])
def test_done_bought_changed_and_money_go_the_old_way(words):
    assert live.old_by_code(words)


@pytest.mark.parametrize("words", ["купить молоко", "надо сделать уборку", "завтра сдать отчёт", "напомни отменить подписку",
                                   "не забыть перенести цветы в ванную", "жёлтые шторы в кухню бы смотрелись",
                                   "сходить на выставку в 14:00 https://example.org/e/12345"])
def test_what_is_still_to_do_stays_with_the_agent(words):
    assert not live.old_by_code(words)


def test_every_command_check_of_the_old_entry_is_asked_by_the_agent_too():
    """A new command regexp of `classify` must be put into `old_intent` or named here as not a command."""
    import inspect
    import re as _re
    from core import classifier
    entry = inspect.getsource(classifier.classify)
    used = set(_re.findall(r"\b(_[A-Z_]+_RE|_[A-Z]+_CMD_RE)\.(?:search|match)\(", entry))
    shared = inspect.getsource(classifier)
    shared = shared[shared.index("_MONEY_CMDS = "):shared.index("async def classify(")]
    not_commands = {"_TASK_QUESTION_RE", "_TASK_EXPLICIT_RE", "_HAS_DATETIME_SIGNAL_RE", "_ZAPOMNI_RE", "_PET_HEALTH_RE",
                    "_MEMORY_SAVE_RE", "_MEMORY_SEARCH_RE", "_TZ_RE", "_TASK_KEYWORDS_RE", "_STATS_RE", "_LIST_BUY_RE",
                    "_LIST_BUY_CONTINUE_RE", "_LIST_BUY_CONTINUE_BLOCK_RE", "_LIST_CHECK_RE", "_LIST_INV_ADD_RE",
                    "_LIST_INV_SEARCH_RE", "_SUBTASK_RE", "_CURRENCY_RE"}
    missing = [name for name in used - not_commands if name not in shared and name != "_done_signal"]
    assert missing == [] and len(used) > 10


# ── without a model (ADR-0075, section 8) ────────────────────────────────────

class Down:
    """The model is not there: every call raises."""

    def __init__(self, monkeypatch):
        from core import claude_client

        self.monkeypatch, self.real = monkeypatch, claude_client.ask_tools

        async def fail(*a, **k):
            raise claude_client.LLMUnavailable("billing")
        monkeypatch.setattr(claude_client, "ask_tools", fail)

    def up(self):
        from core import claude_client
        self.monkeypatch.setattr(claude_client, "ask_tools", self.real)


def _state():
    return _sql("SELECT s.code, t.result->>'status' AS status FROM inbox_thoughts t JOIN inbox_thought_states s ON s.id = t.state_id "
                "WHERE t.user_id = :u ORDER BY t.id", u=U)


async def test_without_a_model_the_thought_waits_and_is_offered_once(world, monkeypatch):
    down = Down(monkeypatch)
    await world.say("окно у Тучки")
    assert world.texts() == ["Модель недоступна, сохранил в «Не разобрано»."] and world.old == []
    assert _state() == [("unsorted", "no_model")]

    down.up()
    Model(monkeypatch, [use("add_note", text="Лампа", to="notes")], [use("add_note", text="Окно", to="notes")])
    await world.say("лампа для Пончика")
    assert world.texts()[-1] == "Модель снова работает. Разобрать 1 мысль, что ждали?"
    data = world.buttons()["Разобрать 1 мысль"]
    await world.press(data)
    assert {r.title for r in _sql("SELECT title FROM notes WHERE user_id = :u", u=U)} == {"Лампа", "Окно"}
    assert [s.code for s in _state()] == ["placed", "placed"]
    said = len(world.texts())
    await world.press(data)                                       # a second press pays for nothing and says nothing
    assert len(world.texts()) == said


async def test_a_kept_thought_counts_tomorrow_from_when_it_was_said(world, monkeypatch):
    down = Down(monkeypatch)
    await world.say("завтра в 14 забрать посылку")
    _sql("UPDATE inbox_thought_parts SET sent_at = '2026-03-10 09:00+00' WHERE user_id = :u", u=U)
    down.up()
    model = Model(monkeypatch, [use("add_task", title="Забрать посылку", when_words="завтра в 14", remind_words="")])
    await world.press("ag:s:0")
    assert "2026-03-10" in str(model.requests[0]["messages"])
    assert world.texts()[-1] == "<b>Забрать посылку</b>\n11 марта в 14:00 · Прочее"


async def test_the_model_gone_again_leaves_the_rest_waiting(world, monkeypatch):
    Down(monkeypatch)
    await world.say("окно у Тучки")
    await world.press("ag:s:0")
    assert world.texts()[-1] == "Модель снова недоступна, остальное ждёт в «Не разобрано»."
    assert _state() == [("unsorted", "no_model")]


async def test_a_repeat_is_written_by_the_agent(world, monkeypatch):
    Model(monkeypatch, [use("add_task", title="Полить цветы каждый понедельник", when_words="каждый понедельник", remind_words="")])
    await world.say("каждый понедельник полить цветы")
    row = _sql("SELECT t.title, r.code FROM tasks t JOIN task_repeat r ON r.id = t.repeat_id WHERE t.user_id = :u", u=U)
    assert world.old == [] and row[0][0] == "Полить цветы"
    assert "еженедельно Пн" in world.texts()[0] and "напомню" in world.texts()[0]


async def test_a_reminder_ahead_is_counted_from_the_term(world, monkeypatch):
    Model(monkeypatch, [use("add_task", title="К врачу", when_words="", remind_words="")])
    await world.say("завтра в 14 к врачу, напомни за час")
    deadline, reminder = _sql("SELECT deadline, reminder FROM tasks WHERE user_id = :u", u=U)[0]
    assert world.old == [] and deadline - reminder == timedelta(hours=1)


async def test_a_note_gets_her_tags_and_the_reply_names_them(world, monkeypatch):
    world.tags.return_value = ["💡 Идея", "Полки"]
    Model(monkeypatch, [use("add_note", text="Идея: полка для коробок", to="notes")])
    await world.say("идея: полка для коробок")
    codes = _sql("SELECT t.code FROM notes n JOIN note_tag_map m ON m.note_id = n.id JOIN note_tags t ON t.id = m.tag_id WHERE n.user_id = :u", u=U)
    assert {r.code for r in codes} == {"💡 Идея", "Полки"}
    assert "заметка: Идея, Полки" in world.texts()[0]


@pytest.mark.parametrize("words, answer, tags", [
    ("идея: полка для коробок", '{"selected": ["Идея"], "new": ["Полки"]}', ["💡 Идея", "Полки"]),
    ("Идея заменить лампу", RuntimeError("no model"), ["💡 Идея"]),
    ("лампа в коридоре", "not json", ["🧠 Мысль"]),
    ("идеальная лампа в коридор", '{"selected": [], "new": []}', ["🧠 Мысль"]),
])
async def test_a_note_is_never_left_without_a_tag(monkeypatch, words, answer, tags):
    from nexus import note_tags
    fake = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(return_value=answer)
    monkeypatch.setattr(note_tags, "ask_claude", fake)
    assert await note_tags.pick_tags(words, ["💡 Идея", "🧠 Мысль"]) == tags


async def test_the_tags_of_a_note_are_turned_under_it_and_the_way_back_stays(world, monkeypatch):
    world.tags.return_value = ["🧠 Мысль"]
    Model(monkeypatch, [use("add_note", text="Полка для коробок", to="notes")])
    await world.say("полка для коробок")
    undo = world.buttons()["↩️ Вернуть"]
    await PgNotesRepo().add("другая", ["💡 Идея"], "2026-12-01", U)
    await world.press(world.buttons()["✏️ Изменить"])
    await world.press(world.buttons()["✓ 🧠 Мысль"])                  # the last one stays
    await world.press(world.buttons()["💡 Идея"])
    await world.press(world.buttons()["✓ 🧠 Мысль"])
    codes = _sql("SELECT t.code FROM notes n JOIN note_tag_map m ON m.note_id = n.id JOIN note_tags t ON t.id = m.tag_id "
                 "WHERE n.user_id = :u AND n.title = 'Полка для коробок'", u=U)
    assert codes == [("💡 Идея",)] and "✓ 💡 Идея" in world.buttons()
    assert agent_ui._NOTE_LINE.sub("заметка: Идея", "<b>Полка</b>\nзаметка: Мысль\n\nещё", count=1) == "<b>Полка</b>\nзаметка: Идея\n\nещё"
    await world.press(undo)
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u AND title = 'Полка для коробок'", u=U) == [(True,)]


async def test_an_old_press_does_its_work_and_says_no_failure(world, monkeypatch):
    from aiogram.exceptions import TelegramBadRequest
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock(side_effect=TelegramBadRequest(method=None, message="Bad Request: query is too old")))
    Model(monkeypatch, [use("add_note", text="Окно", to="notes")])
    await world.say("окно")
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _sql("SELECT is_archived FROM notes WHERE user_id = :u", u=U) == [(True,)]
    assert not any("Не получилось" in t for t in world.texts())
