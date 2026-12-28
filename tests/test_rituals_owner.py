"""#367: a ritual is read and changed by number only by its owner. Made-up owners, a real database."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from arcana.repos.pg_rituals_repo import PgRitualsRepo
from arcana.repos.rituals_tables import rituals
from core.db import get_engine

MARK = "test-rituals-owner"
OTHER = "someone-else"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        c.execute(delete(rituals).where(rituals.c.user_id == MARK))


async def test_another_owner_reads_and_changes_nothing():
    repo = PgRitualsRepo()
    rid = str((await repo.create(name="Свеча для Тучки", date="", user_id=MARK)).id)
    assert await repo.find_by_id(rid, OTHER) is None
    assert await repo.set_props(rid, OTHER, notes="чужое") is False
    assert await repo.update_photo_url(rid, "https://example.invalid/x.jpg", OTHER) is False
    assert await repo.mark_consumables_written_off(rid, OTHER) is False
    assert await repo.delete(rid, OTHER) is False
    assert await repo.set_props(rid, MARK, notes="своё") is True
    assert (await repo.find_by_id(rid, MARK)).notes == "своё"


async def test_a_barter_reply_on_a_ritual_looks_it_up_as_the_owner():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch
    from arcana.handlers import barter_prompt

    msg = MagicMock()
    msg.reply_to_message.from_user.is_bot = True
    with patch("core.message_pages.get_message_page", AsyncMock(return_value={"page_id": "7", "page_type": "ritual", "bot": "arcana"})), \
         patch.object(PgRitualsRepo, "find_by_id", autospec=True, return_value=SimpleNamespace(name="Пончик")) as found, \
         patch.object(barter_prompt, "_list_barter_for_group", AsyncMock(return_value=[])):
        await barter_prompt.handle_reply_text(msg, "отдала свечи", user_id=MARK)
    assert found.await_args.args[1:] == ("7", MARK)
