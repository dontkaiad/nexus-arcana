"""#744: every button core.memory puts under a delete list is answered by the Arcana router."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers.memory import router
from core import memory as mem
from core.repos.pg_memory_repo import Memory

UID = 744


def _press(data: str):
    call = MagicMock()
    call.data = data
    call.from_user.id = UID
    call.answer = AsyncMock()
    call.message.edit_text = AsyncMock()
    call.message.edit_reply_markup = AsyncMock()
    return call


@pytest.mark.parametrize("data, archived", [
    (f"mem_delete_selected:{UID}", ["1"]),
    (f"mem_delete_all:{UID}", ["1", "2"]),
])
async def test_the_delete_buttons_archive_through_the_arcana_router(data, archived):
    mem._mem_delete_pages[UID] = [Memory(id="1", fact="Тучка"), Memory(id="2", fact="Пончик")]
    mem._mem_selected[UID] = {"1"}
    archive = AsyncMock()
    with patch("nexus.handlers.memory._mem_repo.archive", archive):
        await router.callback_query.trigger(_press(data))

    assert [c.args[0] for c in archive.await_args_list] == archived


async def test_the_checkbox_is_ticked_through_the_arcana_router():
    mem._mem_delete_pages[UID] = [Memory(id="1", fact="Тучка")]
    mem._mem_selected[UID] = set()
    call = _press("mem_del_toggle:1")

    await router.callback_query.trigger(call)

    assert mem._mem_selected[UID] == {"1"}
    call.message.edit_reply_markup.assert_awaited()
