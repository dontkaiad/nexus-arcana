"""tests/test_clients_photo.py — фото клиентов через TG бота.

Покрываем:
 1. /client_photo переводит в await_name.
 2. await_name + имя известного клиента → await_photo (новое имя: вопрос, test_arcana_client_name).
 3. await_photo + фото → cloudinary_upload + update_page("Фото", url).
 4. Reply на bot-сообщение клиента → await_confirm + ✅ → upload.
"""
from __future__ import annotations

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def _isolate_pending_dbs(monkeypatch, tmp_path):
    """Прокидываем pending sqlite в tmp_path, чтобы тесты не лапали реальную БД."""

    from arcana import pending_client_photo as pcp

    db_file = tmp_path / "pending_client_photo.db"
    monkeypatch.setattr(pcp, "DB_PATH", str(db_file))
    yield


@pytest.mark.asyncio
async def test_command_sets_await_name():
    from arcana.handlers.client_photo import cmd_client_photo
    from arcana.pending_client_photo import get as get_pending

    msg = MagicMock()
    msg.from_user.id = 42
    msg.chat.id = 100
    msg.reply_to_message = None
    msg.answer = AsyncMock()
    await cmd_client_photo(msg)
    state = await get_pending(42)
    assert state and state["step"] == "await_name"
    msg.answer.assert_awaited()


@pytest.mark.asyncio
async def test_await_name_of_a_known_client_advances():
    from arcana.handlers.client_photo import handle_pending_text
    from arcana.pending_client_photo import get as get_pending, save as save_pending

    await save_pending(42, {"step": "await_name"})
    msg = MagicMock()
    msg.from_user.id = 42
    msg.answer = AsyncMock()
    card = MagicMock(id="cli-1")
    card.name = "Нюша"
    with patch("core.arcana_gate.clients.find", AsyncMock(return_value=card)):
        handled = await handle_pending_text(msg, "Нюша")
    assert handled is True
    state = await get_pending(42)
    assert state["step"] == "await_photo"
    assert state["client_id"] == "cli-1"
    assert state["client_name"] == "Нюша"


@pytest.mark.asyncio
async def test_await_photo_uploads_and_writes_pg():
    from arcana.handlers.client_photo import handle_pending_photo
    from arcana.pending_client_photo import get as get_pending, save as save_pending

    await save_pending(7, {
        "step": "await_photo",
        "client_id": "7777",
        "client_name": "Нюша",
    })

    photo = MagicMock()
    photo.file_id = "tg-file-id"

    file_obj = MagicMock()
    file_obj.file_path = "photos/cli.jpg"

    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    bio = BytesIO(b"fakejpgbytes")
    bot.download_file = AsyncMock(return_value=bio)

    msg = MagicMock()
    msg.from_user.id = 7
    msg.chat.id = 100
    msg.bot = bot
    msg.photo = [photo]
    msg.reply_to_message = None
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.cloudinary_upload",
               AsyncMock(return_value="https://res.cloudinary.com/x/y.jpg")) as cu, \
         patch("arcana.repos.pg_clients_repo.PgClientsRepo.update_profile",
               AsyncMock(return_value=True)) as up:
        handled = await handle_pending_photo(msg)
    assert handled is True
    cu.assert_awaited_once()
    assert cu.await_args.kwargs["folder"] == "arcana-clients"
    up.assert_awaited_once()
    # state очищен
    assert await get_pending(7) is None


