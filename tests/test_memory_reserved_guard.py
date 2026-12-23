"""tests/test_memory_reserved_guard.py — the zone, the city, the budget plan, debts, goals and the Arcana dictionary never
live in `memories` (#421, step 4 of ADR-0058 section 7).

- the guard: a live row with a reserved key prefix or category is refused on every path (a raw insert, an update of the key,
  of the category, an un-archive, the repo writers, the MCP writer); an archived row (history) is allowed;
- the agents keep the fact: a fact the model filed under a reserved category goes to the ordinary one (`ordinary_category`);
- the bot phrases «лимит на кафе 3000», «постоянный расход …», «мой доход …», «я в Питере» and a codeword of Arcana work as
  before and write to their own tables, nothing to `memories`. The model is mocked; all names are fictional."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError

from core import memory as mem
from core.db import get_engine
from core.memory_reserved import (
    ORDINARY_FOR, RESERVED_CATEGORIES, RESERVED_KEY_PREFIXES, SERVICE_KEY_PREFIXES, is_reserved, like_patterns,
    ordinary_category,
)
from core.repos.memories_table import memories

MARK = "test-reserved-guard"
TG = 9_000_421


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        with get_engine().begin() as c:
            c.execute(delete(memories).where(memories.c.user_id == MARK))
            c.execute(text("DELETE FROM owner_settings WHERE user_id = :u"), {"u": MARK})
            c.execute(text("DELETE FROM budget_lines WHERE user_id = :u"), {"u": MARK})
            c.execute(text("DELETE FROM arcana_codewords WHERE user_id = :u"), {"u": MARK})
    wipe()
    yield
    wipe()


def _raw(key="k", category="🛒 Предпочтения", archived=False):
    with get_engine().begin() as c:
        return c.execute(text(
            "INSERT INTO memories (fact_text, key_name, category, user_id, is_archived) "
            "VALUES ('факт', :k, :c, :u, :a) RETURNING id"), {"k": key, "c": category, "u": MARK, "a": archived}).scalar_one()


def _live(table):
    with get_engine().connect() as c:
        return c.execute(text(f"SELECT count(*) FROM {table} WHERE user_id = :u"), {"u": MARK}).scalar()


def _memories_count():
    return _live("memories")


# ── the list itself ──────────────────────────────────────────────────────────

def test_the_list_covers_the_zone_the_plan_debts_goals_and_the_dictionary():
    assert {"tz_", "city_", "location_", "income_", "постоянно_", "разовый_", "лимит_", "impulse_windfall_",
            "долг_", "цель_"} == set(RESERVED_KEY_PREFIXES)
    assert {"💰 Лимит", "📥 Доход", "📋 Долги", "🎯 Цели", "🔒 Постоянные", "🎭 Фигуранты"} <= set(RESERVED_CATEGORIES)
    assert set(SERVICE_KEY_PREFIXES) < set(RESERVED_KEY_PREFIXES)            # money keys are open to the owner's trusted agent
    assert len(like_patterns()) == len(RESERVED_KEY_PREFIXES) and like_patterns()[0].startswith("tz\\_")
    assert is_reserved("", "Лимит_Кафе") and is_reserved("🎭 Фигуранты", "") and not is_reserved("🏠 Быт", "батон")


# ── the guard: every path ────────────────────────────────────────────────────

@pytest.mark.parametrize("prefix", RESERVED_KEY_PREFIXES)
def test_a_live_row_with_a_reserved_key_is_refused(prefix):
    with pytest.raises(DBAPIError):
        _raw(key=f"{prefix}x")
    with pytest.raises(DBAPIError):
        _raw(key=f"{prefix.upper()}Икс")                                    # the case does not matter
    assert _memories_count() == 0


@pytest.mark.parametrize("category", RESERVED_CATEGORIES)
def test_a_live_row_with_a_reserved_category_is_refused(category):
    with pytest.raises(DBAPIError):
        _raw(category=category)
    assert _memories_count() == 0


def test_an_ordinary_key_that_only_looks_alike_is_allowed():
    for key in ("tzar", "cityscape", "лимитированный", "доход", "цельный", "постоянное"):    # no underscore: not a prefix
        _raw(key=key)
    assert _memories_count() == 6


def test_an_archived_row_keeps_its_old_key_as_history():
    for key in ("лимит_кафе", "tz_1", "income_работа"):
        _raw(key=key, archived=True)
    _raw(category="💰 Лимит", archived=True)
    assert _memories_count() == 4


def test_an_update_into_a_reserved_key_category_or_back_to_live_is_refused():
    ok = _raw(key="батон")
    old = _raw(key="лимит_кафе", archived=True)
    for sql, p in (("UPDATE memories SET key_name = 'лимит_x' WHERE id = :i", ok),
                   ("UPDATE memories SET category = '🎭 Фигуранты' WHERE id = :i", ok),
                   ("UPDATE memories SET is_archived = false WHERE id = :i", old)):
        with pytest.raises(DBAPIError):
            with get_engine().begin() as c:
                c.execute(text(sql), {"i": p})
    with get_engine().connect() as c:
        assert c.execute(text("SELECT key_name FROM memories WHERE id = :i"), {"i": ok}).scalar() == "батон"
        assert c.execute(text("SELECT is_archived FROM memories WHERE id = :i"), {"i": old}).scalar() is True


@pytest.mark.asyncio
@pytest.mark.parametrize("key,category", [("лимит_кафе", "🛒 Предпочтения"), ("x", "💰 Лимит"), ("tz_5", ""), ("", "🎭 Фигуранты")])
async def test_the_repo_writers_are_refused_too(key, category):
    from core.repos.pg_memory_repo import PgMemoryRepo
    repo = PgMemoryRepo()
    with pytest.raises(Exception):
        await repo.add("факт", key=key, category=category, user_id=MARK, index=False)
    with pytest.raises(Exception):
        await repo.upsert("факт", key=key, category=category, user_id=MARK, index=False)
    assert _memories_count() == 0


def test_the_mcp_writer_is_refused_too():
    from core.repos import pg_mcp_memory_repo as repo
    with pytest.raises(Exception):
        repo.write_fact(user_id=MARK, fact="факт", key="income_x", category="🗂 Прочее", related_to="", person_id=None,
                        cat_id=None, cat_block=None, status="confirmed")
    with pytest.raises(Exception):
        repo.write_fact(user_id=MARK, fact="факт", key="x", category="🎯 Цели", related_to="", person_id=None,
                        cat_id=None, cat_block=None, status="confirmed")
    assert _memories_count() == 0


# ── the fact is not lost: the ordinary category ─────────────────────────────

def test_a_reserved_category_gives_the_ordinary_one():
    for reserved, ordinary in ORDINARY_FOR.items():
        assert ordinary_category(reserved) == ordinary and not is_reserved(ordinary, "")
    assert ordinary_category("Цели") == ordinary_category("🎯 Цели") == "🗂 Прочее"
    assert ordinary_category("Доход") == "🗂 Прочее" and ordinary_category("Фигуранты") == "👥 Люди"
    assert ordinary_category("🔒 Постоянные") == "🏠 Быт"
    assert ordinary_category("🏥 Здоровье") == "🏥 Здоровье" and ordinary_category("") == ""


@pytest.mark.asyncio
async def test_an_agent_fact_filed_under_a_reserved_category_lands_in_the_ordinary_one():
    from core.mcp_memory import ordinary_category as agents_view
    assert agents_view("Цели") == "🗂 Прочее" and agents_view("Фигуранты") == "👥 Люди"
    from core.repos import pg_mcp_memory_repo as repo
    r = repo.write_fact(user_id=MARK, fact="хочу в отпуск", key="отпуск", category=agents_view("Цели"), related_to="",
                        person_id=None, cat_id=None, cat_block=None, status="confirmed")
    with get_engine().connect() as c:
        assert c.execute(text("SELECT category FROM memories WHERE id = :i"), {"i": r["memory_id"]}).scalar() == "🗂 Прочее"


@pytest.mark.asyncio
async def test_the_import_keeps_a_fact_the_model_filed_under_a_reserved_category():
    from core import memory_import
    assert memory_import.ordinary_category("🎭 Фигуранты") == "👥 Люди"
    assert memory_import.ordinary_category("Доход") == "🗂 Прочее"


# ── the bot phrases: the model is mocked, the tables get the data ────────────

def _reply(fact, category, link="", key="x"):
    return json.dumps({"fact": fact, "category": category, "связь": link, "ключ": key}, ensure_ascii=False)


async def _say(text_, reply):
    with patch.object(mem, "ask_claude", AsyncMock(return_value=reply)), \
         patch.object(mem, "_resolve_alias", AsyncMock(return_value=None)), \
         patch("core.repos.pg_memory_repo._spawn_index"):
        return await mem.parse_and_store(text_, MARK, "☀️ Nexus")


async def _plan(kind):
    from core import budget_lines
    return [(ln.slug, ln.name, ln.amount) for ln in await budget_lines.lines(MARK, kind)]


@pytest.mark.asyncio
async def test_phrase_limit_on_cafe_goes_to_the_limits_table():
    r = await _say("лимит на кафе 3000", _reply("лимит: 🍱 Кафе/Доставка — 3000₽/мес", "💰 Лимит", "кафе", "лимит_кафе"))
    assert r["kind"] == "budget"
    assert await _plan("limit") == [("кафе", "кафе", 3000.0)]
    assert _memories_count() == 0
    from core.budget import get_limits
    assert await get_limits(MARK) == {"кафе": 3000.0}


@pytest.mark.asyncio
async def test_phrase_permanent_expense_goes_to_the_fixed_lines():
    r = await _say("постоянный расход интернет 900", _reply("постоянно: интернет (🏠 Жильё) — 900₽/мес", "🔒 Постоянные", "", "постоянно_интернет"))
    assert r["kind"] == "budget"
    assert await _plan("fixed") == [("интернет", "интернет", 900.0)]
    assert _memories_count() == 0


@pytest.mark.asyncio
async def test_phrase_my_income_goes_to_the_income_lines():
    r = await _say("мой доход 50000", _reply("доход: 💰 Бюджет — 50000₽/мес", "📥 Доход", "", "income_бюджет"))
    assert r["kind"] == "budget"
    assert await _plan("income") == [("бюджет", "💰 Бюджет", 50000.0)]
    assert _memories_count() == 0


@pytest.mark.asyncio
async def test_phrase_i_am_in_a_city_goes_to_the_settings_table():
    from nexus.handlers import tasks as tasks_mod
    import core.location as loc
    loc.invalidate_tz_cache(TG)
    msg = MagicMock()
    msg.from_user.id = TG
    msg.answer = AsyncMock()
    with patch.object(tasks_mod, "ask_claude", AsyncMock(side_effect=AssertionError("the city is in the directory"))), \
         patch.object(loc, "_invalidate_weather_cache"), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value=MARK)), \
         patch("core.user_manager.get_tg_ids_for_user", AsyncMock(return_value=[])):
        await tasks_mod._update_user_tz(msg, "я в Питере", user_id=MARK)
        with get_engine().connect() as c:
            row = c.execute(text("SELECT utc_offset, city FROM owner_settings WHERE user_id = :u"), {"u": MARK}).one()
    assert row.utc_offset == 3 and row.city
    assert _memories_count() == 0
    loc.invalidate_tz_cache(TG)
    with patch("core.user_manager.get_user_id", AsyncMock(return_value=MARK)):
        assert await loc.get_user_tz(TG) == 3 and await loc.get_user_city(TG, MARK) == row.city


@pytest.mark.asyncio
async def test_phrase_a_codeword_goes_to_the_dictionary():
    r = await _say("кодовое слово: корабль = клиентка с приворотом", _reply("корабль = клиентка с приворотом", "🎭 Фигуранты", "", "корабль"))
    assert r["kind"] == "codeword"
    assert await mem.get_figurant_facts(MARK) == ["корабль = клиентка с приворотом"]
    assert _memories_count() == 0


@pytest.mark.asyncio
async def test_a_plain_fact_with_a_settings_key_is_stored_without_the_prefix_not_refused():
    """A model may name the key `city_…` for an ordinary note: the fact is kept, under a key the guard allows."""
    r = await _say("в этом городе всегда дождь", _reply("в этом городе всегда дождь", "🏠 Быт", "", "city_дождь"))
    assert r["kind"] == "memory"
    with get_engine().connect() as c:
        assert c.execute(text("SELECT key_name FROM memories WHERE id = :i"), {"i": int(r["memory_id"])}).scalar() == "дождь"
