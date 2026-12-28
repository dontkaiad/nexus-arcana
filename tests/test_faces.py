"""The stickers of the two bots (core/faces): now and then, silent, and never in the way of the words."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core import faces, manner


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(faces, "_sent", {})
    monkeypatch.setattr(faces, "_known", {})


def _bot(**kw):
    return SimpleNamespace(send_sticker=AsyncMock(**{"return_value": SimpleNamespace(sticker=SimpleNamespace(file_id="F1")), **kw}))


def test_every_face_is_a_sticker_telegram_takes():
    Image = pytest.importorskip("PIL.Image")
    for who, moments in faces.FACES.items():
        for name in {n for names in moments.values() for n in names}:
            path = faces._DIR / who / f"{name}.webp"
            assert path.stat().st_size <= 512 * 1024 and Image.open(path).size == (512, 512)
        assert set(moments) >= set(manner._WORDS) - {"nod"}


async def test_one_an_hour_for_each_bot_and_without_a_sound():
    bot = _bot()
    assert await faces.show(bot, 1, "nexus", "hello") is True
    assert await faces.show(bot, 1, "nexus", "laugh") is False
    assert await faces.show(bot, 1, "arcana", "hello") is True
    assert all(c.kwargs["disable_notification"] for c in bot.send_sticker.await_args_list)


async def test_under_an_advice_there_is_always_one():
    bot = _bot()
    assert [await faces.show(bot, 1, "nexus", "tip") for _ in range(3)] == [True] * 3


async def test_a_picture_is_uploaded_once():
    bot = _bot()
    await faces.show(bot, 1, "nexus", "hello")
    faces._sent.clear()
    await faces.show(bot, 1, "nexus", "hello")
    assert bot.send_sticker.await_args.args[1] == "F1"


async def test_a_sticker_that_did_not_go_hurts_nothing_and_does_not_count():
    assert await faces.show(_bot(side_effect=RuntimeError), 1, "nexus", "hello") is False
    assert await faces.show(_bot(), 1, "nexus", "hello") is True


async def test_no_face_for_an_unknown_moment():
    bot = _bot()
    assert await faces.show(bot, 1, "arcana", "lost") is False
    bot.send_sticker.assert_not_awaited()
