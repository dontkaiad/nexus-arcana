"""The care on «Сегодня»: the list comes from the Atelier (a fake server), a tick goes back to it, and a silent module
keeps the day standing. Made-up routines only."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from core import atelier
from core.atelier import AtelierRejected, care_day
from core.atelier.api import ApiAtelier
from miniapp.backend.routes import today_modules as route
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

def _at(clock: str) -> datetime:
    """This moment of her day, today."""
    hour, minute = map(int, clock.split(":"))
    return datetime.combine(date.today(), time(hour, minute))


@pytest.fixture
def fake():
    return FakeAtelier()


@pytest.fixture
def routine(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    yield fake.add_routine("умывание", ["вода", "крем"])
    atelier.set_gateway(None)


@pytest.fixture
def gate(fake):
    value = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)
    atelier.set_gateway(value)
    return value


def _tick(gate, routine, action="done", step="1"):
    today = date.today()
    return gate.today_act(OWNER, item_id=f"routine-{routine}", step_id=step, action=action, day=today,
                          key="test-key-0001", today=today)


def test_a_tick_reaches_the_atelier_and_twice_is_once(gate, fake, routine):
    today = date.today()
    _tick(gate, routine)
    _tick(gate, routine)
    assert len(fake.marks) == 1
    assert [s["done"] for s in gate.today(OWNER, today)["items"][0]["steps"]] == [True, False]
    _tick(gate, routine, "undo")
    assert not fake.marks


def test_an_unknown_step_is_refused(gate, routine):
    with pytest.raises(AtelierRejected):
        _tick(gate, routine, step="9")


def test_a_silent_module_shows_the_last_steps_of_the_same_day_only(fake, routine):
    gate = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)
    today = date.today()
    assert gate.today(OWNER, today)["available"] is True
    fake.down = "slow"
    stale = gate.today(OWNER, today)
    assert stale["available"] is False and stale["items"] and stale["generated_at"]
    assert gate.today(OWNER, today + timedelta(days=1))["items"] == []


async def test_the_route_opens_the_part_of_the_day_and_a_silent_module_is_424(fake, routine):
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport))
    with patch.object(route, "get_user_id", AsyncMock(return_value=OWNER)), \
         patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))), \
         patch.object(route.care_day, "local_now", return_value=_at("19:00")):
        shown = await route.today_modules(1)
        assert shown["part"] == "evening" and [m["title"] for m in shown["modules"]] == ["Уход"]
        body = route.ActBody(item_id=f"routine-{routine}", step_id="1", action="done", day=date.today(), key="test-key-0001")
        fake.down = "refused"
        with pytest.raises(HTTPException) as silent:
            await route.today_module_act("atelier", body, 1)
        assert silent.value.status_code == 424
        assert (await route.today_modules(1))["modules"][0]["available"] is False


async def test_no_care_today_means_no_card(gate):
    with patch.object(route, "get_user_id", AsyncMock(return_value=OWNER)), \
         patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))):
        assert (await route.today_modules(1))["modules"] == []
    atelier.set_gateway(None)


@pytest.mark.parametrize("clock,back,part", [("23:59", 0, "evening"), ("00:30", 1, "evening"), ("03:59", 1, "evening"),
                                             ("04:00", 0, "morning")])
async def test_until_the_night_ends_the_care_is_of_the_evening_before(gate, fake, routine, clock, back, part):
    day = date.today() - timedelta(days=back)
    with patch.object(route, "get_user_id", AsyncMock(return_value=OWNER)), \
         patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))), \
         patch.object(route.care_day, "local_now", return_value=_at(clock)):
        shown = await route.today_modules(1)
        assert (shown["day"], shown["part"]) == (day.isoformat(), part)
        await route.today_module_act("atelier", route.ActBody(item_id=f"routine-{routine}", step_id="1", action="done",
                                                              day=shown["day"], key="test-key-0001"), 1)
    assert [m[0] for m in fake.marks] == [day.isoformat()]


@pytest.mark.parametrize("hour,part", [(3, "evening"), (4, "morning"), (10, "morning"), (11, "day"), (16, "day"),
                                       (17, "evening"), (23, "evening")])
def test_which_part_of_the_day_is_open(hour, part):
    assert care_day.part_of(hour) == part


# ── the cards in the plan ────────────────────────────────────────────────────

def _her(clock: str):
    return (patch.object(route, "get_user_id", AsyncMock(return_value=OWNER)),
            patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))),
            patch.object(route.care_day, "local_now", return_value=_at(clock)))


async def test_a_card_is_put_elsewhere_for_this_day_only(gate, fake, routine):
    who, zone, clock = _her("12:00")
    with who, zone, clock:
        assert (await route.today_modules(1))["modules"][0]["moves"] == {}
        before = list(fake.calls)
        moved = await route.today_module_move("atelier", route.MoveBody(card="evening", time="22:30", day=date.today()), 1)
        assert moved["moves"] == {"evening": "22:30"} and fake.calls == before          # the Atelier hears nothing
        await route.today_module_move("atelier", route.MoveBody(card="routine-14", time="00:15", day=date.today()), 1)
        shown = (await route.today_modules(1))["modules"][0]
        assert shown["moves"] == {"evening": "22:30", "routine-14": "00:15"}
        assert (await route.week_modules(None, 1))["modules"][0]["moves"] == shown["moves"]
        await route.today_module_move("atelier", route.MoveBody(card="evening", time=None, day=date.today()), 1)
        assert (await route.today_modules(1))["modules"][0]["moves"] == {"routine-14": "00:15"}
    tomorrow = _at("12:00") + timedelta(days=1)
    with who, patch.object(route, "today_user_tz", AsyncMock(return_value=(tomorrow.date(), 3))), \
         patch.object(route.care_day, "local_now", return_value=tomorrow):
        assert (await route.today_modules(1))["modules"][0]["moves"] == {}
        with pytest.raises(HTTPException) as late:
            await route.today_module_move("atelier", route.MoveBody(card="evening", time="22:00", day=date.today()), 1)
        assert late.value.status_code == 409


@pytest.mark.parametrize("clock,since", [("12:00", 0), ("01:00", -1)])
async def test_the_week_begins_with_the_evening_that_is_still_open(gate, routine, clock, since):
    who, zone, now = _her(clock)
    with who, zone, now:
        week = await route.week_modules(None, 1)
    days = [d["day"] for d in week["modules"][0]["days"]]
    assert week["day"] == days[0] == (date.today() + timedelta(days=since)).isoformat()
    assert week["start"] == date.today().isoformat() and days[-1] == (date.today() + timedelta(days=6)).isoformat()


async def test_a_silent_atelier_keeps_the_week_it_gave_and_an_old_one_has_none(gate, fake, routine):
    who, zone, now = _her("12:00")
    with who, zone, now:
        fake.down = "404"                                  # an Atelier that does not know the route yet
        assert (await route.week_modules(None, 1))["modules"] == []
        fake.down = None
        assert (await route.week_modules(None, 1))["modules"][0]["available"] is True
        fake.down = "refused"
        silent = (await route.week_modules(None, 1))["modules"][0]
        assert silent["available"] is False and len(silent["days"]) == 7
        assert (await route.week_modules(date.today() + timedelta(days=200), 1))["modules"] == []
