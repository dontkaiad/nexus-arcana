"""#421, part 1: the timezone and the city live in `user_settings`; `scripts/settings_move.py` moves the old memory rows.
Fictional accounts only (tg ids 7000007xx, owners `test-settings-*`)."""
from __future__ import annotations

import asyncio

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

import core.location as loc
from arcana.repos.pg_sessions_repo import get_engine
from core.repos import pg_settings_repo
from tests._legacy_rows import guard_off
from scripts import settings_move

TG, TG2, TG3 = 700000701, 700000702, 700000703
OWNER = "test-settings-a"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings_move, "_manifest_dir", lambda: str(tmp_path))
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


def test_dry_run_counts_and_writes_nothing():
    mem(f"tz_{TG}", "5"); mem(f"city_{TG}", "Город"); mem(f"tz_{TG2}", "abc"); mem(f"tz_{TG3}", "99")
    p = settings_move.apply(write=False)
    st = p["stats"]
    assert st["live legacy rows"] == 4 and st["accounts"] == 3 and st["offsets to write"] == 1 and st["cities to write"] == 1
    assert st["rows left alone (bad value)"] == 2 and st["rows to archive"] == 2
    assert row(TG) is None and archived(f"tz_{TG}") is False


@pytest.mark.asyncio
async def test_apply_moves_archives_keeps_newer_values_and_the_readers_agree():
    mem(f"tz_{TG}", "5"); mem(f"city_{TG}", "Город")
    mem(f"tz_{TG2}", "8"); mem(f"city_{TG2}", "Другой город")
    await pg_settings_repo.set_fields(TG2, user_id=OWNER, offset=4)           # a newer write: the old row must not overwrite it
    p = settings_move.apply(write=True)
    assert tuple(row(TG)) == (OWNER, 5, "Город")
    assert tuple(row(TG2)) == (OWNER, 4, "Другой город")
    assert archived(f"tz_{TG}") and archived(f"city_{TG}") and archived(f"tz_{TG2}") and archived(f"city_{TG2}")
    assert p["stats"]["offsets already in the table (kept)"] == 1
    same, diff = await settings_move.verify({TG: p["want"][TG]})
    assert (same, diff) == (1, 0)
    # the readers do not look at archived rows: after the move the table is the only source
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(TG) == 5 and await loc.get_user_city(TG, OWNER) == "Город"


def test_apply_twice_changes_nothing_the_second_time():
    mem(f"tz_{TG}", "5")
    settings_move.apply(write=True)
    p = settings_move.apply(write=True)
    assert p["stats"]["live legacy rows"] == 0 and tuple(row(TG)) == (OWNER, 5, None)


def test_undo_is_refused_by_the_guard_after_step_4():
    """Step 4 of #421: a live row with a zone or city key cannot come back, so `--undo` has no working rollback."""
    mem(f"tz_{TG}", "5")
    settings_move.apply(write=True)
    with pytest.raises(Exception):
        settings_move.undo()
    assert archived(f"tz_{TG}") is True and tuple(row(TG)) == (OWNER, 5, None)
