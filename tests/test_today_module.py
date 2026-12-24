"""The care on «Сегодня»: the same list as the Atelier screen (both run on the same routines), ticked through either
executor, and a silent module keeps the day standing. Made-up routines only."""
from __future__ import annotations

import json
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from core import atelier
from core.atelier import AtelierRejected, care_day
from core.atelier.api import ApiAtelier
from core.atelier.local import LocalAtelier
from core.db import get_engine
from core.repos import pg_obraz_care_repo as care
from core.repos import pg_obraz_repo as repo
from miniapp.backend.routes import today_modules as route
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

def _at(clock: str) -> datetime:
    """This moment of her day, today."""
    hour, minute = map(int, clock.split(":"))
    return datetime.combine(date.today(), time(hour, minute))


LOGIC = Path(__file__).resolve().parents[1] / "miniapp/frontend/src/atelier/logic.js"
DAY = date(2026, 12, 6)                              # a first Sunday: weekly and monthly fall on it


def _routine(n, name, kind, steps, **extra):
    return {"id": n, "name": name, "schedule_kind": kind, "periodicity": None, "every_n_days": None, "attrs": {},
            "steps": [{"order": i + 1, "text": s} for i, s in enumerate(steps)], **extra}


ROUTINES = [
    _routine(1, "умывание", "daily_am", ["вода", "крем", "крем для рук, если сохнут"]),
    _routine(2, "перед сном", "daily_pm", ["щётка"]),
    _routine(3, "пить воду в течение дня", None, ["стакан"]),
    _routine(4, "Днём: спрей", None, ["спрей"]),
    _routine(5, "маска", "every_n_days", ["маска"], every_n_days=3),
    _routine(6, "пилинг", "weekly", ["пилинг"]),
    _routine(7, "ногти", "monthly", ["пилочка"]),
    _routine(8, "стрижка", "rare", ["запись"]),
    _routine(9, "месячные", "rare", ["Утро: таблетка", "На ночь: грелка", "отдых"], attrs={"on_since": "2026-12-05"}),
    _routine(10, "без графика", None, ["шаг"]),
]


def test_the_day_is_the_same_as_on_the_atelier_screen():
    days = [DAY + timedelta(days=k) for k in range(-3, 35)]
    script = (f"import {{ careDay, situational }} from {json.dumps(LOGIC.as_uri())};"
              f"const r = {json.dumps(ROUTINES, ensure_ascii=False)};"
              f"console.log(JSON.stringify({json.dumps([d.isoformat() for d in days])}.map((d) => careDay(r, d).flatMap("
              "(g) => g.routines.map((x) => [g.part, x.id, x.steps.map((s, i) => [s.order ?? i + 1, s.text, situational(s)])])))))")
    screen = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                       check=True).stdout)
    codes = care_day.PART_CODES
    for day, theirs in zip(days, screen):
        ours = [[i["part"], int(i["id"].split("-")[1]), [[int(s["id"]), s["title"], s["situational"]] for s in i["steps"]]]
                for i in care_day.day_items(ROUTINES, day, set(), "x")]
        assert ours == [[codes[p], n, steps] for p, n, steps in theirs], day


@pytest.fixture
def routine(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    def wipe():
        with get_engine().begin() as c:
            for table in ("obraz_care_marks", "obraz_routines"):
                c.execute(text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": OWNER})
    wipe()
    yield repo.create_routine(OWNER, {"name": "умывание", "schedule_kind": "daily_am", "steps": ["вода", "крем"]})["id"]
    atelier.set_gateway(None)
    wipe()


@pytest.fixture
def fake():
    return FakeAtelier()


@pytest.fixture(params=["local", "api"])
def gate(request, fake):
    value = LocalAtelier() if request.param == "local" else ApiAtelier("http://atelier.test", READ, WRITE, OWNER,
                                                                         transport=fake.transport)
    atelier.set_gateway(value)
    return value


def _tick(gate, routine, action="done", step="1"):
    today = date.today()
    return gate.today_act(OWNER, item_id=f"routine-{routine}", step_id=step, action=action, day=today,
                          key="test-key-0001", today=today)


def test_a_tick_is_the_screens_tick_and_twice_is_once(gate, routine):
    today = date.today()
    _tick(gate, routine)
    _tick(gate, routine)
    assert len(care.list_marks(OWNER, today, today)) == 1
    assert [s["done"] for s in gate.today(OWNER, today)["items"][0]["steps"]] == [True, False]
    _tick(gate, routine, "undo")
    assert care.list_marks(OWNER, today, today) == []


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


async def test_no_care_today_means_no_card(tmp_path):
    atelier.set_gateway(LocalAtelier())
    with patch.object(route, "get_user_id", AsyncMock(return_value="test-nobody")), \
         patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))):
        assert (await route.today_modules(1))["modules"] == []
    atelier.set_gateway(None)


@pytest.mark.parametrize("clock,back,part", [("23:59", 0, "evening"), ("00:30", 1, "evening"), ("03:59", 1, "evening"),
                                             ("04:00", 0, "morning")])
async def test_until_the_night_ends_the_care_is_of_the_evening_before(routine, clock, back, part):
    atelier.set_gateway(LocalAtelier())
    day = date.today() - timedelta(days=back)
    with patch.object(route, "get_user_id", AsyncMock(return_value=OWNER)), \
         patch.object(route, "today_user_tz", AsyncMock(return_value=(date.today(), 3))), \
         patch.object(route.care_day, "local_now", return_value=_at(clock)):
        shown = await route.today_modules(1)
        assert (shown["day"], shown["part"]) == (day.isoformat(), part)
        await route.today_module_act("atelier", route.ActBody(item_id=f"routine-{routine}", step_id="1", action="done",
                                                              day=shown["day"], key="test-key-0001"), 1)
    assert [m["done_on"] for m in care.list_marks(OWNER, day, day)] == [day.isoformat()]


@pytest.mark.parametrize("clock,back", [("23:59", 0), ("00:30", 1), ("03:59", 1), ("04:00", 0)])
async def test_the_atelier_screen_gets_the_same_care_day(clock, back):
    from miniapp.backend.routes import obraz
    with patch.object(obraz, "today_user_tz", AsyncMock(return_value=(date.today(), 3))), \
         patch("miniapp.backend.routes.weather.weather_without_tip", AsyncMock(return_value=None)), \
         patch.object(obraz.care_day, "local_now", return_value=_at(clock)):
        got = await obraz.today_context(OWNER, 1)
    assert got["today"] == date.today().isoformat()                # tasks, weather and the look keep the calendar day
    assert got["care_day"] == (date.today() - timedelta(days=back)).isoformat()
