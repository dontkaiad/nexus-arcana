"""#367: a client is read and changed by id only by its owner; a new client gets the one who added it."""
from __future__ import annotations

from arcana.repos.clients_repo import ClientsRepo
from arcana.repos.pg_clients_repo import PgClientsRepo

MINE, THEIRS = "owner-clients-a", "owner-clients-b"


async def test_a_client_added_by_the_owner_is_theirs():
    repo = ClientsRepo()
    cid = await repo.add(name="Тучка Добавленная", contact="нет", user_id=MINE)
    assert (await repo.find_by_id(cid, user_id=MINE)).name == "Тучка Добавленная"
    assert [c.id for c in await repo.list_all(MINE)] == [cid]


async def test_somebody_elses_client_is_not_found_and_not_changed():
    repo = ClientsRepo()
    cid = await repo.add(name="Пончик Чужой", user_id=THEIRS)
    await repo.update_object_photos(cid, "https://example.org/a.jpg | свеча", user_id=THEIRS)

    assert await repo.find_by_id(cid, user_id=MINE) is None
    assert await repo.get_object_photos(cid, user_id=MINE) == ""
    await repo.update_profile(cid, user_id=MINE, notes="подменили")
    await repo.update_object_photos(cid, "", user_id=MINE)
    await repo.update_photo_url(cid, "https://example.org/b.jpg", user_id=MINE)

    kept = await repo.find_by_id(cid, user_id=THEIRS)
    assert not kept.notes and not kept.photo_url and kept.object_photos.startswith("https://example.org/a.jpg")


async def test_the_same_name_does_not_hand_out_somebody_elses_card():
    pg = PgClientsRepo()
    theirs = await pg.create("Рыжик Общий", user_id=THEIRS)
    mine = await pg.create("Рыжик Общий", user_id=MINE)
    assert mine != theirs
    assert await pg.create("Рыжик Общий", user_id=MINE) == mine


async def test_what_is_collected_in_the_chat_lands_on_the_owners_card():
    from arcana.handlers.clients import _update_notion

    repo = ClientsRepo()
    cid = await repo.add(name="Тучка Сбор", user_id=MINE)
    await _update_notion(cid, {"user_id": MINE, "request": "про переезд", "contacts": []})

    assert (await repo.find_by_id(cid, user_id=MINE)).request == "про переезд"
