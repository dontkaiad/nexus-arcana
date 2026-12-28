"""core/faces — the faces of Nexus and Arcana in the chat: a sticker now and then, chosen by code (#658).

The pictures are the same twins as in the Mini App, made of its art by `scripts/make_faces.py`. No model is called. Under
an advice of the bot there is always one; to the rest it comes at most once in PAUSE for each bot. It makes no sound. A sticker
that did not go is a line in the log: the words of the bot do not depend on it.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from pathlib import Path
from typing import Any, Dict, Tuple

logger = logging.getLogger("core.faces")

PAUSE = 60 * 60
ALWAYS = ("tip", "free")
_DIR = Path(__file__).parent

FACES: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "nexus": {
        "hello": ("hello",), "bye": ("hello",), "night": ("sleepy",), "thanks": ("joy",), "praise": ("sly",), "laugh": ("yay",),
        "lost": ("guilty",),                        # did not understand
        "first": ("yay", "wow"),                    # the first thing of the day is done
        "tip": ("sly", "wow", "joy", "rest"),       # under an advice
        "free": ("rest", "joy"),                    # nothing for today
    },
    "arcana": {
        "hello": ("hello",), "bye": ("hello",), "night": ("hush", "sleepy"), "thanks": ("care",), "praise": ("sly",),
        "laugh": ("joy", "roll"), "tip": ("care", "hush", "sly"),
    },
}

_sent: Dict[str, float] = {}                 # bot → when its last sticker went
_known: Dict[Tuple[str, str], str] = {}      # a picture Telegram has already: its file_id
_waiting: set = set()


async def show(bot: Any, chat_id: int, who: str, moment: str, *, after: float = 0) -> bool:
    """`after`: seconds to wait, so that it stands under the words it belongs to."""
    names = FACES[who].get(moment)
    if not names or moment not in ALWAYS and time.monotonic() - _sent.get(who, -PAUSE) < PAUSE:
        return False
    before = _sent.get(who)
    _sent[who] = time.monotonic()
    name = random.choice(names)
    try:
        if after:
            await asyncio.sleep(after)
        from aiogram.types import FSInputFile
        sent = await bot.send_sticker(chat_id, _known.get((who, name)) or FSInputFile(_DIR / who / f"{name}.webp"), disable_notification=True)
        _known[who, name] = sent.sticker.file_id
        return True
    except Exception as e:  # noqa: BLE001
        _known.pop((who, name), None)
        _sent.pop(who, None) if before is None else _sent.update({who: before})
        logger.warning("sticker %s/%s did not go: %s", who, name, type(e).__name__)
        return False


def show_soon(bot: Any, chat_id: int, who: str, moment: str) -> None:
    """The same behind the answer that is about to be sent: the caller does not wait."""
    task = asyncio.get_running_loop().create_task(show(bot, chat_id, who, moment, after=1.5))
    _waiting.add(task)
    task.add_done_callback(_waiting.discard)
