"""Unit tests для miniapp/backend/_moon.py."""
from __future__ import annotations

from datetime import datetime, timezone

from miniapp.backend._moon import moon_phase, MOON_GLYPHS, MOON_NAMES


def test_moon_phase_at_known_new_moon():
    """2000-01-06 18:14 UTC — известное новолуние."""
    dt = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
    p = moon_phase(dt)
    assert p["idx"] == 0
    assert p["glyph"] == "🌑"
    assert p["name"] == "Новолуние"
    assert p["illum"] == 0


def test_moon_phase_at_full_moon():
    """~14.77 дней после новолуния → полнолуние."""
    dt = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
    # сдвигаем на половину синодического месяца
    from datetime import timedelta
    dt_full = dt + timedelta(days=14.765294)
    p = moon_phase(dt_full)
    assert p["idx"] == 4
    assert p["glyph"] == "🌕"
    assert p["name"] == "Полнолуние"
    assert 98 <= p["illum"] <= 100


def test_moon_phase_waxing_between_new_and_full():
    """~7 дней после новолуния → первая четверть, растущая."""
    from datetime import timedelta
    dt = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc) + timedelta(days=7.38)
    p = moon_phase(dt)
    assert p["idx"] == 2
    assert p["glyph"] == "🌓"
    assert p["name"] == "Первая четверть"


def test_moon_phase_waning_between_full_and_new():
    """~22 дня после новолуния → последняя четверть, убывающая."""
    from datetime import timedelta
    dt = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc) + timedelta(days=22.15)
    p = moon_phase(dt)
    assert p["idx"] == 6
    assert p["glyph"] == "🌗"
    assert p["name"] == "Последняя четверть"


def test_moon_phase_naive_datetime_treated_as_utc():
    """Наивный datetime без tz должен интерпретироваться как UTC."""
    naive = datetime(2000, 1, 6, 18, 14)
    aware = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
    assert moon_phase(naive) == moon_phase(aware)


def test_moon_phase_glyphs_and_names_are_synced():
    """Индексы glyphs/names совпадают по длине и порядку."""
    assert len(MOON_GLYPHS) == 8 == len(MOON_NAMES)
    # Новолуние / Полнолуние в ожидаемых позициях
    assert MOON_GLYPHS[0] == "🌑" and MOON_NAMES[0] == "Новолуние"
    assert MOON_GLYPHS[4] == "🌕" and MOON_NAMES[4] == "Полнолуние"


def test_phases_fall_on_their_real_day_of_the_owner():
    """24.12.2026 01:28 UTC полнолуние, 07.01.2027 20:24 UTC новолуние (эфемериды): день считается в поясе владельца."""
    from miniapp.backend._moon import next_phases
    start = datetime(2026, 12, 23, tzinfo=timezone.utc)
    assert [p["date"] for p in next_phases(4, start, tz=3)] == ["2026-12-24", "2026-12-30", "2027-01-07", "2027-01-15"]
    assert next_phases(1, start, tz=-3)[0]["date"] == "2026-12-23"
    assert next_phases(3, start, tz=9)[2]["date"] == "2027-01-08"


def test_a_big_phase_is_named_for_its_whole_day_only():
    day = lambda d, h: moon_phase(datetime(2026, 12, d, h, tzinfo=timezone.utc), tz=3)["name"]  # noqa: E731
    assert day(23, 12) == "Растущая луна"
    assert day(24, 0) == day(24, 20) == "Полнолуние"
    assert day(24, 22) == day(28, 12) == "Убывающая луна"
    assert 0.5 < moon_phase(datetime(2026, 12, 28, tzinfo=timezone.utc))["turn"] < 0.75
