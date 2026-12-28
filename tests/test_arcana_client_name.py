"""A record is tied to a client only by the name or a known variant of it, in any case; a part of a name is asked."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.deeds import clients as deeds
from arcana.handlers import client_photo, new_client
from arcana.pending_client_photo import delete as drop_photo, get as get_photo, save as save_photo
from core import name_case

OWNER, OTHER = "u-client-name", "u-client-name-other"


@pytest.mark.parametrize("said,card", [
    ("Тестане", "Тестана"), ("Тестану", "Тестана"), ("Тестаной", "Тестана"), ("Марией", "Мария"), ("Дарье", "Дарья"),
    ("Игоря", "Игорь"), ("Андрея", "Андрей"), ("Олегом", "Олег"), ("Павла", "Павел"), ("Уле", "Уля"),
    ("Петровой", "Петрова"), ("Тестаны Пробиной", "Тестана Пробина"), ("Тестана", "Тестане"),
])
def test_another_case_is_the_same_name(said, card):
    assert name_case.same_name(said, card)


@pytest.mark.parametrize("said,card", [
    ("Ан", "Анна"), ("Ани", "Анна"), ("Тест", "Тестана"), ("Тестана", "Тестана Пробина"), ("Олеся", "Олег"),
    ("Маша", "Мария"), ("", "Анна"),
])
def test_a_part_or_a_nickname_is_another_name(said, card):
    assert not name_case.same_name(said, card)


@pytest.mark.asyncio
async def test_find_takes_the_whole_name_and_similar_offers_the_rest():
    _, long_id, _ = await deeds.create(OWNER, name="Пробия Тестова")
    _, short_id, _ = await deeds.create(OWNER, name="Тестанна")
    await deeds.create(OTHER, name="Чужана")

    assert (await deeds.find(OWNER, "Пробии Тестовой")).id == long_id
    for part in ("Пробия", "Тестан", "Чужана"):
        assert await deeds.find(OWNER, part) is None
    assert [c.id for c in await deeds.similar(OWNER, "Пробию")][0] == long_id        # the part of a name, first
    assert [c.id for c in await deeds.similar(OWNER, "Тестан")][0] == short_id
    assert await deeds.similar(OWNER, "Чужана") == []


@pytest.mark.asyncio
async def test_a_known_variant_is_the_linked_person_of_the_same_owner():
    from sqlalchemy import insert, update
    from arcana.repos.clients_tables import clients
    from core.db import get_engine
    from core.repos.people_tables import people

    _, card_id, _ = await deeds.create(OWNER, name="Вариана")
    with get_engine().begin() as c:
        person = c.execute(insert(people).values(user_id=OWNER, name="Вариана", aliases=["Ника Пробная"])
                           .returning(people.c.id)).scalar_one()
        c.execute(update(clients).where(clients.c.id == int(card_id), clients.c.user_id == OWNER).values(person_id=person))
    assert (await deeds.find(OWNER, "Нике Пробной")).id == card_id
    assert await deeds.find(OWNER, "Ника") is None


@pytest.mark.asyncio
async def test_two_cards_that_fit_are_asked():
    await deeds.create(OWNER, name="Валентин")
    await deeds.create(OWNER, name="Валентина")
    assert (await deeds.find(OWNER, "Валентина")).name == "Валентина"       # the literal name wins
    assert await deeds.find(OWNER, "Валентину") is None                     # hers or his: asked
    msg = MagicMock(answer=AsyncMock())
    msg.from_user.id = 5
    await new_client.ask(msg, "Валентину", user_id=OWNER, kind="ritual", payload={})
    assert "несколько" in msg.answer.await_args.args[0]


def _msg(uid: int):
    m = MagicMock(answer=AsyncMock())
    m.from_user.id = uid
    return m


def _press(msg, index: int):
    call = MagicMock(answer=AsyncMock())
    call.data = [b for row in msg.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row][index].callback_data
    call.from_user.id = msg.from_user.id
    call.message = msg
    call.message.edit_reply_markup = AsyncMock()
    return call


@pytest.mark.asyncio
async def test_a_photo_for_a_new_name_asks_and_makes_no_card():
    msg = _msg(77)
    await save_photo(77, {"step": "await_name"})
    assert await client_photo.handle_pending_text(msg, "Фотина", OWNER) is True
    assert "Завести клиента?" in msg.answer.await_args.args[0]
    assert await deeds.find(OWNER, "Фотина") is None and await get_photo(77) is None

    with patch.object(new_client, "message_as_actor", lambda call: call.message):
        await new_client.cb_new_client(_press(msg, 0))                    # «Завести · платный»
    card = await deeds.find(OWNER, "Фотина")
    assert card and (await get_photo(77))["client_id"] == card.id
    assert "Пришли фото" in msg.answer.await_args.args[0]
    await drop_photo(77)
