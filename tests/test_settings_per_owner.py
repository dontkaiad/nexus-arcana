"""#468: the zone and the city are one per owner, not one per Telegram account. Fictional accounts (tg ids 7000046xx) and owners
`test-owner-*`. The identity lookup is patched: two accounts of one owner, one account of another."""
from __future__ import annotations

import pytest
from sqlalchemy import text

import core.location as loc
from arcana.repos.pg_sessions_repo import get_engine
from core.repos import pg_settings_repo
from scripts import settings_owner_move as move

A1, A2, B1, LOOSE = 700004601, 700004602, 700004603, 700004604
OWNER_A, OWNER_B = "test-owner-a", "test-owner-b"
OWNERS = {A1: OWNER_A, A2: OWNER_A, B1: OWNER_B}


@pytest.fixture(autouse=True)
def world(monkeypatch, tmp_path):
    async def user_id(tg):
        return OWNERS.get(tg)

    async def accounts(uid):
        return [tg for tg, o in OWNERS.items() if o == uid]

    import core.user_manager as um
    monkeypatch.setattr(um, "get_user_id", user_id)
    monkeypatch.setattr(um, "get_tg_ids_for_user", accounts)
    monkeypatch.setattr(loc, "_invalidate_weather_cache", lambda tg: None)
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM owner_settings WHERE user_id LIKE 'test-owner-%'"))
            # the move script counts the whole table, so this file owns all of it: a row left by a test of another file that ran
            # earlier in the same process (a parallel run puts different files into one worker) would change the counts
            c.execute(text("DELETE FROM user_settings"))
    wipe()
    loc.invalidate_tz_cache()
    yield
    wipe()
    loc.invalidate_tz_cache()


def old_row(tg, owner, offset=None, city=None):
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO user_settings (tg_id, user_id, utc_offset, city) VALUES (:t, :u, :o, :c)"),
                  {"t": tg, "u": owner, "o": offset, "c": city})


def owner_row(uid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT utc_offset, city FROM owner_settings WHERE user_id = :u"), {"u": uid}).fetchone()


# ── the reader and the writer ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_change_from_one_account_is_seen_by_the_other_account_of_the_same_owner():
    assert await loc.get_user_tz(A2) == 3                                   # nothing stored: the default
    await loc.set_user_location(A1, offset=5, city="Город")                 # no user_id given: found by the account
    assert tuple(owner_row(OWNER_A)) == (5, "Город")
    assert await loc.get_user_tz(A2) == 5 and await loc.get_user_city(A2, OWNER_A) == "Город"
    assert loc._tz_offsets[A2] == 5                                          # the cache of the other account is set at once


@pytest.mark.asyncio
async def test_the_cache_of_the_other_account_is_not_stale():
    await loc.set_user_location(A1, offset=5, user_id=OWNER_A)
    assert await loc.get_user_tz(A2) == 5                                    # now cached
    await loc.set_user_location(A1, offset=7, user_id=OWNER_A)
    assert await loc.get_user_tz(A2) == 7


@pytest.mark.asyncio
async def test_another_owner_is_not_touched():
    await loc.set_user_location(B1, offset=2, city="Другой", user_id=OWNER_B)
    await loc.set_user_location(A1, offset=9, city="Город", user_id=OWNER_A)
    assert await loc.get_user_tz(B1) == 2 and await loc.get_user_city(B1, OWNER_B) == "Другой"
    assert tuple(owner_row(OWNER_B)) == (2, "Другой")


@pytest.mark.asyncio
async def test_a_field_not_given_keeps_its_value():
    await loc.set_user_location(A1, offset=5, city="Город", user_id=OWNER_A)
    await loc.set_user_location(A2, offset=6, user_id=OWNER_A)               # the zone only
    assert tuple(owner_row(OWNER_A)) == (6, "Город")


@pytest.mark.asyncio
async def test_an_account_without_an_owner_works_as_before():
    await loc.set_user_location(LOOSE, offset=4, city="Одинокий")
    with get_engine().connect() as c:
        assert tuple(c.execute(text("SELECT utc_offset, city FROM user_settings WHERE tg_id = :t"), {"t": LOOSE}).fetchone()) == (4, "Одинокий")
        assert c.execute(text("SELECT count(*) FROM owner_settings WHERE user_id = ''")).scalar() == 0
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(LOOSE) == 4
    assert await loc.get_user_tz(999999999) == 3                              # unknown account: the default


@pytest.mark.asyncio
async def test_the_old_per_account_row_is_a_read_fallback_by_field():
    old_row(A1, OWNER_A, 5, "Старый город")
    assert await loc.get_user_tz(A1) == 5 and await loc.get_user_city(A1, OWNER_A) == "Старый город"
    await loc.set_user_location(A2, offset=7, user_id=OWNER_A)                # the owner row has the zone, not the city yet
    loc.invalidate_tz_cache()
    assert await loc.get_user_tz(A1) == 7 and await loc.get_user_city(A1, OWNER_A) == "Старый город"


# ── the move script ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dry_run_counts_and_writes_nothing():
    old_row(A1, OWNER_A, 5, "Город")
    old_row(A2, OWNER_A, 5, None)
    old_row(LOOSE, "", 4, "Одинокий")
    p = move.apply(False)
    assert owner_row(OWNER_A) is None and p["manifest"] is None
    s = p["stats"]
    assert (s["owners"], s["offsets to write"], s["cities to write"], s["rows without owner (left alone)"]) == (1, 1, 1, 1)


@pytest.mark.asyncio
async def test_apply_moves_what_agrees_leaves_what_disagrees_and_the_readers_match():
    old_row(A1, OWNER_A, 5, "Город")
    old_row(A2, OWNER_A, 5, "Город")                                          # agree
    old_row(B1, OWNER_B, 2, "Один")
    old_row(LOOSE, OWNER_B, 8, "Другой")                                      # disagree on both fields
    p = move.apply(True)
    assert tuple(owner_row(OWNER_A)) == (5, "Город")
    assert owner_row(OWNER_B) is None                                         # nothing guessed
    assert p["stats"]["fields where the accounts disagree (NOT written, the owner decides)"] == 2
    same, diff = await move.verify({OWNER_A: p["want"][OWNER_A]})
    assert (same, diff) == (2, 0)


@pytest.mark.asyncio
async def test_apply_keeps_a_newer_owner_value_and_twice_writes_nothing_new():
    old_row(A1, OWNER_A, 5, "Город")
    await pg_settings_repo.set_owner_fields(OWNER_A, offset=9)               # newer
    move.apply(True)
    assert tuple(owner_row(OWNER_A)) == (9, "Город")
    p = move.apply(True)
    assert p["stats"]["offsets to write"] == 0 and p["stats"]["cities to write"] == 0


@pytest.mark.asyncio
async def test_undo_empties_only_what_the_move_wrote():
    old_row(A1, OWNER_A, 5, "Город")
    old_row(B1, OWNER_B, 2, None)
    await pg_settings_repo.set_owner_fields(OWNER_B, city="Был до переноса")
    move.apply(True)
    await pg_settings_repo.set_owner_fields(OWNER_A, city="Новее")            # written after the move
    out = move.undo()
    assert out == {"fields cleared": 2, "fields kept (changed since)": 1}
    assert tuple(owner_row(OWNER_A)) == (None, "Новее")
    assert tuple(owner_row(OWNER_B)) == (None, "Был до переноса")
    with pytest.raises(SystemExit):
        move.undo()