@pytest.mark.asyncio
async def test_create_client_with_photo_in_one_message():
    """text+photo за один сабмит: handle_add_client создаёт клиента и
    auto-attach помещает Cloudinary URL в Notion поле «Фото»."""
    from arcana.handlers import clients as cmod

    photo = MagicMock()
    photo.file_id = "tg-cap-photo"

    file_obj = MagicMock()
    file_obj.file_path = "p/x.jpg"
    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    bot.download_file = AsyncMock(return_value=BytesIO(b"j"))

    bot_msg = MagicMock()
    bot_msg.chat.id = 111
    bot_msg.message_id = 222

    msg = MagicMock()
    msg.from_user.id = 17
    msg.chat.id = 111
    msg.bot = bot
    msg.photo = [photo]
    msg.answer = AsyncMock(return_value=bot_msg)

    with patch.object(cmod, "ask_claude",
                      AsyncMock(return_value='{"name":"Нюша","contact":"@m","request":"финансы"}')), \
         patch.object(cmod._repo, "find", AsyncMock(return_value=None)), \
         patch("arcana.deeds.clients._repo.record", AsyncMock(return_value=("42", 1))), \
         patch("arcana.handlers.client_photo.cloudinary_upload",
               AsyncMock(return_value="https://cdn/x.jpg")) as cu, \
         patch("arcana.repos.pg_clients_repo.PgClientsRepo.update_profile",
               AsyncMock(return_value=True)) as up, \
         patch("arcana.handlers.clients.save_pending_client", AsyncMock(return_value=None), create=True):
        await cmod.handle_add_client(msg, "новый клиент Нюша, тема финансы", user_id="u1")

    cu.assert_awaited_once()
    assert cu.await_args.kwargs["folder"] == "arcana-clients"
    up.assert_awaited_once()


@pytest.mark.asyncio
async def test_reply_with_photo_in_60s_skips_confirmation(tmp_path, monkeypatch):
    """Reply фото на сообщение бота с свежим (<60s) page_type='client' →
    сразу attach без подтверждения."""
    import time as _time
    from arcana.handlers.client_photo import handle_pending_photo

    photo = MagicMock()
    photo.file_id = "tg-reply-photo"

    file_obj = MagicMock()
    file_obj.file_path = "p/r.jpg"
    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    bot.download_file = AsyncMock(return_value=BytesIO(b"j"))

    reply_msg = MagicMock()
    reply_msg.message_id = 555
    reply_msg.from_user.is_bot = True

    msg = MagicMock()
    msg.from_user.id = 19
    msg.chat.id = 111
    msg.bot = bot
    msg.reply_to_message = reply_msg
    msg.photo = [photo]
    msg.caption = None
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.get_message_page",
               AsyncMock(return_value={
                   "page_id": "100",
                   "page_type": "client",
                   "bot": "arcana",
                   "created_at": _time.time() - 10,  # 10 сек назад
               })), \
         patch("arcana.handlers.client_photo.cloudinary_upload",
               AsyncMock(return_value="https://cdn/r.jpg")) as cu, \
         patch("arcana.repos.pg_clients_repo.PgClientsRepo.update_profile",
               AsyncMock(return_value=True)) as up:
        handled = await handle_pending_photo(msg)
    assert handled is True
    cu.assert_awaited_once()
    up.assert_awaited_once()
    # подтверждения не было
    msg.answer.assert_not_called()


@pytest.mark.asyncio
async def test_reply_with_photo_after_60s_still_asks_confirmation():
    """Старая ветка с подтверждением: создание давно (>60s) → запрос подтверждения."""
    import time as _time
    from arcana.handlers.client_photo import handle_pending_photo

    photo = MagicMock()
    photo.file_id = "tg-old-photo"

    reply_msg = MagicMock()
    reply_msg.message_id = 777
    reply_msg.from_user.is_bot = True

    msg = MagicMock()
    msg.from_user.id = 21
    msg.chat.id = 111
    msg.reply_to_message = reply_msg
    msg.photo = [photo]
    msg.caption = None
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.get_message_page",
               AsyncMock(return_value={
                   "page_id": "cli-old",
                   "page_type": "client",
                   "bot": "arcana",
                   "created_at": _time.time() - 600,  # 10 минут назад
               })):
        handled = await handle_pending_photo(msg)
    assert handled is True
    # Подтверждение запрошено
    msg.answer.assert_awaited()


