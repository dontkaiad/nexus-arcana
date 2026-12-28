"""The inbox of thoughts (#552, step B): one way in for text, voice, captions and forwards; joining; restarts."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text as sql

from core.db import get_engine
from nexus.handlers import inbox
from nexus.repos import pg_inbox_repo as repo

OWNER, OTHER, CHAT, UID = "u-inbox", "u-inbox-other", 700000901, 700000901
T0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("NEXUS_INBOX", "1")
    with get_engine().begin() as c:
        c.execute(sql("DELETE FROM inbox_thoughts"))
    yield


def message(mid: int, seconds: float = 0, **extra):
    base = dict(message_id=mid, date=at(seconds), chat=SimpleNamespace(id=CHAT), from_user=SimpleNamespace(id=UID),
                reply_to_message=None, forward_origin=None, entities=None, caption=None, caption_entities=None)
    base.update(extra)
    return SimpleNamespace(**base)


def rows():
    with get_engine().connect() as c:
        ids = [r.id for r in c.execute(sql("SELECT id FROM inbox_thoughts ORDER BY first_part_at, id"))]
    return [repo.get(OWNER, i) for i in ids]


async def say(mid, words, seconds=0, source="text", user=OWNER, **extra):
    inbox.take(message(mid, seconds, **extra), user, source, words)
    await inbox.drain()


async def test_the_same_phrase_typed_and_spoken_gives_the_same_thought():
    await say(1, "купить Тучке корм")
    held = inbox.take(message(2, 60), OWNER, "voice")
    await inbox.drain()
    held.fill("купить Тучке корм")
    await inbox.drain()
    typed, spoken = rows()
    assert (typed.text, typed.state) == (spoken.text, spoken.state) == ("купить Тучке корм", "new")
    assert [p.source for p in typed.parts + spoken.parts] == ["text", "voice"]
    assert not typed.parts[0].is_foreign and not spoken.parts[0].is_foreign


async def test_messages_in_a_row_are_one_thought_and_a_pause_starts_another():
    await say(1, "духи посмотреть", 0)
    await say(2, "в лавке Пончика", 6)
    await say(3, "позвонить Рыжику", 13)
    first, second = rows()
    assert first.text == "духи посмотреть\nв лавке Пончика" and second.text == "позвонить Рыжику"


async def test_no_more_than_twenty_parts():
    for i in range(23):
        await say(i + 1, f"строка {i}", i * 0.1)
    assert [len(t.parts) for t in rows()] == [20, 3]


async def test_a_text_sent_after_a_voice_message_does_not_overtake_it():
    held = inbox.take(message(1, 0), OWNER, "voice")
    await say(2, "и ещё лоток", 4)
    held.fill("купить корм")
    await inbox.drain()
    assert [t.text for t in rows()] == ["купить корм\nи ещё лоток"]


async def test_the_order_of_the_writes_does_not_matter():
    await say(1, "а", 0)
    await say(3, "в", 10)
    assert len(rows()) == 2
    await say(2, "б", 5)
    assert [t.text for t in rows()] == ["а\nб\nв"]


async def test_a_voice_without_words_leaves_nothing():
    held = inbox.take(message(1), OWNER, "voice")
    await inbox.drain()
    held.fill("")
    await inbox.drain()
    assert rows() == []


async def test_only_a_forward_is_marked_as_somebody_elses_words():
    await say(1, "смотри какая лежанка", 0)
    await say(2, "Лежанка для кота, скидка", 1, forward_origin=object())
    await say(3, "подпись под фото", 2, source="caption")
    (thought,) = rows()
    assert [(p.source, p.is_foreign) for p in thought.parts] == [("text", False), ("forward", True), ("caption", False)]


async def test_a_forwarded_photo_with_a_caption_is_somebody_elses_words():
    await say(1, "лежанка, скидка до пятницы", source="caption", forward_origin=object())
    (thought,) = rows()
    assert [(p.source, p.is_foreign) for p in thought.parts] == [("forward", True)]


async def test_a_restart_in_the_middle_of_waiting_loses_nothing():
    await say(1, "первая часть", 0)
    inbox._tasks.clear()                       # the process is gone, only the database stays
    assert repo.ready(OWNER, at(3)) == []
    await say(2, "вторая часть", 4)
    assert [t.text for t in repo.ready(OWNER, at(11))] == ["первая часть\nвторая часть"]


async def test_the_same_update_twice_is_written_once():
    await say(1, "полить кактус")
    await say(1, "полить кактус")
    (thought,) = rows()
    assert len(thought.parts) == 1 and thought.text == "полить кактус"


async def test_another_owner_sees_nothing():
    await say(1, "секрет Тучки")
    tid = rows()[0].id
    assert repo.get(OTHER, tid) is None and repo.ready(OTHER, at(60)) == []
    repo.put_part(OTHER, CHAT, 2, at(1), "text", False, "чужое")          # the same chat id cannot join across owners
    assert repo.get(OWNER, tid).text == "секрет Тучки"
    assert repo.put_part(OTHER, CHAT, 1, at(0), "text", False, "подмена") is None


async def test_replies_to_the_bot_and_commands_are_not_thoughts():
    bot_message = SimpleNamespace(from_user=SimpleNamespace(is_bot=True))
    await say(1, "готово", reply_to_message=bot_message)
    await say(2, "/today")
    assert rows() == []


@pytest.mark.parametrize("opened", ["task_card", "list", "split"])
async def test_an_answer_to_an_open_question_is_not_a_thought(opened):
    from core import pending_kv
    from nexus.handlers import finance, tasks
    with patch.object(tasks, "_pending_has", return_value=opened == "task_card"), \
         patch("core.list_manager.pending_get", return_value={"action": "checklist_items"} if opened == "list" else None), \
         patch.object(pending_kv, "get", lambda uid, kind, ttl=0: {"mode": "split"}
                      if opened == "split" and kind == finance._PK_WINDFALL else None):
        await say(1, "завтра в десять")
        held = inbox.take(message(2), OWNER, "voice")
        held.fill("завтра в десять")
        await inbox.drain()
    assert rows() == []


async def test_off_by_default(monkeypatch):
    monkeypatch.delenv("NEXUS_INBOX")
    assert inbox.take(message(1), OWNER, "text", "купить корм") is None
    await inbox.drain()
    assert rows() == []


async def test_a_broken_inbox_does_not_break_the_reply(caplog):
    with patch.object(repo, "put_part", side_effect=RuntimeError("секретный текст")):
        await say(1, "купить корм")
    assert "RuntimeError" in caplog.text and "секретный" not in caplog.text and "корм" not in caplog.text


async def test_links_are_kept_with_the_thought_and_a_repeat_is_recognised():
    from core import link_preview
    opened = AsyncMock(side_effect=lambda url: link_preview.Preview(url, link_preview.link_key(url), "shop.test",
                                                                    opened=True, title="Лежанка"))
    with patch.object(link_preview, "preview", opened):
        await say(1, "https://shop.test/bed?utm_source=a", 0)
        hidden = [SimpleNamespace(type="text_link", url="https://shop.test/bed")]
        await say(2, "та самая лежанка", 60, entities=hidden)
    first, second = rows()
    assert first.links[0]["title"] == "Лежанка"
    assert second.links == [{"url": "https://shop.test/bed", "key": first.links[0]["key"], "repeat_of": first.id}]
    assert opened.await_count == 1


async def test_the_real_text_handler_writes_the_thought_beside_the_old_path():
    import nexus.nexus_bot as nb
    msg = message(1, text="купить Тучке корм")
    with patch("nexus.handlers.finance.handle_budget_setup_text", AsyncMock(side_effect=RuntimeError("stop here"))):
        with pytest.raises(RuntimeError):
            await nb.handle_text(msg, user_id=OWNER)
    await inbox.drain()
    assert [t.text for t in rows()] == ["купить Тучке корм"]


def test_the_migration_goes_down_and_up():
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    def load(name):
        path = Path(__file__).resolve().parent.parent / "alembic/versions" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    migration = load("c2e4a6b8d0f1_inbox_thoughts")
    later = load("d4f6a8c0e2b1_agent_writes_rules")          # its tables stand on the inbox: down first, up last
    new_tables = {"inbox_thoughts", "inbox_thought_parts", "inbox_thought_states", "llm_budget_warnings"}

    with get_engine().connect() as c:
        outer = c.begin()
        try:
            def state():
                schema = inspect(c)
                return set(schema.get_table_names()) & new_tables, {x["name"] for x in schema.get_columns("notes")}

            with Operations.context(MigrationContext.configure(c)):
                later.downgrade()
                migration.downgrade()
                tables, columns = state()
                assert tables == set() and not columns & {"body", "url"}
                migration.upgrade()
                tables, columns = state()
                assert tables == new_tables and columns >= {"body", "url"}
                later.upgrade()
                assert {"agent_writes", "agent_rules"} <= set(inspect(c).get_table_names())
        finally:
            outer.rollback()


@pytest.mark.parametrize("action,words,taken", [
    ("photo_receipt", "позвонить ветеринару Тучки", True), ("list_remind_meta", "полить кактус", True),
    ("list_checkout", "полить кактус", True), ("list_checkout", "990", False), ("receipt_clarify", "коты", False),
])
async def test_a_question_that_waits_for_a_button_does_not_eat_a_message(action, words, taken):
    with patch("core.list_manager.pending_get", return_value={"action": action}):
        await say(1, words)
    assert bool(rows()) == taken


async def test_a_restart_while_a_page_loads_keeps_the_address():
    from core import link_preview
    with patch.object(link_preview, "preview", AsyncMock(side_effect=RuntimeError("process gone"))):
        hidden = [SimpleNamespace(type="text_link", url="https://shop.test/bed")]
        await say(1, "смотри вот тут", entities=hidden)
    assert rows()[0].links == [{"url": "https://shop.test/bed", "key": "https://shop.test/bed"}]


async def test_a_failed_voice_download_leaves_no_empty_thought():
    import nexus.nexus_bot as nb
    bot = SimpleNamespace(get_file=AsyncMock(return_value=SimpleNamespace(file_path="x")),
                          download_file=AsyncMock(side_effect=TimeoutError))
    msg = message(1, voice=SimpleNamespace(file_id="f"), audio=None, bot=bot)
    with pytest.raises(TimeoutError):
        await nb.handle_voice(msg, user_id=OWNER)
    await inbox.drain()
    assert rows() == []


async def test_a_message_with_a_secret_leaves_a_mark_and_the_agent_does_not_get_it():
    secret = "пароль Aa12345"
    with patch("core.link_preview.preview", AsyncMock()) as opened:
        await say(1, f"{secret} https://example.org/вход", 0)
    await say(2, "купить корм", 100)
    held = inbox.take(message(3, 200), OWNER, "voice")
    await inbox.drain()
    held.fill(secret)
    await inbox.drain()
    typed, plain, spoken = rows()
    assert typed.text == spoken.text == repo.SECRET_MARK and typed.links == [] and not opened.await_count
    assert plain.text == "купить корм"
    with get_engine().connect() as c:
        stored = c.execute(sql("SELECT text FROM inbox_thoughts UNION ALL SELECT text FROM inbox_thought_parts")).scalars()
        assert not any("Aa12345" in row for row in stored)
    assert [t.text for t in repo.claim_for_plan(now=at(600))] == ["купить корм"]
