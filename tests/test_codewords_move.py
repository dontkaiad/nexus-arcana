"""#421, part 3: the codeword dictionary lives in `arcana_codewords`; `scripts/codewords_move.py` moves the old memory rows.
Fictional owners (`test-cw-*`) and made-up words only."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from arcana.repos.pg_sessions_repo import get_engine
from core import codewords
from scripts import codewords_move as move

OWNER, OTHER = "test-cw-a", "test-cw-b"
FACTS = [("корабль", "корабль = объект приворота клиентки Маши Тестовой, реальное имя Олег"),
         ("дом", "Дом — квартира тёти (в раскладах)"),
         ("лодка", "лодка = чайка")]


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-cw-%'"))
            c.execute(text("DELETE FROM arcana_codewords WHERE user_id LIKE 'test-cw-%'"))
    wipe()
    yield
    wipe()


def mem(key, fact, user=OWNER, current=True, archived=False):
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO memories (fact_text, key_name, category, user_id, is_current, is_archived) "
                       "VALUES (:f, :k, :c, :u, :cur, :a)"), {"f": fact, "k": key, "c": codewords.CATEGORY, "u": user, "cur": current, "a": archived})


def seed(user=OWNER):
    for k, f in FACTS:
        mem(k, f, user)


def count(sql, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql), p).scalar()


def test_dry_run_counts_and_writes_nothing():
    seed()
    mem("старое", "старое = забытое", current=False)
    s = move.apply(False)["stats"]
    assert s["live old rows"] == 3 and s["words to write"] == 3 and s["live rows to archive"] == 3
    assert s["switched-off old rows to archive (not copied)"] == 1
    assert count("SELECT count(*) FROM arcana_codewords WHERE user_id=:u", u=OWNER) == 0
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_archived", u=OWNER) == 0


@pytest.mark.asyncio
async def test_apply_keeps_what_the_session_parser_reads():
    seed()
    before = await move.snapshot([OWNER])
    assert move.apply(True)["manifest"]
    assert await move.snapshot([OWNER]) == before
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_current AND NOT is_archived", u=OWNER) == 0
    assert sorted(await codewords.facts(OWNER)) == ["дом = квартира тёти (в раскладах)", "корабль = объект приворота клиентки Маши Тестовой, реальное имя Олег",
                                                    "лодка = чайка"]


def test_a_word_the_table_already_has_is_kept_and_apply_twice_is_empty():
    seed()
    codewords._save_sync(OWNER, "лодка", "новое значение", True)
    s = move.apply(True)["stats"]
    assert s["words already in the table (kept)"] == 1 and s["words to write"] == 2
    assert count("SELECT meaning FROM arcana_codewords WHERE user_id=:u AND word='лодка'", u=OWNER) == "новое значение"
    assert move.apply(True)["stats"]["live old rows"] == 0


def test_undo_puts_back_only_what_the_move_did():
    seed()
    mem("раннее", "раннее = в архиве", archived=True)
    mem("раннее2", "раннее2 = выключено", current=False)
    move.apply(True)
    assert move.undo()["rows put back"] == 4
    assert count("SELECT count(*) FROM arcana_codewords WHERE user_id=:u", u=OWNER) == 0
    assert count("SELECT is_archived FROM memories WHERE key_name='раннее'") is True
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_current AND NOT is_archived", u=OWNER) == 3
    with pytest.raises(SystemExit):
        move.undo()


def test_undo_keeps_a_word_edited_after_the_move():
    seed()
    move.apply(True)
    codewords._save_sync(OWNER, "лодка", "правка после переноса", True)
    r = move.undo()
    assert r["words kept (edited since)"] == 1 and r["words removed"] == 2


def test_a_row_that_does_not_read_as_a_word_is_left_alone():
    mem("пусто", "   ")
    s = move.apply(True)["stats"]
    assert s["live rows left alone (do not read as «word = meaning»)"] == 1 and s["live rows to archive"] == 0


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
