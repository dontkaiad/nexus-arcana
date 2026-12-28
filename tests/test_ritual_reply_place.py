"""#363: reply «место лес» на карточку ритуала сохраняет место."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from arcana.repos.pg_rituals_repo import PgRitualsRepo
from core import reply_update as ru


def test_the_parser_is_asked_for_the_place():
    assert '"place"' in ru._RITUAL_REPLY_SYSTEM


async def test_a_known_place_is_saved():
    with patch.object(PgRitualsRepo, "set_props", AsyncMock(return_value=True)) as saved:
        applied = await ru.apply_updates("5", "ritual", None, {"place": "лес"}, user_id="u1")
    assert applied == {"Место": "лес"}
    saved.assert_awaited_once_with("5", "u1", place="лес")


async def test_an_unknown_place_is_named_not_swallowed():
    with patch.object(PgRitualsRepo, "set_props", AsyncMock()) as saved:
        applied = await ru.apply_updates("5", "ritual", None, {"place": "крыша"})
    saved.assert_not_awaited()
    text = await ru.format_applied(applied)
    assert "крыша" in text and "кладбище" in text


def test_the_repo_writes_the_place_by_its_code():
    from sqlalchemy import select

    from arcana.repos.rituals_tables import ritual_place, rituals
    from core.db import get_engine

    with get_engine().begin() as conn:
        rid = conn.execute(rituals.insert().values(title="тестовый ритуал 363", user_id="test-363").returning(rituals.c.id)).scalar_one()
    try:
        assert PgRitualsRepo()._set_props_sync(str(rid), {"place": "кладбище"}, "test-363") is True
        with get_engine().connect() as conn:
            code = conn.execute(select(ritual_place.c.code).join(rituals, rituals.c.place_id == ritual_place.c.id)
                                .where(rituals.c.id == rid)).scalar_one()
        assert code == "graveyard"
    finally:
        with get_engine().begin() as conn:
            conn.execute(rituals.delete().where(rituals.c.id == rid))
