"""core.utils.react должен отклонять эмодзи, которые Telegram не принимает
для реакций (REACTION_INVALID), вместо того чтобы бить по API вслепую.

Регресс: react(msg, "👂") падал с "Bad Request: REACTION_INVALID" —
👂 никогда не было в списке разрешённых Telegram эмодзи-реакций.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import Chat, Message

from core.utils import VALID_REACTION_EMOJI, react


def _msg() -> Message:
    m = Message.model_construct(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=700000001, type="private"),
    )
    fake_bot = MagicMock()
    fake_bot.set_message_reaction = AsyncMock()
    return m.as_(fake_bot)


@pytest.mark.asyncio
async def test_react_skips_unsupported_emoji_without_calling_telegram():
    msg = _msg()
    await react(msg, "👂")
    msg.bot.set_message_reaction.assert_not_awaited()


@pytest.mark.asyncio
async def test_react_sends_supported_emoji():
    msg = _msg()
    await react(msg, "👀")
    msg.bot.set_message_reaction.assert_awaited_once()


@pytest.mark.asyncio
async def test_react_accepts_variation_selector_form():
    """✍️ (U+FE0F variant) is how callers write it; must still pass."""
    msg = _msg()
    await react(msg, "✍️")
    msg.bot.set_message_reaction.assert_awaited_once()


def test_every_literal_reaction_in_code_is_supported():
    """Страж: ни один зашитый в код эмодзи реакции не выпадает из списка Telegram,
    включая прямые message.react([...]), которые идут мимо react()."""
    root = Path(__file__).resolve().parents[1]
    patterns = (
        re.compile(r"""\breact\(\s*[\w.]+\s*,\s*["']([^"']+)["']"""),
        re.compile(r"""["']type["']\s*:\s*["']emoji["']\s*,\s*["']emoji["']\s*:\s*["']([^"']+)["']"""),
        re.compile(r"""^\s*REACTION_\w+\s*=\s*["']([^"']+)["']""", re.M),
    )
    found, bad = 0, []
    for folder in ("arcana", "nexus", "core", "zarya"):
        for path in (root / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for pattern in patterns:
                for emoji in pattern.findall(text):
                    found += 1
                    if emoji.replace("️", "") not in VALID_REACTION_EMOJI:
                        bad.append(f"{path.relative_to(root)}: {emoji}")
    assert found > 20, "регулярки перестали находить реакции"
    assert not bad, bad
