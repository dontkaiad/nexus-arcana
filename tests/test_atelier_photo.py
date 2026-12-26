"""tests/test_atelier_photo.py — an item from a photo in Nexus (#349): recognition here, the thing and its picture in the
Atelier (a fake one). The model is never called."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core import atelier
from core.atelier import recognize
from core.atelier.api import ApiAtelier
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

MARK = OWNER


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    """The Atelier behind the handlers: what was written is in `.items`."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    fake = FakeAtelier()
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport))
    yield fake
    atelier.set_gateway(None)


def test_description_is_checked_by_code():
    raw = '```json\n{"is_item": true, "type": "shoes", "name": " Ботинки  на шнуровке ", "brand": "", ' \
          '"color": "чёрный", "material": null, "seasons": ["winter", "monsoon", "autumn"]}\n```'
    assert recognize.parse_description(raw) == {
        "type": "shoes", "name": "Ботинки на шнуровке", "brand": None, "color": "чёрный", "material": None,
        "seasons": ["winter", "autumn"], "trust": "ai_generated"}
    assert recognize.parse_description('{"is_item": true, "type": "spaceship", "name": ""}')["name"] == "Одежда"
    assert recognize.parse_description('{"is_item": false}') is None
    assert recognize.parse_description("не json") is None


def test_describe_sends_the_caption_as_a_hint():
    answer = '{"is_item": true, "type": "clothing", "name": "Косуха", "seasons": []}'
    with patch("core.claude_client.ask_claude_vision", AsyncMock(return_value=answer)) as vision:
        import asyncio
        item = asyncio.run(recognize.describe(b"img", hint="в ателье, косуха"))
    assert item["name"] == "Косуха"
    kw = vision.await_args.kwargs
    assert "Подпись Кай к фото: в ателье, косуха" in kw["prompt"] and kw["temperature"] == 0
    assert "role" not in kw                                   # the vision role: photos are what it is for


# ── Nexus: a photo of a thing → an item ──────────────────────────────────────

def test_caption_trigger():
    from nexus.handlers import atelier_photo as h
    assert h.wants_atelier("в ателье") and h.wants_atelier("Гардероб: куртка") and h.wants_atelier("в вишлист")
    assert not h.wants_atelier("чек из магазина") and not h.wants_atelier(None) and not h.wants_atelier("ателье2")


def test_preview_escapes_what_the_model_wrote():
    from nexus.handlers import atelier_photo as h
    text = h.preview_text({"type": "shoes", "name": "<b>Ботинки</b>", "brand": None, "color": "хаки",
                           "material": None, "seasons": ["winter"]})
    assert "&lt;b&gt;Ботинки&lt;/b&gt;" in text and "обувь · хаки · зима" in text


def _callback(data: str, uid: int = 1):
    cb = MagicMock()
    cb.data = data
    cb.from_user = SimpleNamespace(id=uid)
    cb.answer = AsyncMock()
    cb.message = MagicMock()
    cb.message.edit_text = AsyncMock()
    cb.message.answer = AsyncMock()
    cb.bot = MagicMock()
    cb.bot.get_file = AsyncMock(return_value=SimpleNamespace(file_path="p"))
    cb.bot.download_file = AsyncMock(return_value=SimpleNamespace(read=lambda: b"\xff\xd8img"))
    return cb


@pytest.mark.asyncio
async def test_nexus_writes_only_after_the_button(cloud, monkeypatch):
    from core import pending_kv
    from nexus.handlers import atelier_photo as h

    msg = MagicMock()
    msg.from_user = SimpleNamespace(id=1)
    msg.answer = AsyncMock()
    msg.bot = _callback("x").bot
    seen = {"is_item": True, "type": "clothing", "name": "Бомбер А", "color": "хаки", "seasons": ["autumn"]}
    with patch("core.claude_client.ask_claude_vision", AsyncMock(return_value=json.dumps(seen))):
        await h.start(msg, MARK, "file-1", "в ателье")
    assert cloud.items == []                                           # the preview writes nothing
    assert msg.answer.await_args.kwargs["reply_markup"] is not None

    cb = _callback("atelier_photo_wishlist")
    await h.on_save(cb)
    [item] = cloud.items
    assert (item["name"], item["color"]) == ("Бомбер А", "хаки")
    assert "в вишлист" in cb.message.edit_text.await_args.args[0]
    assert pending_kv.get(1, h._PK_PREVIEW) is None

    again = _callback("atelier_photo_owned")
    await h.on_save(again)                                             # a second tap finds nothing to save
    again.answer.assert_awaited_once()
    assert len(cloud.items) == 1


@pytest.mark.asyncio
async def test_a_picture_the_atelier_did_not_keep_is_said(cloud):
    from core import pending_kv
    from nexus.handlers import atelier_photo as h

    cloud.keeps_photos = False
    pending_kv.save(2, h._PK_PREVIEW, {"file_id": "f", "user_id": MARK,
                                       "item": {"type": "shoes", "name": "Ботинки Б", "trust": "ai_generated"}})
    cb = _callback("atelier_photo_owned", uid=2)
    await h.on_save(cb)
    assert [i["name"] for i in cloud.items] == ["Ботинки Б"]
    assert "Фото не сохранилось" in cb.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_a_photo_that_is_not_a_receipt_offers_the_atelier():
    from core import pending_kv
    from nexus import nexus_bot
    from nexus.handlers import atelier_photo as h

    msg = MagicMock()
    msg.from_user = SimpleNamespace(id=3)
    msg.caption = None
    msg.photo = [SimpleNamespace(file_id="file-3")]
    msg.answer = AsyncMock()
    msg.bot = _callback("x").bot
    with patch("core.vision.parse_receipt", AsyncMock(return_value=None)), \
         patch("nexus.handlers.utils.react", AsyncMock()):
        await nexus_bot.handle_photo(msg, user_id=MARK)
    assert msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "atelier_photo_offer"
    assert pending_kv.pop(3, h._PK_OFFER) == {"file_id": "file-3", "user_id": MARK}


@pytest.mark.asyncio
async def test_a_captioned_photo_skips_the_receipt_parser():
    from nexus import nexus_bot
    from nexus.handlers import atelier_photo as h

    msg = MagicMock()
    msg.caption = "в гардероб"
    msg.photo = [SimpleNamespace(file_id="file-4")]
    receipt = AsyncMock(return_value=None)
    with patch("core.vision.parse_receipt", receipt), patch("nexus.handlers.utils.react", AsyncMock()), \
         patch.object(h, "start", AsyncMock()) as start:
        await nexus_bot.handle_photo(msg, user_id=MARK)
    receipt.assert_not_awaited()
    start.assert_awaited_once_with(msg, MARK, "file-4", "в гардероб")


@pytest.mark.asyncio
async def test_the_preview_names_a_similar_thing_already_there(cloud):
    from nexus.handlers import atelier_photo as h

    cloud.add_thing("Бомбер хаки", color="хаки")
    msg = MagicMock()
    msg.from_user = SimpleNamespace(id=1)
    msg.answer = AsyncMock()
    msg.bot = _callback("x").bot
    seen = {"is_item": True, "type": "clothing", "name": "Бомбер хаки", "color": "хаки"}
    with patch("core.claude_client.ask_claude_vision", AsyncMock(return_value=json.dumps(seen))):
        await h.start(msg, MARK, "file-1", "в ателье")
    text = msg.answer.await_args.args[0]
    assert "Похожее уже есть" in text and "«Бомбер хаки»" in text
    assert len(cloud.items) == 1                                       # still nothing written
    assert "Похожее" not in h.preview_text({"type": "shoes", "name": "Ботинки"}, [])
