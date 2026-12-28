"""The places of Arcana's map: read only, the owner's rows only, little at a time (ADR-0083)."""
import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from arcana import look
from arcana.deeds import clients, grimoire, rituals, sessions, works

OWNER, OTHER = "u-look", "u-look-other"


async def _seed(owner: str, mark: str) -> None:
    _, client_id, _ = await clients.create(owner, name=f"Тестана {mark}", request=f"запрос {mark}")
    await sessions.save(user_id=owner, date="2026-11-18T10:00:00+03:00", title=f"вопрос {mark}", question=f"вопрос {mark}",
                        cards="The Fool", interpretation=f"трактовка {mark}", amount=0, paid=0, session_type="Клиентский",
                        client_id=client_id, deck="Уэйт")
    await rituals.save(user_id=owner, date="2026-11-18", name=f"ритуал {mark}", ritual_type="Клиентский",
                       client_id=client_id, amount=100, paid=40, notes=f"заметка {mark}")
    await works.add(user_id=owner, title=f"работа {mark}", deadline=datetime(2026, 11, 20, tzinfo=timezone.utc),
                    client_id=client_id)
    await grimoire.record(user_id=owner, title=f"рецепт {mark}", category="📝 Заметка", text=f"текст {mark}")


@pytest.fixture(scope="module", autouse=True)
def seeded():
    import asyncio

    async def both():
        await _seed(OWNER, "свой")
        await _seed(OTHER, "чужой")
    asyncio.run(both())


@pytest.mark.parametrize("place,seen", [
    ("clients", "Тестана свой"), ("readings", "вопрос свой"), ("rituals", "ритуал свой"),
    ("works", "работа свой"), ("grimoire", "рецепт свой"),
])
@pytest.mark.asyncio
async def test_a_place_shows_the_owner_and_nobody_else(place, seen):
    out = await look.run(OWNER, place)
    assert seen in out and "чужой" not in out
    assert seen in await look.run(OWNER, place, "свой") and "чужой" not in await look.run(OWNER, place, "свой")
    assert await look.run(OWNER, place, "чужой") == look.NOTHING


@pytest.mark.asyncio
async def test_the_text_of_a_card_comes_only_by_the_name():
    assert "запрос" not in await look.run(OWNER, "clients")
    assert "запрос свой" in await look.run(OWNER, "clients", "Тестана")
    assert "трактовка" not in await look.run(OWNER, "readings", "свой")
    assert await look.run(OWNER, "clients", "%") == look.NOTHING          # a sign of LIKE is just a sign


@pytest.mark.asyncio
async def test_money_is_sums_without_names():
    out = json.loads(await look.run(OWNER, "money", "2026-11"))
    assert out["income_month"] == 40 and out["debt_money"] == 60
    assert "Тестана" not in json.dumps(out, ensure_ascii=False)
    assert await look.run(OWNER, "money", "ноябрь") == look.FAILED


@pytest.mark.asyncio
async def test_bounds_and_refusals():
    assert await look.run("", "clients") == look.FAILED
    assert await look.run(OWNER, "memory") == look.UNKNOWN
    assert len(await look.run(OWNER, "readings", cap=60)) == 60
    with patch.object(look, "ROWS", 0):
        assert "уточни" in await look.run(OWNER, "clients")
    with patch("core.llm_fallback.on_backup", return_value=True):
        assert await look.run(OWNER, "clients") == look.NOT_ON_BACKUP


def test_these_places_are_not_on_the_map_of_nexus():
    from core import module_map
    assert not {p.code for p in look.PLACES} & {p.code for p in module_map.places()}


@pytest.mark.asyncio
async def test_done_works_do_not_push_the_open_one_out_and_the_gist_is_not_given():
    owner = "u-look-order"
    old = await works.add(user_id=owner, title="Пробий старая", deadline=datetime(2026, 1, 5, tzinfo=timezone.utc))
    await works.done(owner, old.work_id, tg_id=1)
    await works.add(user_id=owner, title="Пробий открытая", deadline=datetime(2026, 12, 5, tzinfo=timezone.utc))
    with patch.object(look, "ROWS", 1):
        out = await look.run(owner, "works", "Пробий")
    assert "открытая" in out and "старая" not in out
    await sessions.save(user_id=owner, date="2026-11-19T10:00:00+03:00", title="в", question="в", cards="The Fool",
                        interpretation="т", triplet_summary="суть ответа", amount=0, paid=0, session_type="Личный")
    assert "суть ответа" not in await look.run(owner, "readings")
