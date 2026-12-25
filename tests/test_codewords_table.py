"""#421, part 3: the codeword dictionary lives in `arcana_codewords`; the old memory rows were moved once.
Fictional owners (`test-cw-*`) and made-up words only."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from arcana.repos.pg_sessions_repo import get_engine
from core import codewords
from tests._legacy_rows import guard_off

OWNER, OTHER = "test-cw-a", "test-cw-b"
FACTS = [("корабль", "корабль = объект приворота клиентки Маши Тестовой, реальное имя Олег"),
         ("дом", "Дом — квартира тёти (в раскладах)"),
         ("лодка", "лодка = чайка")]


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-cw-%'"))
            c.execute(text("DELETE FROM arcana_codewords WHERE user_id LIKE 'test-cw-%'"))
    wipe()
    yield
    wipe()


def mem(key, fact, user=OWNER, current=True, archived=False):
    with get_engine().begin() as c, guard_off(c):               # the old rows the move reads: the guard refuses them now
        c.execute(text("INSERT INTO memories (fact_text, key_name, category, user_id, is_current, is_archived) "
                       "VALUES (:f, :k, :c, :u, :cur, :a)"), {"f": fact, "k": key, "c": codewords.CATEGORY, "u": user, "cur": current, "a": archived})


def seed(user=OWNER):
    for k, f in FACTS:
        mem(k, f, user)


def count(sql, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql), p).scalar()


@pytest.mark.asyncio
async def test_the_memory_parser_writes_a_codeword_to_the_table_not_to_memory():
    from unittest.mock import AsyncMock, patch
    from core import memory
    reply = ('{"fact":"корабль = объект приворота, реальное имя Олег","category":"🎭 Фигуранты","связь":"корабль","ключ":"корабль"}')
    with patch("core.memory.ask_claude", AsyncMock(return_value=reply)):
        r = await memory.parse_and_store("корабль это объект приворота, реально Олег", OWNER, "arcana")
    assert r["kind"] == "codeword" and r["memory_id"] is None
    assert await codewords.facts(OWNER) == ["корабль = объект приворота, реальное имя Олег"]
    assert count("SELECT count(*) FROM memories WHERE user_id=:u", u=OWNER) == 0


def test_split_fact_reads_the_known_shapes():
    e = codewords.split_fact("Корабль — объект приворота")
    assert (e.word, e.meaning) == ("корабль", "объект приворота")
    assert codewords.split_fact("просто текст", "ключ").word == "ключ"
    assert codewords.split_fact("просто текст") is None and codewords.split_fact("  ") is None




@pytest.mark.asyncio
async def test_a_fact_about_a_short_unknown_name_is_not_a_codeword():
    """The parser took a nickname for a codeword; her words say nothing about what it stands for."""
    from unittest.mock import AsyncMock, patch
    from core import memory
    reply = '{"fact":"бублик хочет переплыть море","category":"🎭 Фигуранты","связь":"бублик","ключ":"бублик"}'
    with patch("core.memory.ask_claude", AsyncMock(return_value=reply)):
        r = await memory.parse_and_store("запомни что бублик хочет переплыть море", OWNER, "nexus")
    assert r["kind"] != "codeword" and r["category"] == "👥 Люди"
    assert await codewords.facts(OWNER) == []


@pytest.mark.parametrize("words,means", [
    ("корабль это объект приворота", True), ("корабль = сосед", True), ("корабль — сосед", True), ("под домом имею в виду дачу", True),
    ("кодовое слово: лодка, сосед снизу", True), ("лодка значит сосед", True),
    ("бублик хочет переплыть море", False), ("запомни что тучка не ест рыбу", False), ("бублик живёт где-то на севере", False),
])
def test_only_a_word_with_its_meaning_is_an_entry(words, means):
    assert codewords.says_meaning(words) is means
