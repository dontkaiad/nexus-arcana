"""A question asked before a deploy is still answerable after it (#369).

A «restart» here is a second fresh copy of the module: nothing the first one kept in memory is visible to it."""
import importlib.util
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core import pending_kv


def fresh(name: str):
    spec = importlib.util.find_spec(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def press(uid: int, data: str):
    call = MagicMock()
    call.from_user.id = uid
    call.data = data
    call.answer = AsyncMock()
    call.message.edit_text = AsyncMock()
    return call


@pytest.mark.asyncio
@pytest.mark.parametrize("name,uid,button,domain", [
    ("nexus.handlers.delete", 9001, "del_confirm_nexus:tasks", "tasks"),
    ("arcana.handlers.delete", 9002, "del_confirm_arcana:sessions", "sessions"),
])
async def test_delete_confirmation(name, uid, button, domain):
    asking = fresh(name)
    message = MagicMock()
    message.from_user.id = uid
    message.answer = AsyncMock()
    with patch("core.claude_client.ask_claude", AsyncMock(return_value=domain)), \
         patch.object(asking, "parse_delete_intent", AsyncMock(return_value={"scope": "last"})), \
         patch.object(asking, "select_records", AsyncMock(return_value=[{"id": "7"}])), \
         patch.object(asking, "format_record", lambda r: "x"), \
         patch("core.location.get_user_tz", AsyncMock(return_value=3)):
        await asking.handle_delete(message, "удали последнее", user_id="owner-1")

    answering = fresh(name)
    with patch.object(answering, "archive_records", AsyncMock(return_value=1)) as archive, \
         patch("nexus.handlers.tasks._remove_task_jobs"):
        await answering.confirm_delete(press(uid, button))
        await answering.confirm_delete(press(uid, button))             # второе нажатие уже ни на что
    archive.assert_awaited_once_with(domain, ["7"])


@pytest.mark.asyncio
async def test_new_note_tag_question():
    uid = 9003
    pending_kv.save(uid, "note_tags", {"text": "мысль", "selected": [], "new": ["дом"], "existing": ["быт", "сад"],
                                       "date": "2030-01-01", "user_id": "owner-1"}, ttl=86400)
    query = press(uid, f"opt_pick:{uid}")
    first = fresh("nexus.handlers.notes")
    with patch.object(first, "pick_keyboard", return_value=None):
        await first.handle_note_callback(query)
        await first.handle_note_callback(press(uid, f"opt_sel:{uid}:быт"))
        await first.handle_note_callback(press(uid, f"opt_sel:{uid}:сад"))

    second = fresh("nexus.handlers.notes")
    with patch.object(second, "_save_note", AsyncMock()) as save:
        await second.handle_note_callback(press(uid, f"opt_done:{uid}"))
    assert save.await_args.args[1:4] == ("мысль", ["быт", "сад"], "2030-01-01")
    assert save.await_args.kwargs["user_id"] == "owner-1"
    assert pending_kv.get(uid, "note_tags", ttl=86400) is None


@pytest.mark.asyncio
async def test_work_reschedule_question():
    fresh("arcana.handlers.work_reminder_kb")._pending_set(9004, "12", "Работа")
    after = fresh("arcana.handlers.work_reminder_kb")
    assert after.has_pending_reschedule(9004)
    message = MagicMock()
    message.from_user.id = 9004
    message.text = "через 2 часа"
    with patch.object(after, "_get_tz", AsyncMock(return_value=3)), \
         patch.object(after, "_do_reschedule", AsyncMock(return_value=True)) as move:
        assert await after.handle_work_reschedule_text(message) is True
    assert move.await_args.args[2:4] == ("12", "Работа")
