"""Баг (prod): «memory _parse_fact error: 'list' object has no attribute 'get'» —
Haiku ответил JSON-массивом фактов вместо одного объекта."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from core.memory import _parse_fact


@pytest.mark.asyncio
async def test_parse_fact_list_response_merges_facts():
    raw = ('[{"fact":"нюша не ест мясо","category":"👥 Люди","связь":"нюша","ключ":"нюша_диета"},'
           '{"fact":"нюша любит кофе","category":"👥 Люди","связь":"нюша","ключ":"нюша_кофе"}]')
    with patch("core.memory.ask_claude", AsyncMock(return_value=raw)):
        fact, category, link, key = await _parse_fact("запомни нюша не ест мясо и любит кофе")
    assert fact == "нюша не ест мясо; нюша любит кофе"
    assert category == "👥 Люди"
    assert link == "нюша"
    assert key == "нюша_диета"


@pytest.mark.asyncio
async def test_parse_fact_single_object_unchanged():
    raw = '{"fact":"аллергия на пыль","category":"🏥 Здоровье","связь":"","ключ":"аллергия"}'
    with patch("core.memory.ask_claude", AsyncMock(return_value=raw)):
        assert await _parse_fact("у меня аллергия на пыль") == ("аллергия на пыль", "🏥 Здоровье", "", "аллергия")


@pytest.mark.asyncio
async def test_parse_fact_empty_list_falls_back():
    with patch("core.memory.ask_claude", AsyncMock(return_value="[]")):
        fact, category, _, key = await _parse_fact("запомни что-то")
    assert category == "💡 Инсайт" and key == "факт"


@pytest.mark.asyncio
async def test_parse_fact_restores_name_dropped_from_fact():
    raw = '{"fact":"день рождения 1 июня 2000","category":"👥 Люди","связь":"Тимур","ключ":"тимур_др"}'
    with patch("core.memory.ask_claude", AsyncMock(return_value=raw)):
        fact, _, link, _ = await _parse_fact("у Тимура др 1 июня 2000")
    assert fact == "Тимур: день рождения 1 июня 2000"
    assert link == "Тимур"


@pytest.mark.asyncio
async def test_parse_fact_keeps_name_already_in_fact_declined():
    raw = '{"fact":"у Тимура день рождения 1 июня 2000","category":"👥 Люди","связь":"Тимур","ключ":"тимур_др"}'
    with patch("core.memory.ask_claude", AsyncMock(return_value=raw)):
        fact, *_ = await _parse_fact("у Тимура др 1 июня 2000")
    assert fact == "у Тимура день рождения 1 июня 2000"
