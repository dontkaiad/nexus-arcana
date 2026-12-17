"""tests/test_recurring_unanswered.py — повтор без ответа не застревает до рестарта (Nexus и Arcana).

Прогон во времени (freezegun): серия «ежедневно», живое «🔔» ушло и осталось без ответа. Раньше periodic
re-arm пропускал повторяющиеся целиком, и серия стояла до рестарта. Теперь, когда наступает срок
следующего цикла, серия сдвигается (``shift_cycle``) и приходит ОДНО сообщение за пропущенное.

Харнессы и подмены PG — из tests/test_reminder_parity.py (те же, что гоняют паритет двух ботов).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from freezegun import freeze_time

from test_reminder_parity import ITEM_ID, MSK, TG_IDS, Spec, _now, _run, _wall

T0 = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)     # 09:00 МСК


async def _fire_due_jobs(h) -> None:
    """Как APScheduler: job с run_date <= now исполняется и снимается."""
    for jid, job in list(h.sched.jobs.items()):
        if job.run_date <= _now():
            del h.sched.jobs[jid]
            await job.func()


async def _tick_until(h, clock, end: datetime, step_min: int = 5) -> None:
    """Время идёт, jobs срабатывают, каждые step_min — periodic re-arm (в проде раз в 90 с)."""
    while _now() < end:
        clock.tick(timedelta(minutes=step_min))
        await _fire_due_jobs(h)
        await h.flow.restore(periodic=True)


def _kinds(sent, chat: int) -> list:
    return ["🔔" if t.startswith("🔔") else "⏰ Пропущено" if t.startswith("⏰ <b>Пропущено") else t
            for c, t in sent if c == chat]


async def sc_three_days_without_an_answer(h):
    with freeze_time(T0) as clock:
        h.specs[ITEM_ID] = Spec(reminder=T0 + timedelta(hours=1), repeat="Ежедневно")   # 10:00 МСК
        await h.flow.restore()                                                           # рестарт: ставит job
        await _tick_until(h, clock, T0 + timedelta(days=3, hours=3))                     # до 12:00 МСК 20.12
        h.alive_until = h.sched.jobs and max(j.run_date for j in h.sched.jobs.values())
        h.now_at_end = _now()


@pytest.mark.parametrize("system", ["nexus", "arcana"])
async def test_an_unanswered_series_keeps_moving_for_three_days_one_message_per_cycle(system):
    captured = {}

    async def scenario(h):
        await sc_three_days_without_an_answer(h)
        captured["alive_until"], captured["now"] = h.alive_until, h.now_at_end

    r = await _run(system, scenario)
    for chat in TG_IDS:                                   # оба аккаунта владельца получают одно и то же
        # 17.12 «🔔» (живое) → 18.12 серия сдвинута одним «Пропущено» → 19.12 «🔔» → 20.12 «Пропущено».
        # Никогда не два сообщения за цикл и никогда тишина на несколько циклов.
        assert _kinds(r["sent"], chat) == ["🔔", "⏰ Пропущено", "🔔", "⏰ Пропущено"], r["sent"]
    # серия жива: впереди стоит job на будущее время, а не «застряла в прошлом»
    assert captured["alive_until"] and captured["alive_until"] > captured["now"]


async def test_both_bots_walk_the_same_three_days():
    nexus = await _run("nexus", sc_three_days_without_an_answer)
    arcana = await _run("arcana", sc_three_days_without_an_answer)
    assert nexus == arcana


@pytest.mark.parametrize("system", ["nexus", "arcana"])
async def test_nothing_is_sent_on_top_of_a_live_reminder_inside_the_cycle(system):
    """Живое «🔔» ушло, цикл ещё идёт: sweep'ы весь остаток суток молчат (без «Пропущено» поверх)."""
    async def scenario(h):
        with freeze_time(T0) as clock:
            h.specs[ITEM_ID] = Spec(reminder=T0 + timedelta(hours=1), repeat="Ежедневно")
            await h.flow.restore()
            await _tick_until(h, clock, T0 + timedelta(hours=1, minutes=23 * 60 + 30))   # до 09:30 МСК 18.12

    r = await _run(system, scenario)
    for chat in TG_IDS:
        assert _kinds(r["sent"], chat) == ["🔔"]


@pytest.mark.parametrize("system", ["nexus", "arcana"])
async def test_restart_after_the_periodic_shift_does_not_repeat_it(system):
    """Серия сдвинута periodic'ом → рестарт (pass 1) только ставит job: ни сообщений, ни второго job'а."""
    async def scenario(h):
        with freeze_time(T0) as clock:
            h.specs[ITEM_ID] = Spec(reminder=T0 + timedelta(hours=1), repeat="Ежедневно")
            await h.flow.restore()
            await _tick_until(h, clock, T0 + timedelta(days=1, hours=2))     # 18.12 после 10:00: сдвиг был
            before = len(h.bot.sent)
            h.sched.jobs.clear()                                             # рестарт: jobs в памяти потеряны
            await h.flow.restore()
            await h.flow.restore(periodic=True)
            assert len(h.bot.sent) == before
            assert len(h.sched.jobs) == 1
            assert _wall(h.specs[ITEM_ID].reminder) > _wall(_now())

    await _run(system, scenario)


@pytest.mark.parametrize("repeat_time", ["", "10:00"])
@pytest.mark.parametrize("system", ["nexus", "arcana"])
async def test_the_shift_waits_for_the_next_cycle_time_not_for_midnight(system, repeat_time):
    """Следующий цикл в 10:00: в 09:55 серия ещё не трогается, в 10:05 — сдвинута."""
    async def scenario(h):
        with freeze_time(T0 + timedelta(days=1)) as clock:                   # 18.12 09:00 МСК
            h.specs[ITEM_ID] = Spec(reminder=T0 + timedelta(hours=1), repeat="Ежедневно",
                                    repeat_time=repeat_time)                 # напоминание было 17.12 10:00
            clock.tick(timedelta(minutes=55))                                # 09:55
            await h.flow.restore(periodic=True)
            assert h.bot.sent == [] and not h.written
            clock.tick(timedelta(minutes=10))                                # 10:05
            await h.flow.restore(periodic=True)
            assert len(h.bot.sent) == len(TG_IDS)
            assert h.written["reminder"].startswith("2026-12-19T10:00")

    await _run(system, scenario)
