"""#367: when a write finds no card, the bot says so and never «готово»."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from arcana.repos.clients_repo import NOT_SAVED, ClientsRepo

MINE, THEIRS = "owner-saved-a", "owner-saved-b"


async def test_a_write_tells_whether_it_landed():
    repo = ClientsRepo()
    cid = await repo.add(name="Пончик Запись", user_id=THEIRS)
    assert await repo.update_profile(cid, user_id=MINE, notes="x") is False
    assert await repo.update_object_photos(cid, "u | n", user_id=MINE) is False
    assert await repo.update_profile(cid, user_id=THEIRS, notes="x") is True


async def test_a_reply_to_a_card_that_is_not_there_says_so():
    from core.reply_update import apply_updates, format_applied, reply_head

    cid = await ClientsRepo().add(name="Рыжик Ответ", user_id=THEIRS)
    applied = await apply_updates(cid, "client", None, {"notes": "про переезд"}, user_id=MINE)

    assert reply_head(applied) == ""
    assert await format_applied(applied) == NOT_SAVED


async def test_collected_contacts_that_did_not_land_are_not_reported_as_saved():
    from arcana.handlers import clients

    cid = await ClientsRepo().add(name="Тучка Кнопка", user_id=THEIRS)
    callback = MagicMock()
    callback.data = "client_done:1"
    callback.from_user.id = 1
    callback.answer = AsyncMock()
    callback.message.edit_text = AsyncMock()
    from arcana.pending_clients import save_pending_client
    await save_pending_client(1, {"page_id": cid, "name": "Тучка Кнопка", "user_id": MINE})

    await clients.cb_done(callback, user_id=MINE)

    callback.message.edit_text.assert_awaited_once_with(NOT_SAVED)
