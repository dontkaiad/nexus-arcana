"""#729: «удали …» in the Arcana chat reaches the list with its confirm button, for the owner who wrote."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from test_arcana_ritual_place_routing import _msg, common_patches  # noqa: F401 — the fixture


async def test_delete_through_the_router_lists_the_records_of_the_owner(common_patches):
    from arcana.handlers import base

    message = _msg("удали последний ритуал")
    select = AsyncMock(return_value=[{"id": "r1"}], spec=None)
    with patch("arcana.handlers.base.ask_claude", AsyncMock(return_value="delete")), \
         patch("core.claude_client.ask_claude", AsyncMock(return_value="rituals")), \
         patch("arcana.handlers.delete.parse_delete_intent", AsyncMock(return_value={"scope": "last"})), \
         patch("arcana.handlers.delete.select_records", select), \
         patch("arcana.handlers.delete.format_record", MagicMock(return_value="Ритуал на дом")), \
         patch("arcana.handlers.delete.pending_kv.save") as save, \
         patch("core.location.get_user_tz", AsyncMock(return_value=3)):
        await base.route_message(message, user_id="u")

    assert select.await_args.kwargs["user_id"] == "u"
    assert save.call_args.args[2] == {"domain": "rituals", "ids": ["r1"]}
    buttons = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0]
    assert buttons[0].callback_data == "del_confirm_arcana:rituals"


async def test_a_photo_signed_new_client_goes_on_as_a_text(common_patches):
    """The caption was looked at with a name that did not exist: any signed photo ended in an error."""
    from arcana.handlers import base

    message = _msg("")
    message.text, message.caption, message.photo = None, "расклад на неделю", [MagicMock()]
    with patch("arcana.handlers.client_photo.handle_pending_photo", AsyncMock(return_value=False)), \
         patch("arcana.handlers.sessions.handle_tarot_photo", AsyncMock()) as spread, \
         patch("core.location.get_user_tz", AsyncMock(return_value=3)):
        await base.route_message(message, user_id="u")
    spread.assert_awaited_once()
