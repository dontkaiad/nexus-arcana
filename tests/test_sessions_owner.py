"""#367: a reading is read and changed by number only by its owner. Made-up owners, a real database."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from arcana.repos.pg_sessions_repo import PgSessionsRepo
from arcana.repos.sessions_tables import sessions
from core.db import get_engine

MARK = "test-sessions-owner"
OTHER = "someone-else"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        c.execute(delete(sessions).where(sessions.c.user_id == MARK))


def _row() -> str:
    with get_engine().begin() as c:
        return str(c.execute(sessions.insert().values(user_id=MARK, title="Пончик", question="Пончик", archived=False).returning(sessions.c.id)).scalar_one())


async def test_another_owner_reads_and_changes_nothing():
    repo, sid = PgSessionsRepo(), _row()
    assert await repo.find_by_id(sid, OTHER) is None
    assert await repo.archive(sid, OTHER) is False
    assert await repo.set_props(sid, OTHER, question="Чужое") is False
    assert await repo.set_photo_url(sid, "https://example.invalid/x.jpg", OTHER) is False
    assert await repo.set_session_summary(sid, "чужое", OTHER) is False
    assert await repo.set_theme_summary(sid, "чужое", OTHER) is False
    assert await repo.set_subject([sid], 1, OTHER) == 0
    mine = await repo.find_by_id(sid, MARK)
    assert mine is not None and mine.question == "Пончик"


async def test_the_owner_changes_their_own_row():
    repo, sid = PgSessionsRepo(), _row()
    assert await repo.set_props(sid, MARK, question="Тучка") is True
    assert await repo.set_photo_url(sid, "https://example.invalid/x.jpg", MARK) is True
    await repo.update_interpretation(sid, "толкование", "коротко", MARK)
    await repo.update_cards(sid, "The Sun", None, MARK)
    await repo.update_summary(sid, "саммари", MARK)
    assert (await repo.find_by_id(sid, MARK)).question == "Тучка"
    assert await repo.archive(sid, MARK) is True


async def test_a_barter_reply_on_a_reading_looks_it_up_as_the_owner():
    """A reply under a reading card finds the reading by number, with the owner (review of #734)."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch
    from arcana.handlers import barter_prompt

    msg = MagicMock()
    msg.reply_to_message.from_user.is_bot = True
    find = patch.object(PgSessionsRepo, "find_by_id", autospec=True, return_value=SimpleNamespace(question="Пончик"))
    with patch("core.message_pages.get_message_page", AsyncMock(return_value={"page_id": "7", "page_type": "session", "bot": "arcana"})), \
         find as found, patch.object(barter_prompt, "_list_barter_for_group", AsyncMock(return_value=[])) as items:
        await barter_prompt.handle_reply_text(msg, "отдала свечи", user_id=MARK)
    assert found.await_args.args[1:] == ("7", MARK)
    items.assert_awaited_once_with("Пончик", MARK)
