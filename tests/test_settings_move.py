"""#421, part 1: the timezone and the city live in `user_settings`; the old memory rows were moved once.
Fictional accounts only (tg ids 7000007xx, owners `test-settings-*`)."""
from __future__ import annotations


from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

import core.location as loc
from arcana.repos.pg_sessions_repo import get_engine
from tests._legacy_rows import guard_off

TG, TG2, TG3 = 700000701, 700000702, 700000703
OWNER = "test-settings-a"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-settings-%'"))
            c.execute(text("DELETE FROM owner_settings WHERE user_id LIKE 'test-settings-%'"))
            c.execute(text("DELETE FROM user_settings WHERE user_id LIKE 'test-settings-%' OR tg_id IN (:a, :b, :c)"),
                      {"a": TG, "b": TG2, "c": TG3})
    wipe()
    loc.invalidate_tz_cache()
    yield
    wipe()
    loc.invalidate_tz_cache()


def mem(key, value, user=OWNER, archived=False):
    with get_engine().begin() as c, guard_off(c):               # the old rows the move reads: the guard refuses them now
        c.execute(text("INSERT INTO memories (fact_text, key_name, user_id, is_archived) VALUES (:v, :k, :u, :a)"),
                  {"v": value, "k": key, "u": user, "a": archived})


def row(tg):
    with get_engine().connect() as c:
        return c.execute(text("SELECT user_id, utc_offset, city FROM user_settings WHERE tg_id=:t"), {"t": tg}).fetchone()


def owner_row(owner):
    with get_engine().connect() as c:
        return c.execute(text("SELECT utc_offset, city FROM owner_settings WHERE user_id=:u"), {"u": owner}).fetchone()


def archived(key):
    with get_engine().connect() as c:
        return c.execute(text("SELECT is_archived FROM memories WHERE key_name=:k"), {"k": key}).scalar()


@pytest.mark.asyncio
async def test_write_goes_to_the_table_not_to_memory(monkeypatch):
    monkeypatch.setattr(loc, "_invalidate_weather_cache", lambda tg: None)
    assert await loc.set_user_location(TG, offset=5, city="Город", user_id=OWNER) == 5
    assert tuple(owner_row(OWNER)) == (5, "Город")                      # one row per owner (#468)
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE key_name ~ '^(tz|city)_'  AND user_id=:u"), {"u": OWNER}).scalar() == 0
    loc.invalidate_tz_cache()
    monkeypatch.setattr("core.user_manager.get_user_id", AsyncMock(return_value=OWNER))
    assert await loc.get_user_tz(TG) == 5 and await loc.get_user_city(TG, OWNER) == "Город"


@pytest.mark.asyncio
async def test_city_alone_keeps_the_offset_and_offset_alone_keeps_the_city(monkeypatch):
    monkeypatch.setattr(loc, "_invalidate_weather_cache", lambda tg: None)
    await loc.set_user_location(TG, offset=4, user_id=OWNER)
    await loc.set_user_location(TG, city="Город", user_id=OWNER)
    assert tuple(owner_row(OWNER)) == (4, "Город")
    await loc.set_user_location(TG, offset=6, user_id=OWNER)
    assert tuple(owner_row(OWNER)) == (6, "Город")


