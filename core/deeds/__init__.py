"""core/deeds — one implementation of every action on a task (ADR-0079).

The bot, the Mini App, reminders and the cats call these; words, buttons and reactions stay in the channel.
Rules: the owner is required; twice is once (the claim is one conditional update); the row is written first and
every other effect runs on its own, so a failure of one is logged and never loses the record.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from core.date_extract import to_local_wall
from core.deeds import expenses, ports
from core.deeds.money import asked_amount, note_amount
from core.recurrence import next_cycle_anchored, parse_repeat_time
from core.reminder_scheduler import plan_done_shift
from core.repos.pg_tasks_repo import PgTasksRepo

logger = logging.getLogger("core.deeds")

_repo = PgTasksRepo()

DONE, SHIFTED, MARKED = "done", "shifted", "marked"                  # a one-off closed · a series moved · counted, not moved
ALREADY, CLOSED, NOT_FOUND, FAILED = "already_done", "closed", "not_found", "failed"
_OK = (DONE, SHIFTED, MARKED)


@dataclass
class Expense:
    description: str
    amount: float
    finance_id: str


@dataclass
class Ask:
    """«Записать расход?»: the note names a sum without a currency; nothing is written until «Да»."""
    amount: float
    cycle: str
    task_id: str


@dataclass
class Done:
    outcome: str
    title: str = ""
    recurring: bool = False
    next_wall: str = ""             # the next time of a series, local wall clock
    streak: Optional[dict] = None   # the owner's daily streak, when this «done» changed it
    expense: Optional[Expense] = None
    ask: Optional[Ask] = None
    repeat: str = ""                # a work's repeat word («Еженедельно»)

    @property
    def ok(self) -> bool:
        return self.outcome in _OK

    @property
    def next_date(self) -> str:
        return self.next_wall[:10]


def is_recurring(task) -> bool:
    """A repeat code or a repeat time: such a task is never closed, its series goes on."""
    if not task:
        return False
    return (getattr(task, "repeat", "") or "") not in ("", "Нет") or bool((getattr(task, "repeat_time", "") or "").strip())


def repeat_kind(task) -> str:
    """The repeat code of a series; a series with only a repeat time («every 3 days») steps as a daily one."""
    return task.repeat if task.repeat not in ("", "Нет", None) else "Ежедневно"


def deadline_wall(task, tz_offset: int) -> str:
    """The deadline as a local wall string: the date for «all day», empty when there is none."""
    if not task or not task.deadline:
        return ""
    if getattr(task, "deadline_all_day", False):
        return task.deadline[:10]
    return to_local_wall(task.deadline, tz_offset)


def _reminder_wall(task, tz_offset: int) -> str:
    return to_local_wall(task.reminder, tz_offset) if task and task.reminder else ""


def series_place(task) -> "tuple[str, str]":
    """(reminder, deadline) of this cycle by its series when the task was moved for one time (#751), else two empty."""
    return tuple(getattr(task, "series", None) or ("", ""))


def _zone(tz_offset: int) -> timezone:
    return timezone(timedelta(hours=tz_offset))


def _with_zone(wall: str, tz_offset: int) -> str:
    return f"{wall}{tz_offset:+03d}:00" if "T" in wall else wall


async def _owned(task_id: str, user_id: str):
    if not user_id or not task_id:
        return None
    try:
        task = await _repo.retrieve_page(task_id, user_id)
    except (ValueError, TypeError):
        return None
    return task if task and task.user_id == user_id else None


async def _quietly(what: str, step):
    """An effect of an action: its failure is logged, the record and the other effects stay."""
    try:
        return await step()
    except Exception as e:  # noqa: BLE001
        logger.warning("deeds: %s failed: %s", what, type(e).__name__)
        return None


async def _tz(tg_id: int, tz_offset: Optional[int]) -> int:
    if tz_offset is not None:
        return int(tz_offset)
    return await ports.tz(tg_id) if ports.tz else 3          # a port: core.location pulls more than Zarya carries


async def _close_message(task_id: str, source: str) -> None:
    from core.bot_notify import clear_task_reminder
    if source == "miniapp":
        await clear_task_reminder(task_id, bot="nexus")
    else:
        await clear_task_reminder(task_id, bot="nexus", said="отмечено")


async def _daily_streak(tg_id: int, tz_offset: int, source: str, task_id: str):
    from core.day_streak import update_streak
    return await update_streak(tg_id, tz_offset, source=source, task_id=task_id)


async def _task_streak(tg_id: int, task, today: str) -> None:
    from core.task_streaks import update_task_streak
    update_task_streak(user_id=tg_id, task_id=task.id, task_title=task.title,
                       repeat_kind=repeat_kind(task),
                       today_local=today, interval_days=parse_repeat_time(task.repeat_time or "")[1])


async def _arm(task, *, chat_id: int, tz_offset: int, reminder: str, deadline: str) -> None:
    if ports.jobs:
        await ports.jobs.arm(task.id, task.title, chat_id=chat_id, tz_offset=tz_offset, reminder_wall=reminder,
                             deadline_wall=deadline, duration_min=task.duration_min)


async def _remove_jobs(task_id: str) -> None:
    if ports.jobs:
        ports.jobs.remove(task_id)


async def _complete_booking(task_id: str, user_id: str) -> None:
    from core.booking.linkage import complete_linked_booking
    await complete_linked_booking(user_id=user_id, nexus_task_id=task_id)


async def _spend(task, *, tg_id: int, cycle: str, made_on: str, write: bool) -> Optional[Expense]:
    """The expense of the note, once per cycle. ``write=False``: the money is written already, the cycle is only
    taken, so that a later «done» of it does not write it again."""
    note = (task.note or "").strip()
    paid = note_amount(note) or (not write and asked_amount(note))       # closed by the expense: nothing to ask later
    if not paid or not expenses.claim(task.id, cycle, made_on):
        return None
    if not write:
        return None
    try:
        written = await ports.spend(note, task.user_id, tg_id) if ports.spend else None
    except Exception:
        expenses.release(task.id, cycle)
        raise
    if not written:
        expenses.release(task.id, cycle)
        return None
    description, amount, _category, finance_id = written
    expenses.record(task.id, cycle, finance_id)
    return Expense(description, amount, str(finance_id))


async def _delete_expense(finance_id: str, user_id: str) -> None:
    if not ports.unspend:
        raise RuntimeError("no way to remove the expense here")      # the claim stays, the expense is still there
    await ports.unspend(finance_id, user_id)


async def _take_back(task_id: str, cycle: str, finance_id: Optional[str], user_id: str) -> None:
    if finance_id:
        await _delete_expense(finance_id, user_id)
    expenses.release(task_id, cycle)


async def forget_expense(task_id: str, finance_id: str, user_id: str) -> None:
    """«Отменить» right after «done»: the expense it wrote goes, and the cycle may spend again."""
    await _delete_expense(finance_id, user_id)
    expenses.release_finance(task_id, finance_id)


async def done(task_id: str, *, user_id: str, tg_id: int, source: str, chat_id: Optional[int] = None,
               tz_offset: Optional[int] = None, spend: bool = True, now: Optional[datetime] = None) -> Done:
    """The owner's «done», from any entry. ``spend=False`` when the task is closed by the expense itself."""
    task = await _owned(task_id, user_id)
    if not task:
        return Done(NOT_FOUND)
    recurring = is_recurring(task)
    result = Done(FAILED, title=task.title, recurring=recurring)
    if task.status == "Archived":
        result.outcome = CLOSED
        return result
    tz = await _tz(tg_id, tz_offset)
    local = (now or datetime.now(timezone.utc)).astimezone(_zone(tz))
    today = local.strftime("%Y-%m-%d")
    stamp = local.replace(microsecond=0)
    reminder, deadline = _reminder_wall(task, tz), deadline_wall(task, tz)
    result.next_wall = deadline or reminder

    if recurring:
        day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        outcome, new_reminder, new_deadline = plan_done_shift(
            repeat_kind(task), task.repeat_time, reminder, deadline, tz, now=local, series=series_place(task))
        dates = {}
        if outcome == SHIFTED and any(series_place(task)):       # it was moved for this one time: back to its place, all of it
            dates = {"Дедлайн": {"date": {"start": _with_zone(new_deadline, tz)} if new_deadline else None},
                     "Напоминание": {"date": {"start": _with_zone(new_reminder, tz)} if new_reminder else None},
                     "Место в серии": None}
        elif outcome == SHIFTED:
            if task.deadline and new_deadline:
                dates["Дедлайн"] = {"date": {"start": _with_zone(new_deadline, tz)}}
            if new_reminder:
                dates["Напоминание"] = {"date": {"start": _with_zone(new_reminder, tz)}}
        # one update: a failure leaves the series as it was, so the next press can do it
        if not await _repo.claim_cycle(task.id, user_id, done_at=stamp, day_start=day_start, props=dates):
            result.outcome = ALREADY
            return result
        result.outcome = outcome
        if outcome == SHIFTED:
            result.next_wall = new_deadline or new_reminder
    else:
        if task.status == "Done" or not await _repo.claim_done(task.id, user_id, done_at=stamp):
            result.outcome = ALREADY
            return result
        result.outcome, result.next_wall = DONE, ""

    await _quietly("journal", lambda: _repo.record_completion(task.id, done_by=str(tg_id or ""), source=source))
    if recurring:
        await _quietly("task streak", lambda: _task_streak(tg_id, task, today))
        if result.outcome == SHIFTED:
            await _quietly("jobs", lambda: _arm(task, chat_id=chat_id or tg_id, tz_offset=tz,
                                                reminder=new_reminder, deadline=new_deadline))
    else:
        await _quietly("jobs", lambda: _remove_jobs(task.id))
        await _quietly("booking", lambda: _complete_booking(task.id, task.user_id))
    result.streak = await _quietly("daily streak", lambda: _daily_streak(
        tg_id, tz, f"{source}_{'recurring' if recurring else 'task'}_done", task.id))
    await _quietly("reminder message", lambda: _close_message(task.id, source))
    # a series is paid once per cycle: the date it was due, not the day of the press
    cycle = ((reminder or deadline)[:10] or today) if recurring else expenses.ONCE
    result.expense = await _quietly("expense", lambda: _spend(
        task, tg_id=tg_id, cycle=cycle, made_on=today, write=spend))
    if spend:
        result.ask = await _quietly("expense question", lambda: _offer(task, cycle=cycle, made_on=today))
    return result


async def _offer(task, *, cycle: str, made_on: str) -> Optional[Ask]:
    amount = asked_amount(task.note or "")
    if not amount or not expenses.offer(task.id, cycle, made_on):
        return None
    return Ask(amount, cycle, str(task.id))


async def confirm_expense(task_id: str, cycle: str, *, user_id: str, tg_id: int) -> Done:
    """«Да» to «записать расход?»: once per question. ALREADY — answered, taken back or never asked."""
    task = await _owned(task_id, user_id)
    if not task:
        return Done(NOT_FOUND)
    amount = asked_amount(task.note or "")
    closed = task.status == "Archived" or (not is_recurring(task) and task.status != "Done")
    made_on = None if closed or not amount else expenses.take_offer(task.id, cycle)
    if made_on is None or not expenses.claim(task.id, cycle, made_on):
        return Done(ALREADY, title=task.title)
    try:
        written = await ports.spend(task.note.strip(), task.user_id, tg_id, amount=amount) if ports.spend else None
    except Exception as e:  # noqa: BLE001
        logger.warning("deeds: asked expense failed: %s", type(e).__name__)
        written = None
    if not written:                                           # «Да» may be pressed again
        expenses.release(task.id, cycle)
        expenses.offer(task.id, cycle, made_on)
        return Done(FAILED, title=task.title)
    description, amount, _category, finance_id = written
    expenses.record(task.id, cycle, finance_id)
    return Done(DONE, title=task.title, expense=Expense(description, amount, str(finance_id)))


async def decline_expense(task_id: str, cycle: str, *, user_id: str) -> Done:
    """«Нет»: nothing is written, the question is closed. ALREADY — there was no question to close."""
    task = await _owned(task_id, user_id)
    if not task:
        return Done(NOT_FOUND)
    return Done(DONE if expenses.take_offer(task.id, cycle) is not None else ALREADY, title=task.title)


async def withdraw_expense(task_id: str, cycle: str, user_id: str) -> None:
    """The «done» that asked is taken back: the question goes, and the expense «Да» wrote goes with it."""
    expenses.take_offer(task_id, cycle)
    for made_cycle, finance_id in expenses.of_cycle(task_id, cycle):
        await _take_back(task_id, made_cycle, finance_id, user_id)


async def reopen(task_id: str, *, user_id: str, tg_id: int, chat_id: Optional[int] = None,
                 tz_offset: Optional[int] = None) -> Done:
    """Back to «Not started»: the completion time cleared, the jobs set again, the expense of that «done» removed."""
    task = await _owned(task_id, user_id)
    if not task or not await _repo.reopen(task_id, user_id):
        return Done(NOT_FOUND)
    tz = await _tz(tg_id, tz_offset)
    now_local = datetime.now(_zone(tz))
    marked_on = (to_local_wall(task.completed_at, tz)[:10] if task.completed_at else now_local.strftime("%Y-%m-%d"))
    for cycle, finance_id in expenses.made_by(task.id, marked_on):
        await _quietly("expense removal", lambda: _take_back(task.id, cycle, finance_id, user_id))
    expenses.drop_offers(task.id, marked_on)
    reminder = _reminder_wall(task, tz)
    if reminder < now_local.strftime("%Y-%m-%dT%H:%M"):
        reminder = ""                        # a passed reminder sets no job: the deadline ping stays
    await _quietly("jobs", lambda: _arm(task, chat_id=chat_id or tg_id, tz_offset=tz,
                                        reminder=reminder, deadline=deadline_wall(task, tz)))
    return Done(DONE, title=task.title, recurring=is_recurring(task))


async def finish(task_id: str, *, user_id: str, source: str, journal: bool = True) -> Done:
    """Closed for good, a series too: a cat's course or visit ended, the sitter did a one-off. Not the owner's own
    «done»: no daily streak and no expense."""
    task = await _owned(task_id, user_id)
    if not task:
        return Done(NOT_FOUND)
    if not await _repo.claim_done(task.id, user_id, done_at=datetime.now(timezone.utc).replace(microsecond=0)):
        return Done(ALREADY, title=task.title)
    if journal:
        await _quietly("journal", lambda: _repo.record_completion(task.id, source=source))
    await _quietly("jobs", lambda: _remove_jobs(task.id))
    await _quietly("booking", lambda: _complete_booking(task.id, task.user_id))
    await _quietly("reminder message", lambda: _close_message(task.id, source))
    return Done(DONE, title=task.title)


async def sitter_advance(task, *, owner_tg: int, tz_offset: int, cycle: datetime) -> Optional[datetime]:
    """The sitter's own contract: the series steps from the cycle they name; a one-off is closed. No daily streak of
    the owner and no expense. The completion of the cycle is recorded by the caller (`care.record_cycle_done`)."""
    local = _zone(tz_offset)
    now_local = datetime.now(local).replace(microsecond=0)
    if not is_recurring(task):
        await finish(task.id, user_id=task.user_id, source="sitter", journal=False)   # the cycle row is the journal
        return None
    _, interval = parse_repeat_time(task.repeat_time or "")
    series = series_place(task)
    after = datetime.now(timezone.utc)
    if any(series):                           # moved for one time: the step is from its place in the series, past the moved cycle
        after = max(after, cycle).astimezone(local).replace(hour=23, minute=59)
        cycle = datetime.fromisoformat(series[0] or series[1]).replace(tzinfo=local)
    nxt = next_cycle_anchored(cycle.astimezone(local), repeat_kind(task), interval, after)
    nxt = nxt.replace(microsecond=0)          # the adapter's parser does not read microseconds: it would write NULL
    props = {"Напоминание": {"date": {"start": nxt.isoformat()}},
             "Время завершения": {"date": {"start": now_local.isoformat()}},
             "Статус": {"status": {"name": "In progress"}}}
    if any(series):
        days = nxt.date() - cycle.astimezone(local).date()
        back = series[1] and (datetime.fromisoformat(series[1]) + days).strftime("%Y-%m-%dT%H:%M" if "T" in series[1] else "%Y-%m-%d")
        props["Дедлайн"] = {"date": {"start": _with_zone(back, tz_offset)} if back else None}
        props["Место в серии"] = None
    elif task.deadline:
        try:
            old = datetime.fromisoformat(task.deadline.replace("Z", "+00:00"))
            moved = (old + (nxt - cycle.astimezone(local))).replace(microsecond=0)
            props["Дедлайн"] = {"date": {"start": moved.isoformat()}}
        except ValueError as e:
            logger.warning("deeds: sitter deadline shift failed: %s", type(e).__name__)
    await _repo.set_props(task.id, props, user_id=task.user_id)
    await _quietly("jobs", lambda: _arm(task, chat_id=owner_tg, tz_offset=tz_offset,
                                        reminder=nxt.strftime("%Y-%m-%dT%H:%M"), deadline=""))
    await _quietly("task streak", lambda: _task_streak(owner_tg, task, now_local.date().isoformat()))
    await _quietly("reminder message", lambda: _close_message(task.id, "sitter"))
    return nxt


from core.deeds.cancelling import cancel, restore  # noqa: E402 — each action lives in its own file
from core.deeds.creating import create  # noqa: E402
from core.deeds.editing import edit  # noqa: E402
from core.deeds.moving import move  # noqa: E402


async def open_tasks(user_id: str) -> list:
    """What the owner has to do now."""
    return await _repo.active(user_id)


async def snapshot(task_id: str, *, user_id: str) -> Optional[dict]:
    """The row and its journal before an action, for «Вернуть»."""
    return await _repo.snapshot(task_id, user_id) if await _owned(task_id, user_id) else None


async def changed_since(task_id: str, before: Optional[dict], *, user_id: str) -> Optional[dict]:
    """Only what the action changed: what somebody changed elsewhere in the row is not undone with it."""
    after = await snapshot(task_id, user_id=user_id)
    if not before or not after:
        return None
    return {"row": {k: v for k, v in before["row"].items() if after["row"].get(k) != v}, "journal": before["journal"]}


async def put_back(task_id: str, *, user_id: str, tg_id: int, before: Optional[dict]) -> bool:
    """The row as it was, and its jobs armed by it."""
    if not before or not await _owned(task_id, user_id):
        return False
    await _repo.restore(task_id, before["row"], before["journal"], user_id)
    task = await _owned(task_id, user_id)
    tz = await _tz(tg_id, None)
    now_local = datetime.now(_zone(tz))
    reminder = _reminder_wall(task, tz)
    if reminder < now_local.strftime("%Y-%m-%dT%H:%M"):
        reminder = ""
    await _quietly("jobs", lambda: _remove_jobs(task.id))
    await _quietly("jobs", lambda: _arm(task, chat_id=tg_id, tz_offset=tz, reminder=reminder,
                                        deadline=deadline_wall(task, tz)))
    return True
