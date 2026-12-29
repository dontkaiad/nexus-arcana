"""One «Вернуть» over the doors of the practice: kind and reference → outcome."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import practice_undo
from core.arcana_gate import clients, rituals, sessions, supplies, undo, works

OWNER, OTHER = "u-one-undo", "u-one-undo-other"


@pytest.mark.asyncio
async def test_each_kind_reaches_its_door_with_the_owner():
    doors = [(works, "undo", "work", "7", (OWNER, 7)), (rituals, "undo_save", "ritual", "7", (OWNER, 7)),
             (rituals, "undo_verdict", "ritual_verdict", "7", (OWNER, 7)),
             (sessions, "undo_verdict", "reading_verdict", "7", (OWNER, 7)),
             (supplies, "undo", "supplies", "3:5", (OWNER, 3, 5)),
             (rituals, "undo_write_off", "write_off", "3:5", (OWNER, 3, 5))]
    for door, name, kind, reference, wanted in doors:
        with patch.object(door, name, AsyncMock(return_value="partial")) as call:
            assert (await undo.take_back(OWNER, kind, reference)).outcome == "partial"
        call.assert_awaited_once_with(*wanted)
    with patch.object(clients, "undo", AsyncMock(return_value=("undone", "8"))):
        assert await undo.take_back(OWNER, "client", "1") == undo.Taken("undone", ["8"])
    with patch.object(sessions, "undo_save", AsyncMock(return_value=("undone", ["4", "5"]))):
        assert await undo.take_back(OWNER, "reading", "1") == undo.Taken("undone", ["4", "5"])


@pytest.mark.asyncio
async def test_a_bad_reference_an_unknown_kind_and_no_owner_find_nothing():
    for user, kind, reference in [(OWNER, "work", "x"), (OWNER, "work", "1:2"), (OWNER, "supplies", "1"),
                                  (OWNER, "money", "1"), ("", "work", "1")]:
        assert (await undo.take_back(user, kind, reference)).outcome == "not_found"
    assert undo.ref(12) == "12" and undo.ref(5, 3, 4) == "3:5"


@pytest.mark.asyncio
async def test_a_real_write_is_taken_back_only_by_its_owner():
    outcome, _, write_id = await clients.create(OWNER, name="Возвратия")
    assert outcome == "recorded"
    assert (await undo.take_back(OTHER, "client", undo.ref(write_id))).outcome == "not_found"
    assert (await undo.take_back(OWNER, "client", undo.ref(write_id))).outcome == "undone"
    assert (await undo.take_back(OWNER, "client", undo.ref(write_id))).outcome == "already_undone"


@pytest.mark.asyncio
async def test_a_partial_undo_is_said_as_before():
    query = MagicMock(data="supply_undo:3:5", answer=AsyncMock())
    with patch.object(supplies, "undo", AsyncMock(return_value="partial")):
        await practice_undo.press(query, OWNER, "supplies")
    query.answer.assert_awaited_once_with("Вернула не всё: что с тех пор меняли, оставила", show_alert=True)