@pytest.mark.asyncio
async def test_reply_photo_with_caption_goes_to_client_objects():
    """Reply фото с caption на сообщение клиента — caption становится note,
    фото пишется в «Фото объектов», а НЕ в аватар."""
    import time as _time
    from arcana.handlers.client_photo import handle_pending_photo

    photo = MagicMock()
    photo.file_id = "tg-cap-obj"

    file_obj = MagicMock()
    file_obj.file_path = "p/o.jpg"
    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    bot.download_file = AsyncMock(return_value=BytesIO(b"o"))

    reply_msg = MagicMock()
    reply_msg.message_id = 999
    reply_msg.from_user.is_bot = True

    msg = MagicMock()
    msg.from_user.id = 51
    msg.chat.id = 111
    msg.bot = bot
    msg.reply_to_message = reply_msg
    msg.photo = [photo]
    msg.caption = "Игорь, начальник, ДР 5 марта"
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.get_message_page",
               AsyncMock(return_value={
                   "page_id": "200", "page_type": "client",
                   "bot": "arcana", "created_at": _time.time() - 5,
               })), \
         patch("arcana.handlers.client_photo.cloudinary_upload",
               AsyncMock(return_value="https://cdn/obj.jpg")) as cu, \
         patch("arcana.repos.pg_clients_repo.PgClientsRepo.get_object_photos",
               AsyncMock(return_value="https://old/x.jpg")), \
         patch("arcana.repos.pg_clients_repo.PgClientsRepo.update_profile",
               AsyncMock(return_value=True)) as up:
        handled = await handle_pending_photo(msg)
    assert handled is True
    assert cu.await_args.kwargs["folder"] == "arcana-client-objects"
    up.assert_awaited_once()
    call_kwargs = up.await_args.kwargs
    new_raw = call_kwargs.get("object_photos") or ""
    assert "https://cdn/obj.jpg" in new_raw
    assert "https://old/x.jpg" in new_raw


@pytest.mark.asyncio
async def test_reply_with_photo_on_ritual_attaches_immediately():
    """Reply фото на сообщение бота с page_type='ritual' → сразу attach."""
    import time as _time
    from arcana.handlers.client_photo import handle_pending_photo

    photo = MagicMock()
    photo.file_id = "tg-rit-photo"

    file_obj = MagicMock()
    file_obj.file_path = "p/r.jpg"
    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    bot.download_file = AsyncMock(return_value=BytesIO(b"r"))

    reply_msg = MagicMock()
    reply_msg.message_id = 333
    reply_msg.from_user.is_bot = True

    msg = MagicMock()
    msg.from_user.id = 33
    msg.chat.id = 111
    msg.bot = bot
    msg.reply_to_message = reply_msg
    msg.photo = [photo]
    msg.caption = None
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.get_message_page",
               AsyncMock(return_value={
                   "page_id": "42", "page_type": "ritual",
                   "bot": "arcana", "created_at": _time.time() - 5,
               })), \
         patch("arcana.handlers.client_photo.cloudinary_upload",
               AsyncMock(return_value="https://cdn/r.jpg")) as cu, \
         patch("asyncio.to_thread", AsyncMock(return_value=None)):
        handled = await handle_pending_photo(msg)
    assert handled is True
    assert cu.await_args.kwargs["folder"] == "arcana-rituals"


@pytest.mark.asyncio
async def test_analyze_image_call_signature_correct():
    """Регрессия для bug TypeError: analyze_image() got multiple values for 'prompt'.
    Теперь вызов идёт через ask_claude_vision(prompt, image_b64, system=…)."""
    from arcana.handlers.clients import handle_client_photo_input
    from arcana.pending_clients import save_pending_client, get_pending_client

    msg = MagicMock()
    msg.from_user.id = 71
    msg.answer = AsyncMock()
    await save_pending_client(71, {"step": "collecting", "page_id": "cli-71",
                                    "name": "Нюша", "contacts": [], "request": "", "notes": ""})
    captured: dict = {}

    async def fake_vision(prompt, image_b64, system="", temperature=None):
        captured["prompt"] = prompt
        captured["image_b64"] = image_b64
        captured["system"] = system
        return '{"contacts":[],"name":"Нюша"}'

    with patch("arcana.handlers.clients.ask_claude_vision", AsyncMock(side_effect=fake_vision)), \
         patch("arcana.handlers.clients._update_notion", AsyncMock(return_value=(True, 0))):
        await handle_client_photo_input(msg, "BASE64DATA",
                                         await get_pending_client(71))
    assert captured["image_b64"] == "BASE64DATA"
    assert "контакт" in captured["prompt"].lower() or "извлеки" in captured["prompt"].lower()
    assert captured["system"]  # передан VISION_CONTACT


