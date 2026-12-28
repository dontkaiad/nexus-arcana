"""«Записать в гримуар» as one action (ADR-0083): the owner is required, twice is once, the journal holds the row."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from core import arcana_gate
from core.db import get_engine

OWNER, OTHER = "test-practice-owner", "test-practice-other"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        for table in ("practice_writes", "grimoire_entries"):
            c.execute(text("DELETE FROM %s WHERE user_id IN (:a, :b)" % table), {"a": OWNER, "b": OTHER})


def rows(sql_text: str, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql_text), p).all()


def record(user_id=OWNER, title="тест", body="читать на убывающую луну", **more):
    return arcana_gate.gateway().grimoire_record(user_id=user_id, title=title, category="📿 Заговор", text=body, **more)


async def test_written_and_journaled():
    done = await record(themes=["💰 Финансы"], source="подруга")
    assert done.outcome == "recorded" and done.write_id
    (entry,) = rows("SELECT id, title, text, themes, source FROM grimoire_entries WHERE user_id = :u", u=OWNER)
    assert (str(entry.id), entry.title, entry.themes, entry.source) == (done.entry_id, "тест", "💰 Финансы", "подруга")
    (write,) = rows("SELECT kind, row_id, after, undone_at FROM practice_writes WHERE id = :i", i=done.write_id)
    assert (write.kind, write.row_id, write.undone_at, write.after["text"]) == ("grimoire", entry.id, None, entry.text)


async def test_twice_is_once_also_at_the_same_moment():
    a, b = await asyncio.gather(record(), record())
    assert sorted([a.outcome, b.outcome]) == ["already", "recorded"] and a.entry_id == b.entry_id
    assert (await record()).write_id == 0
    assert len(rows("SELECT 1 FROM practice_writes WHERE user_id = :u", u=OWNER)) == 1


async def test_another_owners_entry_is_not_taken_for_ones_own():
    mine, theirs = await record(), await record(user_id=OTHER)
    assert theirs.outcome == "recorded" and theirs.entry_id != mine.entry_id


@pytest.mark.parametrize("kw, outcome", [({"user_id": ""}, "no_owner"), ({"title": "   "}, "empty")])
async def test_nothing_without_an_owner_or_a_title(kw, outcome):
    assert (await record(**kw)).outcome == outcome
    assert rows("SELECT 1 FROM grimoire_entries WHERE user_id IN (:a, '') OR user_id IS NULL", a=OWNER) == []


async def test_found_by_words_theme_and_category_and_only_ones_own():
    door = arcana_gate.gateway()
    await record(themes=["💰 Финансы"])
    await record(title="масло", body="настоять на травах")
    await record(user_id=OTHER, title="чужое", body="читать на убывающую луну")

    async def titles(**wanted):
        return sorted(e.title for e in await door.grimoire_find(OWNER, **wanted))

    assert await titles() == ["масло", "тест"]
    assert await titles(query="убывающую") == ["тест"] and await titles(theme="💰 Финансы") == ["тест"]
    assert await titles(category="📿 Заговор") == ["масло", "тест"] and await titles(category="🧴 Рецепт") == []
    theirs = (await door.grimoire_find(OTHER))[0]
    assert await door.grimoire_get(OWNER, theirs.id) is None and (await door.grimoire_get(OTHER, theirs.id)).title == "чужое"
    assert await door.grimoire_find("") == [] and await door.grimoire_get("", theirs.id) is None


async def test_taken_back_once_and_only_by_the_owner():
    door = arcana_gate.gateway()
    done = await record()
    assert await door.grimoire_undo(OTHER, done.write_id) == "not_found" and await door.grimoire_undo("", done.write_id) == "not_found"
    assert await door.grimoire_undo(OWNER, done.write_id) == "undone"
    assert await door.grimoire_find(OWNER) == []
    assert await door.grimoire_undo(OWNER, done.write_id) == "already_undone"
    again = await record()                                                   # it can be written anew
    assert again.outcome == "recorded" and again.write_id != done.write_id


@pytest.mark.parametrize("change, outcome", [("UPDATE grimoire_entries SET verified = true WHERE id = :i", "changed"),
                                             ("UPDATE practice_writes SET created_at = now() - interval '8 days' WHERE row_id = :i", "expired")])
async def test_an_edited_or_old_write_stays(change, outcome):
    done = await record()
    with get_engine().begin() as c:
        c.execute(text(change), {"i": int(done.entry_id)})
    assert await arcana_gate.gateway().grimoire_undo(OWNER, done.write_id) == outcome
    assert len(await arcana_gate.gateway().grimoire_find(OWNER)) == 1


async def test_the_button_under_the_reply_takes_it_back():
    from unittest.mock import AsyncMock, MagicMock
    from arcana.handlers import grimoire as bot
    message = MagicMock(answer=AsyncMock())
    assert await bot._save_entry(message, title="тест", category="📿 Заговор", themes=[], text="x", source="", user_id=OWNER)
    button = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    query = MagicMock(data=button.callback_data, answer=AsyncMock(), message=MagicMock(edit_text=AsyncMock()))
    await bot.cb_grimoire_undo(query, user_id=OWNER)
    assert await arcana_gate.gateway().grimoire_find(OWNER) == []
    query.message.edit_text.assert_awaited_once_with("↩️ Убрала из гримуара")


@pytest.mark.parametrize("other", [{"source": "книга"}, {"themes": ["💰 Финансы"]}])
async def test_the_same_words_with_something_else_are_a_new_entry(other):
    first, second = await record(), await record(**other)
    assert second.outcome == "recorded" and second.entry_id != first.entry_id
