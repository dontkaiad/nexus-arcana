"""#364: «👥 Люди» без человека не принимается."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from core import memory


async def _parse(answer: dict, text: str):
    with patch.object(memory, "ask_claude", AsyncMock(return_value=json.dumps(answer, ensure_ascii=False))):
        return await memory._parse_fact(text)


async def test_people_without_a_person_becomes_an_insight():
    fact, category, link, _ = await _parse({"fact": "смоук1", "category": "👥 Люди", "связь": "", "ключ": "смоук1"}, "запомни смоук1")
    assert category == "💡 Инсайт" and link == "" and fact == "смоук1"


async def test_people_with_a_person_stays():
    _, category, link, _ = await _parse({"fact": "Тучка не ест рыбу", "category": "👥 Люди", "связь": "тучка", "ключ": "тучка_еда"}, "x")
    assert category == "👥 Люди" and link == "тучка"


def test_the_prompt_says_when_not_to_use_people():
    assert "связь пустая — категория НЕ «👥 Люди»" in memory._PARSE_SYSTEM
