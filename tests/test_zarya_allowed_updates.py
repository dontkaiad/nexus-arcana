"""#508: Заря просит у Telegram все типы апдейтов, на которые у неё есть хендлеры."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from zarya import bot as zarya_bot
from zarya.handlers import router


async def test_polling_asks_for_every_handled_update_type():
    dp = MagicMock()
    dp.start_polling = AsyncMock()
    dp.resolve_used_update_types = router.resolve_used_update_types     # настоящий роутер, без второго Dispatcher
    with patch.object(zarya_bot, "build_dispatcher", return_value=dp), \
         patch.object(zarya_bot, "Bot", MagicMock()), \
         patch.object(zarya_bot, "_write_build_stamp", MagicMock()), \
         patch.object(zarya_bot.config, "booking_bot_token", "0:test"):
        await zarya_bot.main()
    asked = set(dp.start_polling.await_args.kwargs["allowed_updates"])
    handled = {name for name, observer in router.observers.items() if observer.handlers and name not in ("update", "error")}
    assert handled <= asked and "my_chat_member" in asked
