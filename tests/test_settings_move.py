"""#421, part 1: the timezone and the city live in `user_settings`; `scripts/settings_move.py` moves the old memory rows.
Fictional accounts only (tg ids 7000007xx, owners `test-settings-*`)."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

import core.location as loc
from arcana.repos.pg_sessions_repo import get_engine
from core.repos import pg_settings_repo
from scripts import settings_move

TG, TG2, TG3 = 700000701, 700000702, 700000703
OWNER = "test-settings-a"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings_move, "_manifest_dir", lambda: str(tmp_path))
    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-settings-%'"))
            c.execute(text("DELETE FROM user_settings WHERE user_id LIKE 'test-settings-%' OR tg_id IN (:a, :b, :c)"),
                      {"a": TG, "b": TG2, "c": TG3})
    wipe()
    loc.invalidate_tz_cache()
    yield
    wipe()
    loc.invalidate_tz_cache()


def mem(key, value, user=OWNER, archived=False):
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO memories (fact_text, key_name, user_id, is_archived) VALUES (:v, :k, :u, :a)"),
                  {"v": value, "k": key, "u": user, "a": archived})


def row(tg):
    with get_engine().connect() as c:
        return c.execute(text("SELECT user_id, utc_offset, city FROM user_settings WHERE tg_id=:t"), {"t": tg}).fetchone()


def archived(key):
    with get_engine().connect() as c:
        return c.execute(text("SELECT is_archived FROM memories WHERE key_name=:k"), {"k": key}).scalar()


@pytest.mark.asyncio
async def test_write_goes_to_the_table_not_to_memory(monkeypatch):
    monkeypatch.setattr(loc, "_invalidate_weather_cache", lambda tg: None)
    assert await loc.set_user_location(TG, offset=5, city="Город", user_id=OWNER) == 5
    assert tuple(row(TG)) == (OWNER, 5, "Город")
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE key_name ~ '^(tz|city)_'  AND user_id=:u"), {"u": OWNER}).scalar() == 0
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(TG) == 5 and await loc.get_user_city(TG, OWNER) == "Город"


@pytest.mark.asyncio
async def test_city_alone_keeps_the_offset_and_offset_alone_keeps_the_city(monkeypatch):
    monkeypatch.setattr(loc, "_invalidate_weather_cache", lambda tg: None)
    await loc.set_user_location(TG, offset=4, user_id=OWNER)
    await loc.set_user_location(TG, city="Город", user_id=OWNER)
    assert tuple(row(TG)) == (OWNER, 4, "Город")
    await loc.set_user_location(TG, offset=6, user_id=OWNER)
    assert tuple(row(TG)) == (OWNER, 6, "Город")


@pytest.mark.asyncio
async def test_old_memory_row_is_the_fallback_until_it_is_moved():
    mem(f"tz_{TG}", "7")
    mem(f"city_{TG}", "Старый город")
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(TG) == 7
    assert await loc.get_user_city(TG, OWNER) == "Старый город"
    assert await loc.get_stored_tz(TG, OWNER) == "7"
    await pg_settings_repo.set_fields(TG, user_id=OWNER, offset=2)           # the table wins as soon as it has the field
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(TG) == 2
    assert await loc.get_user_city(TG, OWNER) == "Старый город"              # the city was not written: still the old one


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


def test_undo_puts_the_rows_back():
    mem(f"tz_{TG}", "5"); mem(f"city_{TG}", "Город")
    settings_move.apply(write=True)
    assert settings_move.undo() == {"rows put back": 2, "fields cleared": 2, "fields kept (changed since)": 0}
    assert archived(f"tz_{TG}") is False and row(TG) is None                 # the row the move created is gone with its fields
    assert asyncio.run(loc.get_stored_tz(TG, OWNER)) == "5"


def test_undo_touches_only_what_the_move_did():
    mem(f"tz_{TG}", "1", archived=True)                  # archived long before the move: must stay archived
    mem(f"city_{TG}", "Старый", archived=True)
    mem(f"tz_{TG2}", "5")
    mem(f"city_{TG2}", "Город")
    p = settings_move.apply(write=True)
    assert p["stats"]["live legacy rows"] == 2 and p["manifest"]
    assert archived(f"tz_{TG}") and archived(f"tz_{TG2}")
    settings_move.undo()
    assert archived(f"tz_{TG}") is True and archived(f"city_{TG}") is True       # still archived
    assert archived(f"tz_{TG2}") is False and archived(f"city_{TG2}") is False   # the move's own rows are back


def test_undo_keeps_a_field_written_after_the_move_and_a_row_that_existed_before():
    mem(f"tz_{TG}", "5"); mem(f"city_{TG}", "Город")
    asyncio.run(pg_settings_repo.set_fields(TG, user_id=OWNER, offset=2))            # the table had an offset before the move
    settings_move.apply(write=True)                                                  # the city is moved, the offset is kept
    asyncio.run(pg_settings_repo.set_fields(TG, user_id=OWNER, city="Новый город"))  # a newer city, written after the move
    out = settings_move.undo()
    assert out["fields cleared"] == 0 and out["fields kept (changed since)"] == 1
    assert tuple(row(TG)) == (OWNER, 2, "Новый город")                               # nothing of it was touched
    assert archived(f"tz_{TG}") is False and archived(f"city_{TG}") is False


def test_a_used_manifest_cannot_be_undone_twice():
    mem(f"tz_{TG}", "5")
    settings_move.apply(write=True)
    settings_move.undo()
    with pytest.raises(SystemExit):
        settings_move.undo()
