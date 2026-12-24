"""#492: «купить» с датой или словом задачи записывается делом. Проверяется весь путь фразы: от сообщения до строки в базе,
через все правила перед моделью. Модель не вызывается: подменён только `_create_message`, самая нижняя точка."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

from core import claude_client
from core.db import get_engine
from core.list_classifier import buy_task_title, has_when, is_buy_task

OWNER = "buy-path-test"
TZ = timezone(timedelta(hours=3))


def _reply(body: str):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=body)], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1,
                                                 cache_creation_input_tokens=0, cache_read_input_tokens=0))


async def _fake_model(**kwargs):
    """Худшая модель: в классификаторе всякое «купить» зовёт покупкой. Всё остальное отвечает пустяком."""
    prompt = kwargs["messages"][0]["content"]
    system = json.dumps(kwargs.get("system", ""), ensure_ascii=False)
    if "list_inventory_add" in system:                               # полный промпт классификатора
        return _reply(json.dumps([{"type": "list_buy", "text": prompt}], ensure_ascii=False))
    if "покупок" in system or "покупк" in system.lower():                                         # разбор покупок
        names = prompt.lower().replace("купить", "").replace("купи", "").split(",")
        return _reply(json.dumps([{"name": n.strip(), "category": "💳 Прочее"} for n in names], ensure_ascii=False))
    return _reply("")


def _rows(sql: str) -> list:
    with get_engine().connect() as conn:
        return conn.execute(text(sql), {"u": OWNER}).fetchall()


def _clean() -> None:
    with get_engine().begin() as conn:
        conn.execute(text("DELETE FROM tasks WHERE user_id = :u"), {"u": OWNER})
        conn.execute(text("DELETE FROM nexus_lists WHERE user_id = :u"), {"u": OWNER})


async def _say(phrase: str) -> None:
    from nexus.nexus_bot import process_text

    msg = MagicMock()
    msg.from_user.id = 4920
    msg.chat.id = 4920
    msg.text = phrase
    msg.reply_to_message = None
    msg.answer = AsyncMock(return_value=MagicMock(message_id=1))
    msg.bot = AsyncMock()
    msg.react = AsyncMock()
    with patch.object(claude_client, "_create_message", _fake_model), \
         patch("nexus.handlers.utils.react", AsyncMock()), patch("core.utils.react", AsyncMock()):
        await process_text(msg, phrase, OWNER)


@pytest.fixture(autouse=True)
def clean_owner():
    _clean()
    yield
    _clean()


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", [
    "поставь задачу купить лампу на завтра в 14",
    "напомни завтра в 14 купить лампу",
    "купить лампу завтра в 14",
])
async def test_dated_buy_becomes_task(phrase):
    await _say(phrase)

    rows = _rows("SELECT title, coalesce(deadline, reminder) AS at FROM tasks WHERE user_id = :u")
    assert [r.title for r in rows] == ["купить лампу"]
    at = rows[0].at.astimezone(TZ)
    assert (at.date(), at.hour) == ((datetime.now(TZ) + timedelta(days=1)).date(), 14)
    assert _rows("SELECT 1 FROM nexus_lists WHERE user_id = :u") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase, names", [
    ("купить лампу", ["лампу"]),
    ("купить молоко, яйца", ["молоко", "яйца"]),
])
async def test_plain_buy_stays_a_purchase(phrase, names):
    await _say(phrase)

    assert sorted(r.name for r in _rows("SELECT name FROM nexus_lists WHERE user_id = :u")) == sorted(names)
    assert _rows("SELECT 1 FROM tasks WHERE user_id = :u") == []


@pytest.mark.asyncio
async def test_dated_buy_of_a_pillow_is_not_a_cushion_goal():
    from core.classifier import classify
    with patch.object(claude_client, "_create_message", _fake_model):
        items = await classify("напомни завтра в 14 купить подушку", tz_offset=3)
    assert [i["type"] for i in items] == ["task"]


@pytest.mark.parametrize("phrase", [
    "купить лампу 25 декабря", "купить корм в пятницу", "напомни купить корм", "надо купить корм вечером",
    "купить билет на выходных", "купить лампу через неделю", "добавь в задачи купить лампу",
])
def test_is_buy_task(phrase):
    assert is_buy_task(phrase)


@pytest.mark.parametrize("phrase", [
    "купить лампу", "купить молоко, яйца", "купить средство для посуды", "купить завтрак", "купить лампу в 14 вт",
    "добавь в покупки: лампу на завтра", "купила молоко 89р", "купить молоко 1.5 л",
])
def test_is_not_buy_task(phrase):
    assert not is_buy_task(phrase)


def test_title_and_when():
    assert buy_task_title("поставь задачу купить лампу на завтра в 14") == "купить лампу"
    assert has_when("купить лампу завтра") and not has_when("купить лампу")