@pytest.mark.asyncio
async def test_birthday_written_directly_when_absent():
    """#102: ДР пусто → новое значение пишется сразу, без вопроса."""
    from arcana.handlers.clients import handle_client_photo_input
    from arcana.pending_clients import save_pending_client, get_pending_client

    msg = MagicMock(); msg.from_user.id = 72; msg.answer = AsyncMock()
    await save_pending_client(72, {"step": "collecting", "page_id": "cli-72",
                                    "name": "Уля", "contacts": [], "request": "", "notes": ""})
    with patch("arcana.handlers.clients.ask_claude_vision",
               AsyncMock(return_value='{"contacts":[],"birthday":"1990-05-01"}')), \
         patch("arcana.handlers.clients._update_notion", AsyncMock(return_value=(True, 0))):
        await handle_client_photo_input(msg, "B64", await get_pending_client(72))

    assert (await get_pending_client(72))["birthday"] == "1990-05-01"
    assert msg.answer.await_count == 1  # только карточка, вопроса нет


@pytest.mark.asyncio
async def test_birthday_conflict_asks_before_overwrite():
    """#102: ДР отличается от сохранённого → не перезаписываем, шлём кнопки."""
    from arcana.handlers.clients import handle_client_photo_input, cb_bday_yes, cb_bday_no
    from arcana.pending_clients import save_pending_client, get_pending_client

    msg = MagicMock(); msg.from_user.id = 73; msg.answer = AsyncMock()
    await save_pending_client(73, {"step": "collecting", "page_id": "cli-73",
                                    "name": "Уля", "birthday": "1990-05-01",
                                    "contacts": [], "request": "", "notes": ""})
    with patch("arcana.handlers.clients.ask_claude_vision",
               AsyncMock(return_value='{"contacts":[],"birthday":"1991-06-02"}')), \
         patch("arcana.handlers.clients._update_notion", AsyncMock(return_value=(True, 0))):
        await handle_client_photo_input(msg, "B64", await get_pending_client(73))

    state = await get_pending_client(73)
    assert state["birthday"] == "1990-05-01"          # НЕ перезаписано
    assert state["birthday_new"] == "1991-06-02"      # отложено до ответа
    assert msg.answer.await_count == 2                # карточка + вопрос
    kb = msg.answer.await_args_list[1].kwargs["reply_markup"]
    cbs = {b.callback_data for row in kb.inline_keyboard for b in row}
    assert cbs == {"client_bday_yes:73", "client_bday_no:73"}

    # ✅ Обновить
    cb = MagicMock(); cb.data = "client_bday_yes:73"; cb.from_user.id = 73
    cb.answer = AsyncMock(); cb.message.edit_text = AsyncMock()
    with patch("arcana.handlers.clients._update_notion", AsyncMock(return_value=(True, 0))):
        await cb_bday_yes(cb)
    upd = await get_pending_client(73)
    assert upd["birthday"] == "1991-06-02" and not upd.get("birthday_new")


@pytest.mark.asyncio
async def test_birthday_conflict_keep_old():
    from arcana.handlers.clients import cb_bday_no
    from arcana.pending_clients import save_pending_client, get_pending_client

    await save_pending_client(74, {"step": "collecting", "birthday": "2000-01-01",
                                    "birthday_new": "2001-02-02"})
    cb = MagicMock(); cb.data = "client_bday_no:74"; cb.from_user.id = 74
    cb.answer = AsyncMock(); cb.message.edit_text = AsyncMock()
    await cb_bday_no(cb)
    st = await get_pending_client(74)
    assert st["birthday"] == "2000-01-01" and not st.get("birthday_new")


@pytest.mark.asyncio
async def test_reply_with_photo_starts_confirm_flow():
    from arcana.handlers.client_photo import handle_pending_photo
    from arcana.pending_client_photo import get as get_pending

    photo = MagicMock()
    photo.file_id = "tg-file-id"

    reply_msg = MagicMock()
    reply_msg.message_id = 555
    reply_msg.from_user.is_bot = True

    msg = MagicMock()
    msg.from_user.id = 9
    msg.chat.id = 100
    msg.reply_to_message = reply_msg
    msg.photo = [photo]
    msg.caption = None
    msg.answer = AsyncMock()

    with patch("arcana.handlers.client_photo.get_message_page",
               AsyncMock(return_value={"page_id": "cli-9999", "page_type": "client"})):
        handled = await handle_pending_photo(msg)
    assert handled is True
    state = await get_pending(9)
    assert state and state["step"] == "await_confirm"
    assert state["client_id"] == "cli-9999"
    assert state["file_id"] == "tg-file-id"
    msg.answer.assert_awaited()
