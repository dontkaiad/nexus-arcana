"""Every message to the router of Arcana is kept before the model; without the model it waits under «Разобрать»."""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text as sql

from arcana import intake
from arcana.handlers import base
from arcana.repos import thoughts_repo
from core import said_at
from core.claude_client import LLMUnavailable
from core.db import get_engine

OWNER, OTHER = "u-thoughts", "u-thoughts-other"
SAID = datetime(2026, 3, 5, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean():
    def wipe():
        with get_engine().begin() as c:
            c.execute(sql("DELETE FROM arcana_thoughts WHERE user_id IN (:a, :b)"), {"a": OWNER, "b": OTHER})
    wipe()
    yield
    wipe()


def _msg(words: str, message_id: int = 11, uid: int = 9001):
    m = MagicMock()
    m.from_user.id = uid
    m.chat.id = 9001
    m.message_id = message_id
    m.date = SAID
    m.text, m.caption, m.photo, m.reply_to_message, m.forward_origin = words, None, None, None, None
    m.answer = AsyncMock()
    return m


def _states(owner: str = OWNER) -> list:
    with get_engine().connect() as c:
        return [tuple(r) for r in c.execute(sql(
            "SELECT t.text, s.code FROM arcana_thoughts t JOIN arcana_thought_states s ON s.id = t.state_id "
            "WHERE t.user_id = :u ORDER BY t.id"), {"u": owner})]


class _router:
    """The router with its model and its quiet helpers replaced."""
    def __init__(self, answer):
        self.model = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(return_value=answer)

    def __enter__(self):
        self.patches = [patch("arcana.handlers.base.ask_claude", self.model),
                        patch("core.preprocess.normalize_text", AsyncMock(side_effect=lambda t, **k: t)),
                        patch("arcana.handlers.base.react", AsyncMock())]
        for p in self.patches:
            p.start()
        return self.model

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()


@pytest.mark.asyncio
async def test_without_the_model_the_message_waits_with_one_line():
    msg = _msg("что-то про Тестану")
    with _router(LLMUnavailable("api")):
        await base.route_message(msg, user_id=OWNER)
        await base.route_message(msg, user_id=OWNER)                 # the same message delivered twice
    assert _states() == [("что-то про Тестану", "unsorted")]
    said = msg.answer.await_args_list[0]
    assert said.args[0] == intake.SAID
    assert said.kwargs["reply_markup"].inline_keyboard[0][0].text == "Разобрать 1 мысль"
    assert await thoughts_repo.waiting(OTHER, 9001) == []


@pytest.mark.asyncio
async def test_a_handled_message_is_placed_and_not_handled_again():
    msg = _msg("долги клиентов")
    with _router("debt"), patch("arcana.handlers.clients.handle_debts", AsyncMock()) as debts, \
         patch("arcana.handlers.memory.maybe_auto_suggest", AsyncMock()):
        await base.route_message(msg, user_id=OWNER)
        await base.route_message(msg, user_id=OWNER)
    debts.assert_awaited_once()
    assert _states() == [("долги клиентов", "placed")]


@pytest.mark.asyncio
async def test_commands_small_talk_and_dialog_answers_are_not_kept():
    with _router("unknown"):
        await base.route_message(_msg("/list", 1), user_id=OWNER)
        await base.route_message(_msg("спасибо", 2), user_id=OWNER)
        with patch.object(base, "_answered_a_dialog", AsyncMock(return_value=True)):
            await base.route_message(_msg("1500", 3), user_id=OWNER)
    assert [s for s in _states() if s[0] != "/list"] == []
    assert not any(s[0] == "/list" for s in _states())


@pytest.mark.asyncio
async def test_a_parse_the_model_did_not_answer_keeps_the_thought():
    msg = _msg("ритуал провела, очищение")
    with _router("ritual_done"), \
         patch("arcana.handlers.rituals.ask_claude", AsyncMock(side_effect=LLMUnavailable("api"))) as parse, \
         patch("arcana.handlers.rituals.get_user_tz", AsyncMock(return_value=3)), \
         patch("arcana.pending_tarot.get_pending", AsyncMock(return_value=None)):
        await base.route_message(msg, user_id=OWNER)
    assert parse.await_args.kwargs["strict"] is True
    assert _states() == [("ритуал провела, очищение", "unsorted")]


def _press(uid: int = 9001):
    call = MagicMock(answer=AsyncMock())
    call.data = intake.SORT
    call.from_user.id = uid
    call.message = _msg("Модель молчит", message_id=500, uid=uid)
    call.message.edit_reply_markup = AsyncMock()
    return call


@pytest.mark.asyncio
async def test_sorting_sends_each_once_dated_when_it_was_said():
    with _router(LLMUnavailable("api")):
        await base.route_message(_msg("долги клиентов", 21), user_id=OWNER)

    seen = []

    async def handler(message, user_id):
        seen.append((message.message_id, message.text, said_at.now(timezone.utc)))

    with _router("debt"), patch("arcana.handlers.clients.handle_debts", handler), \
         patch("arcana.handlers.memory.maybe_auto_suggest", AsyncMock()), \
         patch.object(base, "_a_question_waits", AsyncMock(return_value=False)):
        await base.on_sort_thoughts(_press(), user_id=OTHER)          # another owner sorts nothing of hers
        await base.on_sort_thoughts(_press(), user_id=OWNER)
        await base.on_sort_thoughts(_press(), user_id=OWNER)
    assert seen == [(21, "долги клиентов", SAID)]
    assert _states() == [("долги клиентов", "placed")]


@pytest.mark.asyncio
async def test_a_claimed_thought_is_not_taken_twice_and_a_secret_is_not_kept():
    thought_id, state, fresh = await thoughts_repo.put(OWNER, 9001, 31, SAID, "text", False, "слова")
    assert await thoughts_repo.move(OWNER, thought_id, "new", "unsorted")
    assert await thoughts_repo.claim(OWNER, thought_id) is True
    assert await thoughts_repo.claim(OWNER, thought_id) is False        # a second press meanwhile
    assert await thoughts_repo.claim(OTHER, thought_id) is False
    with patch("core.memory_secrets.find", return_value="key"):
        await thoughts_repo.put(OWNER, 9001, 32, SAID, "text", False, "тайное")
    assert ("тайное", "new") not in _states() and (thoughts_repo.SECRET_MARK, "new") in _states()


@pytest.mark.asyncio
async def test_the_grimoire_is_written_without_the_model_and_the_words_stay_out_of_the_log(caplog):
    write = AsyncMock()
    with _router(LLMUnavailable("api")), patch("arcana.handlers.grimoire.write_without_model", write):
        await base.route_message(_msg("в гримуар: пробный заговор", 41), user_id=OWNER)
    write.assert_awaited_once()
    assert _states() == [("в гримуар: пробный заговор", "placed")]
    assert "пробный" not in caplog.text


@pytest.mark.parametrize("words,intent", [("ритуал на защиту провести в субботу", ""), ("очистить колоду", "ritual_planned")])
@pytest.mark.asyncio
async def test_a_planned_work_the_model_did_not_read_waits_too(words, intent):
    with _router(intent), \
         patch("arcana.handlers.work_preview.get_effective_tz", AsyncMock(return_value=(3, ""))), \
         patch("arcana.handlers.work_preview.ask_claude", AsyncMock(side_effect=LLMUnavailable("api"))):
        await base.route_message(_msg(words, 51), user_id=OWNER)
    assert _states() == [(words, "unsorted")]


@pytest.mark.asyncio
async def test_two_presses_at_once_sort_once_and_a_failed_one_does_not_block():
    import asyncio
    for n, words in enumerate(("первая", "вторая"), 61):
        with _router(LLMUnavailable("api")):
            await base.route_message(_msg(words, n), user_id=OWNER)
    seen, gate = [], asyncio.Event()

    async def place(message, text, user_id, raw=""):
        await gate.wait()
        seen.append(text)
        if text == "первая":
            raise RuntimeError("boom")

    press = _press()
    with _router("debt"), patch.object(base, "_place", place), patch.object(base, "_failed", AsyncMock()), \
         patch.object(base, "_a_question_waits", AsyncMock(return_value=False)):
        first = asyncio.create_task(base.on_sort_thoughts(_press(), user_id=OWNER))
        await asyncio.sleep(0.05)
        await base.on_sort_thoughts(press, user_id=OWNER)
        gate.set()
        await first
    press.answer.assert_awaited_once_with("Уже разбираю.")
    assert seen == ["первая", "вторая"]
    assert _states() == [("первая", "unsorted"), ("вторая", "placed")]


@pytest.mark.asyncio
async def test_a_restart_while_the_model_was_asked_leaves_the_thought_to_sort():
    from datetime import timedelta
    from arcana.repos import pg_thoughts_repo as pg
    thought_id, _, _ = pg.put(OWNER, 9001, 71, SAID, "photo", False, "подпись", "о чём речь", "file-1")
    pg.asking(OWNER, thought_id, True)
    assert pg.waiting(OWNER, 9001) == []                              # in hand now
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    [left] = pg.waiting(OWNER, 9001, later)
    assert (left.context, left.file_id) == ("о чём речь", "file-1")
    assert pg.claim(OWNER, thought_id, later) is True
    again = base._as_said(_press(), left)
    assert again.photo[-1].file_id == "file-1" and again.message_id == 71


@pytest.mark.asyncio
async def test_a_thought_held_by_a_cut_off_run_keeps_the_button():
    from arcana.repos import pg_thoughts_repo as pg
    with _router(LLMUnavailable("api")):
        await base.route_message(_msg("первая", 81), user_id=OWNER)
    [left] = pg.waiting(OWNER, 9001)
    assert pg.claim(OWNER, left.id) is True
    offer = AsyncMock()
    with patch.object(base.intake, "offer", offer), patch.object(base, "_a_question_waits", AsyncMock(return_value=False)):
        await base.on_sort_thoughts(_press(), user_id=OWNER)
    offer.assert_awaited_once()
