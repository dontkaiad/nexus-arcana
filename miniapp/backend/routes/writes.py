"""miniapp/backend/routes/writes.py — POST-endpoints для wave 3.

Все эндпоинты требуют initData (current_user_id). Общий подход:
- проверяем, что страница принадлежит юзеру (по 🪪 Пользователи relation),
  иначе 404 (не выдаём подсказок о существовании чужих записей).
- принимаем только поля, известные из Notion-схемы. Всё остальное игнорируем.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date as date_type, datetime, timedelta, timezone
from html import escape as _esc
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from core.arcana_gate import works as works_gate
from core import arcana_gate
from core import memory_secrets
from core.atelier import appearance, care_list
from core import categories
from core import deeds
from core.date_extract import to_local_wall
from core.props import _title, _select, _status, _number, _date, _relation
from core.repos.finance_repo import FinanceRepo
from core.user_manager import get_user_id
from core.bot_notify import notify_user

from arcana.repos.pg_rituals_repo import PgRitualsRepo as _PgRitualsRepoClass
_rituals_pg_repo = _PgRitualsRepoClass()
from arcana.repos.pg_works_repo import PgWorksRepo as _PgWorksRepoClass
_works_pg_repo = _PgWorksRepoClass()


# Emoji-приоритет из фронта (PRIOS) → лейбл для PgWorksRepo.create (#203)
_WORK_PRIO_LABEL = {"🔴": "Срочно", "🟡": "Важно", "⚪": "Можно потом"}
from core.repos.pg_nexus_lists_repo import (
    PgNexusListsRepo as _PgNexusListsRepoClass,
    PgArcanaInventoryRepo as _PgArcanaInventoryRepoClass,
)
_nexus_lists_repo = _PgNexusListsRepoClass()
_arcana_inv_repo = _PgArcanaInventoryRepoClass()

from arcana.repos.pg_sessions_repo import PgSessionsRepo as _PgSessionsRepoClass
_sessions_pg_repo = _PgSessionsRepoClass()

from arcana.repos.clients_repo import ClientsRepo as _ClientsRepoClass
from arcana.repos.pg_clients_repo import PgClientsRepo as _PgClientsRepoClass
_clients_repo = _ClientsRepoClass()
_pg_clients_repo = _PgClientsRepoClass()

# Notion label → PG type code for client create/edit
_CLIENT_TYPE_TO_CODE = {
    "🤝 Платный":   "paid",
    "🎁 Бесплатный": "free",
}

from core.deeds import _repo as _tasks_pg_repo  # noqa: E402 — the instance the actions use

from core.repos.pg_memory_repo import PgMemoryRepo as _PgMemoryRepoClass
_memory_repo = _PgMemoryRepoClass()
_fin_repo = FinanceRepo()

from miniapp.backend.auth import current_user_id
from miniapp.backend.undo import rearm_task, undo, undoable
from core.repos.idempotency_repo import idempotent
from miniapp.backend._helpers import (
    BOT_NEXUS,
    to_local_date,
    today_user_tz,
)

logger = logging.getLogger("miniapp.writes")

router = APIRouter()


# #258: nexus.handlers.finance._check_budget_limit ожидает aiogram Message
# (message.answer(...) / message.from_user.id) — у Mini App нет чата, только
# tg_id. Вместо рефакторинга _check_budget_limit под message-агностичный
# интерфейс (много вызывающих мест в боте) — тонкая заглушка: .answer()
# уходит в notify_user (та же личка), .from_user.id — для внутреннего
# анти-спам сета _limit_suggested. reply_markup игнорируется (кнопка «хочешь
# лимит?» неинтерактивна без чата) — это единственная урезанная часть.
def _fake_bot_message(tg_id: int):
    from types import SimpleNamespace

    async def _answer(text, parse_mode=None, reply_markup=None):
        await notify_user(tg_id, text, bot="nexus")

    return SimpleNamespace(from_user=SimpleNamespace(id=tg_id), answer=_answer)


# ── Ownership check (PG tasks) ───────────────────────────────────────────────

async def _load_owned_task(task_id: str, user_id: str) -> _PgTask:
    """Загружает задачу из PG и проверяет владение. 404 если нет доступа."""
    try:
        task = await _tasks_pg_repo.retrieve_page(task_id, user_id)
    except Exception as e:
        logger.warning("retrieve_page failed for %s: %s", task_id[:8] if task_id else "?", e)
        raise HTTPException(status_code=404, detail="not found")
    if not task:
        raise HTTPException(status_code=404, detail="not found")
    if not user_id or task.user_id != user_id:          # a task with no owner is nobody's (ADR-0079)
        raise HTTPException(status_code=404, detail="not found")
    return task


async def _reschedule_task_reminder(
    task_id: str, tg_id: int, title: str, local_dt: str, tz_offset: int,
) -> None:
    """Перепланировать APScheduler-job напоминания задачи в текущем процессе.

    miniapp backend поднимается внутри процесса Nexus-бота (nexus_bot.py),
    поэтому write-эндпоинт дотягивается до общего AsyncIOScheduler и
    напоминание срабатывает без рестарта. `local_dt` — наивное локальное
    'YYYY-MM-DDTHH:MM'; `_schedule_reminder` сам клеит tz_offset и
    replace_existing'ит старый job. Никогда не бросает — провал
    планирования не должен валить write-действие (на худой конец job
    восстановится через restore_reminders_on_startup).
    """
    try:
        from nexus.handlers.tasks import _schedule_reminder
        await _schedule_reminder(tg_id, title, local_dt, task_id, tz_offset)
    except Exception as e:
        logger.warning("live reminder reschedule failed for %s: %s", (task_id or "?")[:8], e)


# ═══════════════════════════════════════════════════════════════
# TASKS
# ═══════════════════════════════════════════════════════════════

def _register_deed_ports() -> None:
    """The scheduler and the expense of a note live in the bot's handlers; importing them registers both."""
    try:
        import nexus.handlers.tasks  # noqa: F401
    except Exception as e:  # noqa: BLE001
        logger.warning("deed ports are not registered: %s", type(e).__name__)


@router.post("/tasks/{task_id}/done")
@undoable("task")
async def task_done(
    task_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    _register_deed_ports()
    _, tz_offset = await today_user_tz(tg_id)
    res = await deeds.done(task_id, user_id=(await get_user_id(tg_id)) or "", tg_id=tg_id, source="miniapp",
                           tz_offset=int(tz_offset))
    if res.outcome == deeds.NOT_FOUND:
        raise HTTPException(status_code=404, detail="not found")
    if res.outcome == deeds.CLOSED:
        raise HTTPException(status_code=409, detail="task is cancelled")
    if res.outcome == deeds.FAILED:
        raise HTTPException(status_code=500, detail="failed to update status")
    if res.recurring:
        answer: dict[str, Any] = {"ok": True, "status": "In progress", "outcome": res.outcome,
                                  "done_today": True, "next": res.next_date or None}
    else:
        answer = {"ok": True, "status": "Done"}
    if res.expense:
        answer["expense"] = {"amount": res.expense.amount, "description": res.expense.description}
        answer["finance_id"] = res.expense.finance_id
    if res.ask:
        answer["ask_expense"] = {"amount": res.ask.amount, "cycle": res.ask.cycle, "task_id": res.ask.task_id}
    return answer


class ExpenseAnswer(BaseModel):
    cycle: str = Field(min_length=1, max_length=10)
    write: bool


@router.post("/tasks/{task_id}/expense")
async def task_expense(
    task_id: str,
    body: ExpenseAnswer,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """«Да» / «Нет» on «записать расход?» after «done»."""
    _register_deed_ports()
    user_id = (await get_user_id(tg_id)) or ""
    if body.write:
        res = await deeds.confirm_expense(task_id, body.cycle, user_id=user_id, tg_id=tg_id)
    else:
        res = await deeds.decline_expense(task_id, body.cycle, user_id=user_id)
    if res.outcome == deeds.NOT_FOUND:
        raise HTTPException(status_code=404, detail="not found")
    if res.outcome == deeds.FAILED:
        raise HTTPException(status_code=500, detail="expense not written")
    spent = res.expense and {"amount": res.expense.amount, "description": res.expense.description}
    return {"ok": True, "expense": spent}


@router.post("/tasks/{task_id}/reopen")
async def task_reopen(
    task_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    _register_deed_ports()
    _, tz_offset = await today_user_tz(tg_id)
    res = await deeds.reopen(task_id, user_id=(await get_user_id(tg_id)) or "", tg_id=tg_id, tz_offset=int(tz_offset))
    if not res.ok:
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True}


class UndoBody(BaseModel):
    token: str = Field(min_length=8, max_length=64)


@router.post("/undo")
async def undo_last(body: UndoBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    await undo(body.token, tg_id)
    return {"ok": True}


class PostponeBody(BaseModel):
    days: Optional[int] = Field(default=None, ge=1, le=365)
    date: Optional[str] = None  # YYYY-MM-DD, абсолютная новая дата дедлайна
    time: Optional[str] = None  # HH:MM, время напоминания (локальное)
    meeting: bool = False       # tasks: «да» на вопрос про встречу


async def _move(task_id: str, tg_id: int, user_id: str, tz_offset: int, *, meeting: bool, **what):
    """core/deeds.move for the app: the meeting is asked about first, a refusal is an HTTP answer."""
    from core.deeds import move, moving

    _register_deed_ports()
    try:
        res = await move(task_id, user_id=user_id, tg_id=tg_id, tz_offset=tz_offset,
                         meeting=moving.MEETING_CONFIRMED if meeting else moving.MEETING_ASK, **what)
    except Exception as e:  # noqa: BLE001
        logger.error("task move failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="failed to move the task")
    if res.outcome == moving.PAST_REMINDER:
        raise HTTPException(status_code=400, detail={"code": "past_reminder",
                                                     "message": "Это время напоминания уже прошло, ничего не поменял"})
    if res.outcome == moving.ASK_MEETING:
        raise HTTPException(status_code=409, detail={"code": "meeting",
                                                     "message": "Перенести и встречу? Друг получит сообщение"})
    if res.outcome == moving.SLOT_TAKEN:
        raise HTTPException(status_code=409, detail={"code": "slot_taken",
                                                     "message": "Это время занято другой записью, ничего не поменял"})
    if not res.ok:
        raise HTTPException(status_code=404 if res.outcome == "not_found" else 409, detail=res.outcome)
    return res


def _said_reminder(reminder: Optional[str], task, tz_offset: int) -> Optional[str]:
    """A form sends back the reminder it was filled with: that one is not a choice, the move takes it along."""
    if reminder and task.reminder and reminder == to_local_wall(task.reminder, tz_offset):
        return None
    return reminder


def _move_news(res) -> dict[str, Any]:
    return {k: v for k, v in (("reminder_dropped", res.reminder_dropped), ("meeting_moved", res.meeting_moved),
                              ("notify_warn", res.notify_warn)) if v}


@router.post("/tasks/{task_id}/postpone")
@undoable("task")
async def task_postpone(
    task_id: str,
    body: PostponeBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    # a retried «на N дней» counts once
    key = idempotency_key if isinstance(idempotency_key, str) else None
    return await idempotent(tg_id, key, lambda: _task_postpone(task_id, body, tg_id))


async def _task_postpone(task_id: str, body: "PostponeBody", tg_id: int) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    task = await _load_owned_task(task_id, user_id)
    today_date, tz_offset = await today_user_tz(tg_id)

    if body.date:
        try:
            new_date = datetime.strptime(body.date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid date, expected YYYY-MM-DD")
    else:
        base = to_local_date(task.deadline, tz_offset) if task.deadline else None
        new_date = (base or today_date) + timedelta(days=body.days if body.days is not None else 1)

    reminder: Optional[str] = None
    if body.time:
        try:
            hh, mm = body.time.split(":")
            reminder = datetime(new_date.year, new_date.month, new_date.day, int(hh), int(mm)).strftime("%Y-%m-%dT%H:%M")
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="invalid time, expected HH:MM")

    res = await _move(task_id, tg_id, user_id, tz_offset, meeting=body.meeting,
                      deadline=new_date.isoformat(), reminder=_said_reminder(reminder, task, tz_offset), once=True)
    sign = "+" if tz_offset >= 0 else "-"
    return {"ok": True, "new_date": new_date.isoformat(),
            "reminder": f"{res.reminder}:00{sign}{abs(tz_offset):02d}:00" if reminder else None, **_move_news(res)}


class TaskCancelBody(BaseModel):
    meeting: bool = False      # «да» to «Отменить и встречу?»


@router.post("/tasks/{task_id}/cancel")
@undoable("task")
async def task_cancel(
    task_id: str,
    body: Optional[TaskCancelBody] = None,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await _load_owned_task(task_id, user_id)
    res = await deeds.cancel(task_id, user_id=user_id, tg_id=tg_id, source="miniapp",
                             meeting="cancel" if body and body.meeting else "ask")
    if res.outcome == "ask_meeting":
        raise HTTPException(status_code=409, detail={"code": "meeting",
                                                     "message": "Отменить и встречу? Друг получит сообщение"})
    if res.outcome == deeds.ALREADY:
        return {"ok": True}
    if not res.ok:
        raise HTTPException(status_code=500, detail="failed to cancel")
    if not res.meeting_cancelled:
        return {"ok": True}
    return {"ok": True, "meeting_cancelled": True,
            "notify_warn": res.meeting_note.split("\n⚠️ ")[1] if "\n⚠️ " in res.meeting_note else ""}


class TaskCreateBody(BaseModel):
    title: str
    cat: Optional[str] = None
    prio: Optional[str] = None
    date: Optional[str] = None
    # #373: «🔔 Напоминание» формы — за сколько минут до срока задачи (0 = в момент срока).
    # Нужны и дата, и время срока; иначе 400, а не тихая потеря.
    reminder_min: Optional[int] = Field(default=None, ge=0, le=60 * 24 * 14)
    duration_min: Optional[int] = Field(default=None, ge=5, le=24 * 60)      # drawn on the grid of the day


class TaskEditBody(BaseModel):
    title: Optional[str] = None
    cat: Optional[str] = None
    prio: Optional[str] = None
    date: Optional[str] = None           # YYYY-MM-DD — дедлайн
    no_date: bool = False                # «Без даты»: снять срок и напоминание (#512)
    no_time: bool = False                # the day stays, the time and its reminder go
    deadline_time: Optional[str] = None  # HH:MM — время дедлайна (см. task_edit)
    time: Optional[str] = None           # HH:MM — время напоминания
    reminder_date: Optional[str] = None  # YYYY-MM-DD — дата напоминания (независимо от дедлайна)
    no_reminder: bool = False            # the ring goes, the day and the time stay
    # #241/#249: длительность в минутах — busy-калькулятор букинга берёт её
    # вместо дефолтного 1ч (core/booking/busy.py). explicit_duration отличает
    # "поле не тронуто" (None) от "юзер стёр значение, вернуть дефолт" (0/null).
    duration_min: Optional[int] = None
    explicit_duration: bool = False
    meeting: bool = False       # «да» на вопрос про встречу
    once: bool = False          # a repeating task moves this one time, its series stays (#751)
    cycle_day: Optional[date_type] = None       # the day this cycle stood on; today when not said


class TaskCatBody(BaseModel):
    cat_id: Optional[int] = None      # None — отвязать от кота


@router.post("/tasks/{task_id}/cat")
async def task_set_cat(
    task_id: str,
    body: TaskCatBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Привязать задачу к коту «Задача про кота» (или отвязать). Кот должен быть карточкой владельца."""
    user_id = (await get_user_id(tg_id)) or ""
    await _load_owned_task(task_id, user_id)
    if body.cat_id is not None:
        from core import cats_gate
        cat = await asyncio.to_thread(cats_gate.gateway().get_cat, user_id, body.cat_id)
        if not cat or cat.get("status") == "rejected":
            raise HTTPException(status_code=404, detail="cat not found")
    res = await deeds.edit(task_id, user_id=user_id, tg_id=tg_id, cat_id=body.cat_id)
    if res.outcome == deeds.CLOSED:
        raise HTTPException(status_code=409, detail="the task is cancelled")
    if not res.ok:
        raise HTTPException(status_code=500, detail="failed to update task")
    return {"ok": True, "cat_id": body.cat_id}


@router.post("/tasks/{task_id}/edit")
@undoable("task")
async def task_edit(
    task_id: str,
    body: TaskEditBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    task = await _load_owned_task(task_id, user_id)
    _today_date, tz_offset = await today_user_tz(tg_id)

    props: dict = {}
    dates: dict = {}
    repeating = bool((task.repeat_time or "").strip()) or task.repeat not in ("Нет", "", None)
    if body.no_date:
        if repeating:
            raise HTTPException(status_code=400, detail="a repeating task keeps its date")
        if body.date or body.deadline_time or body.time or body.reminder_date:
            raise HTTPException(status_code=400, detail="no_date excludes a date and a time")
        dates["deadline"] = ""
    if body.title is not None and body.title.strip():
        props["title"] = body.title.strip()
    if body.cat:
        props["category"] = body.cat
    if body.prio:
        props["priority"] = body.prio
    _, refused = await deeds.editing.check(body.cat, body.prio)      # before anything is written
    if refused:
        what = "категории" if refused[0].what == "category" else "приоритета"
        raise HTTPException(status_code=400, detail={
            "code": "unknown", "message": f"Такой {what} нет: «{refused[0].value}»"})
    if body.no_time:
        if repeating:
            raise HTTPException(status_code=400, detail="a repeating task keeps its time")
        if not task.deadline or body.date or body.deadline_time or body.time:
            raise HTTPException(status_code=400, detail="no_time takes the time off the day a task already has")
        dates.update(deadline=to_local_date(task.deadline, tz_offset).isoformat(), reminder="", keep_time=False)

    if body.date:
        try:
            new_date = datetime.strptime(body.date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid date, expected YYYY-MM-DD")
        # no time named: the move keeps the task's own, and an «all day» one stays such
        dates["deadline"] = new_date.isoformat()
        if body.deadline_time:
            try:
                dl_h, dl_m = body.deadline_time.split(":")
                dates["deadline"] = datetime(new_date.year, new_date.month, new_date.day,
                                             int(dl_h), int(dl_m)).strftime("%Y-%m-%dT%H:%M")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="invalid deadline_time, expected HH:MM")

    # Напоминание редактируется независимо от дедлайна: дата берётся из
    # reminder_date, при его отсутствии — из дедлайна (обратная совместимость
    # со старым флоу «дата + время = напоминание на день дедлайна»).
    remind_anchor = body.reminder_date or body.date
    if body.time and remind_anchor:
        try:
            rdate = datetime.strptime(remind_anchor, "%Y-%m-%d").date()
            hh, mm = body.time.split(":")
            dates["reminder"] = datetime(rdate.year, rdate.month, rdate.day,
                                         int(hh), int(mm)).strftime("%Y-%m-%dT%H:%M")
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="invalid reminder, expected date YYYY-MM-DD + time HH:MM")

    if body.no_reminder:
        if "reminder" in dates:
            raise HTTPException(status_code=400, detail="no_reminder excludes a reminder")
        dates["reminder"] = ""

    if body.explicit_duration:
        props["duration"] = body.duration_min if body.duration_min and body.duration_min > 0 else None

    if not props and not dates:
        return {"ok": True, "noop": True}

    if "reminder" in dates:
        dates["reminder"] = _said_reminder(dates["reminder"], task, tz_offset)
    # the dates first: their refusal (a taken slot, a question about the meeting) must leave the task untouched
    res = await _move(task_id, tg_id, user_id, tz_offset, meeting=body.meeting, once=body.once, cycle_day=body.cycle_day, **dates) if dates else None
    if props:
        try:
            edited = await deeds.edit(task_id, user_id=user_id, tg_id=tg_id, tz_offset=tz_offset, **props)
        except Exception as e:
            logger.error("task_edit failed: %s", type(e).__name__)
            raise HTTPException(status_code=500, detail="failed to update task")
        if edited.outcome == deeds.CLOSED:
            raise HTTPException(status_code=409, detail="the task is cancelled")
    return {"ok": True, **(_move_news(res) if res else {})}


@router.post("/tasks")
async def task_create(
    body: TaskCreateBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    return await idempotent(tg_id, idempotency_key, lambda: _task_create(body, tg_id))


async def _task_create(body: "TaskCreateBody", tg_id: int) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    # База задач — Nexus-only, поле "Бот" отсутствует в её схеме.
    if not user_id:
        raise HTTPException(status_code=404, detail="task owner not found")
    codes, refused = await deeds.editing.check(body.cat, body.prio)
    if refused:
        what = "категории" if refused[0].what == "category" else "приоритета"
        raise HTTPException(status_code=400, detail={
            "code": "unknown", "message": f"Такой {what} нет: «{refused[0].value}»"})
    _register_deed_ports()
    reminder_wall = ""
    tz_offset: Optional[int] = None
    if body.reminder_min is not None:
        # Срок = дата + время в формате 'YYYY-MM-DDTHH:MM[:SS]'. Без любого из них напоминанию
        # не от чего считаться: отвечаем ошибкой, форма её покажет.
        if not body.date or "T" not in body.date:
            raise HTTPException(
                status_code=400,
                detail="Для напоминания укажи дату и время задачи",
            )
        _, tz_offset = await today_user_tz(tg_id)
        try:
            due = datetime.strptime(body.date[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            raise HTTPException(status_code=400, detail="Не разобрала дату и время задачи")
        rem = due - timedelta(minutes=body.reminder_min)
        now_local = datetime.now(timezone(timedelta(hours=tz_offset))).replace(tzinfo=None)
        if rem <= now_local:
            raise HTTPException(
                status_code=400,
                detail="Время напоминания уже прошло — выбери другое или сдвинь срок",
            )
        reminder_wall = rem.strftime("%Y-%m-%dT%H:%M")
    if body.date and "T" in body.date and tz_offset is None:     # the form's wall time takes the owner's offset
        _, tz_offset = await today_user_tz(tg_id)
    created = await deeds.create(user_id=user_id, title=body.title, priority=codes.get("priority", ""),
                                 category=codes.get("category", ""), deadline=body.date or "",
                                 reminder=reminder_wall, tz_offset=tz_offset, tg_id=tg_id, duration=body.duration_min)
    if not created.ok:
        raise HTTPException(status_code=500, detail="failed to create task")
    pg_id = created.task_id
    return {"ok": True, "id": pg_id}


# ═══════════════════════════════════════════════════════════════
# EXPENSES
# ═══════════════════════════════════════════════════════════════

class ExpenseBody(BaseModel):
    amount: float = Field(gt=0)
    cat: str
    desc: str = ""
    bot: str = "nexus"


class FinanceBody(BaseModel):
    """Унифицированная форма финансов (wave5 §2.1).

    - type: expense | income | practice_income
    - amount: обязательное
    - cat: обязательно для expense; для income опционально ("Прочее" по умолчанию)
    - desc: опционально
    - bot: "nexus" | "arcana" (для practice_income всегда arcana)
    """
    type: str = Field(..., pattern="^(expense|income|practice_income)$")
    amount: float = Field(gt=0)
    cat: Optional[str] = None
    desc: str = ""
    bot: str = "nexus"


@router.post("/finance")
async def finance_create(
    body: FinanceBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    today_date, _tz = await today_user_tz(tg_id)

    if body.type == "expense":
        if not body.cat:
            raise HTTPException(status_code=400, detail="cat is required for expense")
        type_label = "💸 Расход"
        category = body.cat
        bot_label = "🌒 Arcana" if body.bot == "arcana" else BOT_NEXUS
    elif body.type == "income":
        type_label = "💰 Доход"
        category = body.cat or "🏦 Прочее"
        bot_label = "🌒 Arcana" if body.bot == "arcana" else BOT_NEXUS
    else:  # practice_income
        type_label = "💰 Доход"
        category = body.cat or "🔮 Практика"
        bot_label = "🌒 Arcana"

    async def _run() -> dict:
        page_id = await _fin_repo.add(
            date=today_date.isoformat(),
            amount=body.amount,
            category=category,
            type_=type_label,
            source="💳 Карта",
            bot_label=bot_label,
            description=body.desc,
            user_id=user_id,
        )
        if not page_id:
            raise HTTPException(status_code=500, detail="failed to create finance entry")
        # #258: расход через Mini App раньше вообще не проверял лимит категории
        # (только классификатор бота это делал): о перерасходе просто сообщаем, деньги не двигаем (#510).
        if body.type == "expense" and bot_label == BOT_NEXUS:
            try:
                from nexus.handlers.finance import _check_budget_limit
                await _check_budget_limit(
                    category, _fake_bot_message(tg_id), user_id,
                    amount=body.amount, tz_offset=_tz,
                )
            except Exception as e:
                logger.warning("finance_create: budget limit check failed: %s", e)
        return {"ok": True, "id": page_id, "type": body.type}

    return await idempotent(tg_id, idempotency_key, _run)


# #123: 4 направления долгового движения → (kind в таблице debts, операция).
#   borrowed «заняла»      → i_owe,    создать обязательство
#   repaid   «вернула долг» → i_owe,    уменьшить/закрыть
#   lent     «дала в долг»  → they_owe, создать актив
#   received «мне вернули»  → they_owe, уменьшить/закрыть
# Все 4 живут в таблице `debts`, НЕ в финансовых транзакциях — в P&L и
# бюджет заёмные деньги не попадают (только i_owe active влияет на бюджет,
# core/budget.py:load_budget_data(kind="i_owe")).
_DEBT_DIRECTIONS = {
    "borrowed": ("i_owe", "create"),
    "repaid":   ("i_owe", "reduce"),
    "lent":     ("they_owe", "create"),
    "received": ("they_owe", "reduce"),
}


class DebtBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    amount: float = Field(gt=0)
    deadline: str = ""
    direction: str = "borrowed"


class DebtCloseBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = "i_owe"


@router.post("/finance/debt")
async def finance_debt_create(
    body: DebtBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Долговое движение из Mini App (#123). `direction` ∈ borrowed / repaid /
    lent / received. create → upsert в `debts`; reduce → частичное/полное
    погашение (404 если такого долга нет)."""
    return await idempotent(tg_id, idempotency_key, lambda: _finance_debt_create(body, tg_id))


async def _finance_debt_create(body: "DebtBody", tg_id: int) -> dict[str, Any]:
    from core.repos.pg_debts_repo import _repo as _debt_repo

    if body.direction not in _DEBT_DIRECTIONS:
        raise HTTPException(status_code=400, detail="bad direction")
    kind, op = _DEBT_DIRECTIONS[body.direction]
    user_id = (await get_user_id(tg_id)) or ""
    name = body.name.strip()
    amount = int(round(body.amount))

    try:
        if op == "create":
            await _debt_repo.upsert(
                user_id, name, kind,
                amount=float(amount), deadline=body.deadline.strip() or None,
            )
            result: dict[str, Any] = {"ok": True, "direction": body.direction, "kind": kind}
        else:
            res = await _debt_repo.reduce_amount(user_id, kind, name, float(amount))
            if res is None:
                raise HTTPException(status_code=404, detail="no such debt")
            new_amount, closed, overpaid = res
            result = {
                "ok": True, "direction": body.direction, "kind": kind,
                "closed": bool(closed),
                "remaining": int(round(max(0.0, new_amount))),
                "overpaid": int(round(overpaid)),
            }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("finance_debt_create failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to save debt")

    return result


@router.post("/finance/debt/close")
async def finance_debt_close(
    body: DebtCloseBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Закрыть долг целиком (#123): `is_active=False`. `kind` ∈ i_owe / they_owe."""
    from core.repos.pg_debts_repo import _repo as _debt_repo

    if body.kind not in ("i_owe", "they_owe"):
        raise HTTPException(status_code=400, detail="bad kind")
    user_id = (await get_user_id(tg_id)) or ""
    name = body.name.strip()
    try:
        found = await _debt_repo.deactivate(user_id, body.kind, name)
    except Exception as e:
        logger.error("finance_debt_close failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to close debt")
    if not found:
        raise HTTPException(status_code=404, detail="debt not found")
    return {"ok": True, "name": name, "kind": body.kind}


class GoalBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    target: float = Field(gt=0)
    monthly: float = Field(default=0, ge=0)
    prev_name: Optional[str] = None  # передан при переименовании


@router.post("/finance/goal")
async def finance_goal_upsert(
    body: GoalBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Создать / изменить 🎯 цель (Mini App, #44/#205). Цель — строка таблицы
    `goals`; правка ежемесячного взноса влияет на бюджет через
    `core/budget.py:load_budget_data`."""
    from core.repos.pg_goals_repo import _repo as _goals_repo

    user_id = (await get_user_id(tg_id)) or ""
    name = body.name.strip()
    target = int(round(body.target))
    monthly = int(round(body.monthly))

    # Переименование: старую строку закрываем (dropped), заводим новую.
    prev = (body.prev_name or "").strip()
    renamed = bool(prev and prev.lower() != name.lower())
    try:
        if renamed:
            await _goals_repo.set_status(user_id, prev, "dropped")
        await _goals_repo.upsert(user_id, name, target=float(target), monthly=float(monthly))
    except Exception as e:
        logger.error("finance_goal_upsert failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to save goal")

    return {"ok": True, "name": name, "target": target, "monthly": monthly}


class GoalCloseBody(BaseModel):
    name: str = Field(min_length=1)
    achieved: bool = False


@router.post("/finance/goal/close")
async def finance_goal_close(
    body: GoalCloseBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Закрыть цель (#44/#205): status → achieved | dropped."""
    from core.repos.pg_goals_repo import _repo as _goals_repo

    user_id = (await get_user_id(tg_id)) or ""
    name = body.name.strip()
    try:
        found = await _goals_repo.set_status(
            user_id, name, "achieved" if body.achieved else "dropped"
        )
    except Exception as e:
        logger.error("finance_goal_close failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to close goal")
    if not found:
        raise HTTPException(status_code=404, detail="goal not found")

    return {"ok": True, "name": name, "achieved": body.achieved}


class GoalContributeBody(BaseModel):
    name: str = Field(min_length=1)
    amount: float = Field(gt=0)


@router.post("/finance/goal/contribute")
async def finance_goal_contribute(
    body: GoalContributeBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """#205: ручной взнос в накопление цели (`goals.saved += amount`).
    Достигли `target` → цель авто-переходит в `achieved`."""
    return await idempotent(tg_id, idempotency_key, lambda: _finance_goal_contribute(body, tg_id))


async def _finance_goal_contribute(body: "GoalContributeBody", tg_id: int) -> dict[str, Any]:
    from core.repos.pg_goals_repo import _repo as _goals_repo

    user_id = (await get_user_id(tg_id)) or ""
    name = body.name.strip()
    amount = int(round(body.amount))
    try:
        new_saved = await _goals_repo.add_saved(user_id, name, float(amount))
    except Exception as e:
        logger.error("finance_goal_contribute failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to contribute")
    if new_saved is None:
        raise HTTPException(status_code=404, detail="goal not found")
    return {"ok": True, "name": name, "saved": int(round(new_saved))}


class CushionTargetBody(BaseModel):
    target: Optional[float] = Field(default=None, ge=0)


@router.post("/finance/cushion/target")
async def finance_cushion_set_target(
    body: CushionTargetBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Правка цели-ориентира подушки из Mini App. Баланс не трогается.

    target=null / 0 — снять цель.
    """
    from core.repos.pg_cushion_repo import _repo as _cushion_repo
    user_id = (await get_user_id(tg_id)) or ""
    target = body.target if (body.target and body.target > 0) else None
    try:
        await _cushion_repo.set_target(user_id, target)
    except Exception as e:
        logger.error("finance_cushion_set_target failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to set cushion target")
    return {"ok": True, "target": target}


class CushionDepositBody(BaseModel):
    amount: float = Field(gt=0)
    source: str = "manual"
    note: str = ""


@router.post("/finance/cushion/deposit")
async def finance_cushion_deposit(
    body: CushionDepositBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Пополнить баланс подушки из Mini App (инкремент + строка в
    cushion_transactions). Используется для переплаты по долгу (#123,
    `source="debt_overpaid"`) и вручную."""
    return await idempotent(tg_id, idempotency_key, lambda: _finance_cushion_deposit(body, tg_id))


async def _finance_cushion_deposit(body: "CushionDepositBody", tg_id: int) -> dict[str, Any]:
    from core.repos.pg_cushion_repo import _repo as _cushion_repo
    user_id = (await get_user_id(tg_id)) or ""
    amount = int(round(body.amount))
    try:
        new_balance = await _cushion_repo.add_to_balance(
            user_id, float(amount),
            source=body.source or "manual", note=body.note or "",
        )
    except Exception as e:
        logger.error("finance_cushion_deposit failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to deposit")
    return {"ok": True, "amount": amount, "balance": int(round(new_balance))}


# DEPRECATED: use /api/finance instead (alias сохранён для обратной совместимости)
@router.post("/expenses")
async def expense_create(
    body: ExpenseBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    finance_body = FinanceBody(
        type="expense",
        amount=body.amount,
        cat=body.cat,
        desc=body.desc,
        bot=body.bot,
    )
    return await finance_create(finance_body, tg_id, idempotency_key=None)


# ═══════════════════════════════════════════════════════════════
# ARCANA — sessions verify, rituals result, clients add
# ═══════════════════════════════════════════════════════════════

_SESSION_STATUSES = {"✅ Да", "〰️ Частично", "❌ Нет", "⏳ Не проверено"}
_RITUAL_STATUSES = {"✅ Сработало", "〰️ Частично", "❌ Не сработало", "⏳ Не проверено"}


class VerifyBody(BaseModel):
    status: str


# ═══════════════════════════════════════════════════════════════
# Wave 6.7: фото расклада (Cloudinary) + AI-саммари трактовки
# ═══════════════════════════════════════════════════════════════


from core.cloudinary_client import cloudinary_upload as _cloudinary_upload_impl


async def _cloudinary_upload(file_bytes: bytes, filename: str) -> Optional[str]:
    """Тонкая обёртка над core.cloudinary_client (folder=arcana-sessions).

    Сохраняем имя для обратной совместимости с тестами в test_miniapp_wave3.py
    (моки делают patch на miniapp.backend.routes.writes._cloudinary_upload).
    """
    return await _cloudinary_upload_impl(file_bytes, filename, folder="arcana-sessions")


from fastapi import UploadFile, File as FastAPIFile


@router.post("/arcana/sessions/{session_id}/photo")
async def upload_session_photo(
    session_id: str,
    file: UploadFile = FastAPIFile(...),
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("session", session_id, user_id)
    t = await _sessions_pg_repo.find_by_id(session_id, user_id)
    if not t:
        raise HTTPException(status_code=404, detail="session not found")

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="file too large (max 5 MB)")
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=415, detail="only image/* allowed")

    url = await _cloudinary_upload(content, file.filename or "upload.jpg")
    if not url:
        raise HTTPException(status_code=501, detail="cloudinary not configured")

    try:
        await _sessions_pg_repo.set_photo_url(session_id, url, user_id)
    except Exception as e:
        logger.warning("Failed to set photo_url on session %s: %s", session_id, e)

    return {"ok": True, "url": url}


@router.post("/arcana/sessions/by-slug/{slug}/photo")
async def upload_session_photo_by_slug(
    slug: str,
    file: UploadFile = FastAPIFile(...),
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Фото на уровне сессии — пишет URL в photo_url каждого триплета сессии."""
    user_id = (await get_user_id(tg_id)) or ""
    require_identity(user_id)

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="file too large (max 5 MB)")
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=415, detail="only image/* allowed")

    matching = await _sessions_pg_repo.list_by_slug(slug, user_id)
    if not matching:
        # Fallback: treat slug as direct PG session id
        if await owns("session", slug, user_id):
            t = await _sessions_pg_repo.find_by_id(slug, user_id)
        else:
            t = None
        if t:
            matching = [t]
    if not matching:
        raise HTTPException(status_code=404, detail="session not found")

    url = await _cloudinary_upload(content, file.filename or "upload.jpg")
    if not url:
        raise HTTPException(status_code=501, detail="cloudinary not configured")

    updated = 0
    for t in matching:
        try:
            await _sessions_pg_repo.set_photo_url(t.id, url, user_id)
            updated += 1
        except Exception as e:
            logger.warning("Failed to set photo_url on session %s: %s", t.id, e)

    return {"ok": True, "url": url, "updated_count": updated}



@router.post("/arcana/sessions/{session_id}/summarize")
async def summarize_session(
    session_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("session", session_id, user_id)
    import re
    from core.claude_client import ask_claude

    t = await _sessions_pg_repo.find_by_id(session_id, user_id)
    if not t:
        raise HTTPException(status_code=404, detail="session not found")

    if t.triplet_summary:
        return {"summary": t.triplet_summary, "cached": True}

    interp = t.interpretation or ""
    if not interp:
        raise HTTPException(status_code=400, detail="no interpretation to summarize")

    clean = re.sub(r"<[^>]+>", "", interp).strip()
    if len(clean) < 20:
        raise HTTPException(status_code=400, detail="interpretation too short")

    prompt = (
        f"Сделай короткое саммари этой трактовки в 2-3 предложения на русском. "
        f"Обращайся к Кай на ты, женский род. Только суть. "
        f"Output as plain Russian text, no formatting, no markdown, "
        f"no HTML tags, no emojis.\n\n"
        f"Трактовка:\n{clean}"
    )
    try:
        summary = await ask_claude(prompt, max_tokens=300,
                                    role="short_text", temperature=0)
    except Exception as e:
        logger.error("Haiku summarize failed: %s", e)
        raise HTTPException(status_code=500, detail="summarize failed")

    from core.html_sanitize import sanitize_summary
    summary = sanitize_summary(summary or "")
    if not summary:
        raise HTTPException(status_code=500, detail="empty summary")

    try:
        await _sessions_pg_repo.update_summary(session_id, summary, user_id)
    except Exception as e:
        logger.warning("Failed to save summary to PG session %s: %s", session_id, e)

    return {"summary": summary, "cached": False}


# PG outcome code map for session verify
_SESSION_STATUS_TO_OUTCOME = {
    "✅ Да": "yes",
    "〰️ Частично": "partial",
    "❌ Нет": "no",
    "⏳ Не проверено": "unverified",
}


@router.post("/arcana/sessions/{session_id}/verify")
async def session_verify(
    session_id: str,
    body: VerifyBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("session", session_id, user_id)
    if body.status not in _SESSION_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {sorted(_SESSION_STATUSES)}")

    t = await _sessions_pg_repo.find_by_id(session_id, user_id)
    if not t:
        raise HTTPException(status_code=404, detail="session not found")

    outcome_code = _SESSION_STATUS_TO_OUTCOME.get(body.status, "unverified")
    from core.arcana_gate import sessions as sessions_gate
    ok, _ = await sessions_gate.verdict(user_id, session_id, outcome_code)
    if not ok:
        raise HTTPException(status_code=500, detail="failed to update Сбылось")

    # Инвалидация кеша саммари сессии (если триплет в группе).
    try:
        from core.session_cache import cache_delete, session_summary_key
        sname = t.session_name
        if sname:
            cache_delete(session_summary_key(sname, t.client_id))
    except Exception:
        pass

    return {"ok": True, "status": body.status}


async def _cloudinary_upload_folder(file_bytes: bytes, filename: str, folder: str) -> Optional[str]:
    """Тонкая обёртка для аплоада в произвольную папку Cloudinary."""
    return await _cloudinary_upload_impl(file_bytes, filename, folder=folder)


@router.post("/arcana/rituals/{ritual_id}/photo")
async def upload_ritual_photo(
    ritual_id: str,
    file: UploadFile = FastAPIFile(...),
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("ritual", ritual_id, user_id)
    ritual = await _rituals_pg_repo.find_by_id(ritual_id, user_id)
    if not ritual:
        raise HTTPException(status_code=404, detail="not found")

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="file too large (max 5 MB)")
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=415, detail="only image/* allowed")

    url = await _cloudinary_upload_folder(content, file.filename or "ritual.jpg", "arcana-rituals")
    if not url:
        raise HTTPException(status_code=501, detail="cloudinary not configured")
    try:
        await _rituals_pg_repo.update_photo_url(ritual_id, url, user_id)
    except Exception as e:
        logger.warning("Failed to set photo URL on ritual %s: %s", ritual_id[:8], e)
    return {"ok": True, "url": url}


from fastapi import Form
from arcana.repos.pg_ownership import owns
from miniapp.backend.routes._owned import require_identity, require_own


@router.post("/arcana/clients/{client_id}/object_photo")
async def upload_client_object_photo(
    client_id: str,
    file: UploadFile = FastAPIFile(...),
    note: str = Form(""),
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Append «URL | note» в поле object_photos клиента (PG text)."""
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)
    c = await _clients_repo.find_by_id(client_id, user_id=user_id)
    if not c:
        raise HTTPException(status_code=404, detail="not found")

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="file too large (max 5 MB)")
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=415, detail="only image/* allowed")

    url = await _cloudinary_upload_folder(content, file.filename or "object.jpg", "arcana-client-objects")
    if not url:
        raise HTTPException(status_code=501, detail="cloudinary not configured")

    from core.client_object_photos import append as _append
    existing = c.object_photos or ""
    new_raw, items = _append(existing, url, note or "")
    if not await _clients_repo.update_object_photos(client_id, new_raw, user_id=user_id):
        raise HTTPException(status_code=404, detail="not saved")
    return {"ok": True, "url": url, "note": (note or "").strip(), "photos": items}


class ObjectPhotoNoteBody(BaseModel):
    note: Optional[str] = ""


@router.patch("/arcana/clients/{client_id}/object_photo/{index}")
async def edit_client_object_photo_note(
    client_id: str,
    index: int,
    body: ObjectPhotoNoteBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)
    c = await _clients_repo.find_by_id(client_id, user_id=user_id)
    if not c:
        raise HTTPException(status_code=404, detail="not found")
    from core.client_object_photos import edit_note as _edit
    existing = c.object_photos or ""
    try:
        new_raw, items = _edit(existing, index, body.note or "")
    except IndexError:
        raise HTTPException(status_code=404, detail="object photo index out of range")
    if not await _clients_repo.update_object_photos(client_id, new_raw, user_id=user_id):
        raise HTTPException(status_code=404, detail="not saved")
    return {"ok": True, "photos": items}


@router.delete("/arcana/clients/{client_id}/object_photo/{index}")
async def delete_client_object_photo(
    client_id: str,
    index: int,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)
    c = await _clients_repo.find_by_id(client_id, user_id=user_id)
    if not c:
        raise HTTPException(status_code=404, detail="not found")
    from core.client_object_photos import delete as _delete
    existing = c.object_photos or ""
    try:
        new_raw, items = _delete(existing, index)
    except IndexError:
        raise HTTPException(status_code=404, detail="object photo index out of range")
    if not await _clients_repo.update_object_photos(client_id, new_raw, user_id=user_id):
        raise HTTPException(status_code=404, detail="not saved")
    return {"ok": True, "photos": items}


@router.post("/arcana/works/{work_id}/done")
@undoable("work")
async def arcana_work_done(
    work_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("work", work_id, user_id)
    _, tz_offset = await today_user_tz(tg_id)
    try:
        res, _ = await works_gate.done(user_id, work_id, tg_id=tg_id, tz_offset=int(tz_offset))
    except Exception as e:
        logger.warning("work done failed for %s: %s", work_id, type(e).__name__)
        raise HTTPException(status_code=500, detail="failed to update status")
    if res.outcome == deeds.NOT_FOUND:
        raise HTTPException(status_code=404, detail="work not found")
    if res.outcome == deeds.CLOSED:
        raise HTTPException(status_code=409, detail="work is cancelled")
    if res.outcome == deeds.FAILED:
        raise HTTPException(status_code=500, detail="failed to update status")
    if res.recurring:
        return {"ok": True, "status": "open", "outcome": res.outcome, "next": res.next_date or None}
    return {"ok": True, "status": "Done"}


@router.post("/arcana/works/{work_id}/cancel")
@undoable("work")
async def arcana_work_cancel(
    work_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("work", work_id, user_id)
    w = await _works_pg_repo.find_by_id(work_id, user_id)
    if not w:
        raise HTTPException(status_code=404, detail="work not found")
    ok = await _works_pg_repo.set_status(work_id, "archived", user_id)
    if not ok:
        raise HTTPException(status_code=500, detail="failed to cancel")
    return {"ok": True, "status": "Archived"}


@router.post("/arcana/works/{work_id}/postpone")
@undoable("work")
async def arcana_work_postpone(
    work_id: str,
    body: PostponeBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("work", work_id, user_id)
    w = await _works_pg_repo.find_by_id(work_id, user_id)
    if not w:
        raise HTTPException(status_code=404, detail="work not found")
    today_date, tz_offset = await today_user_tz(tg_id)

    if body.date:
        try:
            new_date = datetime.strptime(body.date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid date, expected YYYY-MM-DD")
    else:
        base = w.deadline_dt.date() if w.deadline_dt else None
        if not base:
            base = today_date
        shift_days = body.days if body.days is not None else 1
        new_date = base + timedelta(days=shift_days)

    outcome, _ = await works_gate.move(user_id, work_id, day=new_date, tz_offset=int(tz_offset))
    if outcome in ("failed", "not_found"):
        raise HTTPException(status_code=500, detail="failed to update deadline")
    if not w.reminder_dt:
        # Напоминания нет → пинг в новый дедлайн (#69). Живой job есть только в процессе
        # Arcana; здесь (процесс Nexus) flow не инициализирован и вызов — no-op, а job
        # поставит и поправит periodic re-arm Arcana (≤90 с, проход 4).
        try:
            from arcana.bot import arcana_reminder_flow
            arcana_reminder_flow.remove_jobs(work_id)
            await arcana_reminder_flow.schedule_deadline_check(
                chat_id=tg_id, title=w.title, deadline_dt=new_date.isoformat(),
                page_id=work_id, tz_offset=int(tz_offset),
            )
        except Exception as e:  # noqa: BLE001 — sweep подхватит
            logger.warning("arcana work deadline ping schedule failed: %s", e)
    return {"ok": True, "new_date": new_date.isoformat()}


class WorkEditBody(BaseModel):
    """The tiles of a work: what was pressed, nothing else."""
    date: Optional[str] = None           # YYYY-MM-DD
    deadline_time: Optional[str] = None  # HH:MM
    no_date: bool = False
    no_time: bool = False
    cat: Optional[str] = None
    prio: Optional[str] = None           # 🔴 🟡 ⚪


@router.post("/arcana/works/{work_id}/edit")
@undoable("work")
async def arcana_work_edit(
    work_id: str,
    body: WorkEditBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    owned = await _works_pg_repo.list_all(user_id) if user_id else []
    w = next((x for x in owned if str(x.id) == str(work_id)), None)
    if not w:
        raise HTTPException(status_code=404, detail="work not found")
    _, tz_offset = await today_user_tz(tg_id)
    tz = timezone(timedelta(hours=int(tz_offset)))

    fields: dict = {}
    if body.no_date:
        if (w.repeat or "Нет") != "Нет":
            raise HTTPException(status_code=400, detail="a repeating work keeps its date")
        if body.date or body.deadline_time:
            raise HTTPException(status_code=400, detail="no_date excludes a date and a time")
        if not await _works_pg_repo.clear_dates(work_id, user_id):
            raise HTTPException(status_code=500, detail="failed to update work")
    if body.cat:
        fields["category"] = body.cat
    if body.prio:
        if body.prio not in _WORK_PRIO_LABEL:
            raise HTTPException(status_code=400, detail="invalid priority")
        fields["priority"] = _WORK_PRIO_LABEL[body.prio]
    moment: Optional[datetime] = None
    if body.no_time:
        if (w.repeat or "Нет") != "Нет" or not w.deadline_dt or body.date or body.deadline_time:
            raise HTTPException(status_code=400, detail="no_time takes the time off the day a work already has")
        fields["deadline"] = f"{w.deadline_dt.astimezone(tz):%Y-%m-%d} 00:00"
    if body.date or body.deadline_time:
        current = w.deadline_dt.astimezone(tz) if w.deadline_dt else None
        day = body.date or (current.strftime("%Y-%m-%d") if current else "")
        time = body.deadline_time or (current.strftime("%H:%M") if current else "00:00")
        try:
            moment = datetime.strptime(f"{day} {time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid date or time")
        fields["deadline"] = f"{day} {time}"
    if not fields:
        return {"ok": True} if body.no_date else {"ok": True, "noop": True}

    if not await _works_pg_repo.set_props(work_id, user_id, tz_offset=int(tz_offset), **fields):
        raise HTTPException(status_code=500, detail="failed to update work")
    if body.no_time and w.reminder_dt:
        await _works_pg_repo.clear_reminder(work_id, user_id)
    # a work with a reminder is reminded at its new moment; the jobs themselves are re-armed by the Arcana process
    if moment and w.reminder_dt and body.deadline_time:
        await _works_pg_repo.set_reminder(work_id, moment, user_id)
    return {"ok": True}


class SubtaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)


async def _add_subtask(title: str, parent: str, user_id: str, *, work_id: str = "", task_id: str = "") -> dict[str, Any]:
    """A point of a task or of a work: the same checklist rows the bots write (core/list_manager.py)."""
    if not title.strip():
        raise HTTPException(status_code=400, detail="an empty subtask")
    try:
        if work_id:
            item = await _arcana_inv_repo.add_item(name=title.strip(), list_type=_LIST_TYPES["check"], group_name=parent,
                                                   works_id=work_id, user_id=user_id)
        else:
            item = await _nexus_lists_repo.add_item(name=title.strip(), list_type=_LIST_TYPES["check"], group_name=parent,
                                                    task_id=task_id, user_id=user_id)
    except Exception as e:  # noqa: BLE001
        logger.error("subtask not added: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="failed to add the subtask")
    return {"ok": True, "id": item.id, "title": item.name}


@router.post("/tasks/{task_id}/subtasks")
async def task_subtask_add(task_id: str, body: SubtaskBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    task = await _load_owned_task(task_id, user_id)
    return await _add_subtask(body.title, task.title, user_id, task_id=str(task.id))


@router.post("/arcana/works/{work_id}/subtasks")
async def work_subtask_add(work_id: str, body: SubtaskBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    owned = await _works_pg_repo.list_all(user_id) if user_id else []
    work = next((x for x in owned if str(x.id) == str(work_id)), None)
    if not work:
        raise HTTPException(status_code=404, detail="work not found")
    return await _add_subtask(body.title, work.title, user_id, work_id=str(work.id))


class WorkDurationBody(BaseModel):
    duration_min: Optional[int] = Field(default=None, ge=1, le=1440)   # None — снять длительность


@router.post("/arcana/works/{work_id}/duration")
async def arcana_work_duration(
    work_id: str,
    body: WorkDurationBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Длительность дела: число минут → duration_source='user' (пинг дедлайна на конец дела); null — снять
    пользовательскую (вернуться к авто-слоту Зари, если работа его занимает).

    Пинг переставит periodic re-arm процесса Arcana (≤90 с, проход 4): Mini App живёт в процессе Nexus, где
    flow Arcana не инициализирован (см. arcana/reminder_adapter.py)."""
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("work", work_id, user_id)
    w = await _works_pg_repo.find_by_id(work_id, user_id)
    if not w:
        raise HTTPException(status_code=404, detail="work not found")
    _, tz_offset = await today_user_tz(tg_id)
    ok = await _works_pg_repo.set_props(work_id, user_id, int(tz_offset), duration_min=body.duration_min)
    if not ok:
        raise HTTPException(status_code=500, detail="failed to update duration")
    return {"ok": True, "duration_min": body.duration_min}


class ArcanaWorkCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    category: Optional[str] = None
    prio: str = "⚪"
    date: Optional[str] = None          # deadline YYYY-MM-DD или YYYY-MM-DDTHH:MM(:SS)
    deadline_time: Optional[str] = None  # HH:MM (если date без времени)
    reminder_date: Optional[str] = None  # YYYY-MM-DD
    reminder_time: Optional[str] = None  # HH:MM
    client_id: Optional[str] = None
    # Длительность дела в минутах — задана пользователем (duration_source='user'): пинг дедлайна уходит
    # на конец дела, а в busy-калькуляторе Зари она перекрывает 1 ч по умолчанию (#241, ADR-0043 п. 8).
    duration_min: Optional[int] = Field(default=None, ge=1, le=1440)


@router.post("/arcana/works")
async def arcana_work_create(
    body: ArcanaWorkCreateBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """#203: создать 🔮 Работу из Mini App (без Haiku — поля из формы).
    Плановый расклад/ритуал = открытая Работа нужной категории; при
    последующем сохранении расклада/ритуала core/work_relation её закроет."""
    user_id = (await get_user_id(tg_id)) or ""
    _, tz_offset = await today_user_tz(tg_id)
    if body.client_id:
        await require_own("client", body.client_id, user_id)

    deadline_dt: Optional[datetime] = None
    if body.date:
        raw = body.date
        if "T" not in raw and body.deadline_time:
            raw = f"{raw}T{body.deadline_time}"
        try:
            from core.date_extract import wall_to_aware
            deadline_dt = wall_to_aware(raw[:16] if "T" in raw else raw[:10], int(tz_offset))
            if deadline_dt is None:
                raise ValueError(raw)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid date")

    named = None
    if body.reminder_date or body.reminder_time:
        day = body.reminder_date or (deadline_dt.strftime("%Y-%m-%d") if deadline_dt else None)
        if day:
            from core.date_extract import wall_to_aware
            named = wall_to_aware(f"{day}T{body.reminder_time or '09:00'}", int(tz_offset))
    added = await works_gate.add(
        reminder=named,
        title=body.title.strip(),
        priority=_WORK_PRIO_LABEL.get(body.prio, "Можно потом"),
        deadline=deadline_dt,
        category=body.category or None,
        client_id=body.client_id or None,
        user_id=user_id,
        tz_offset=int(tz_offset),
        duration_min=body.duration_min,
    )
    work_id = added.work_id
    if not added.ok:
        raise HTTPException(status_code=500, detail="failed to create work")
    if not added.write_id:                      # the same work is there: nothing of it is touched
        return {"ok": True, "id": work_id}

    # Напоминание: пользовательское, иначе (если есть дедлайн) — дефолт бота.
    reminder_iso: Optional[str] = None
    if body.reminder_date or body.reminder_time:
        rd = body.reminder_date or (deadline_dt.strftime("%Y-%m-%d") if deadline_dt else None)
        rt = body.reminder_time or "09:00"
        if rd:
            reminder_iso = f"{rd}T{rt}"
    if reminder_iso:
        try:
            from core.date_extract import wall_to_aware
            await _works_pg_repo.set_reminder(work_id, wall_to_aware(reminder_iso[:16], int(tz_offset)), user_id)
            from arcana.bot import arcana_reminder_flow
            await arcana_reminder_flow.schedule_reminder(
                chat_id=tg_id,
                title=body.title.strip(),
                reminder_dt=reminder_iso,
                page_id=str(work_id),
                tz_offset=int(tz_offset),
            )
        except Exception as e:  # noqa: BLE001 — restore на старте подхватит
            logger.warning("arcana work reminder schedule failed: %s", e)
    elif deadline_dt:
        # Напоминания нет → пинг в дедлайн (#69). Mini App живёт в процессе Nexus, где
        # flow Arcana не инициализирован: вызов — no-op, а job ставит periodic re-arm
        # Arcana (≤90 с, проход 4). Вызов оставлен для процесса, где flow готов.
        try:
            from arcana.bot import arcana_reminder_flow
            from arcana.reminder_adapter import work_deadline_wall
            await arcana_reminder_flow.schedule_deadline_check(
                chat_id=tg_id,
                title=body.title.strip(),
                deadline_dt=work_deadline_wall(deadline_dt, int(tz_offset)),
                page_id=str(work_id),
                tz_offset=int(tz_offset),
            )
        except Exception as e:  # noqa: BLE001 — sweep подхватит
            logger.warning("arcana work deadline ping schedule failed: %s", e)

    return {"ok": True, "id": work_id, "reminder": reminder_iso}


class ArcanaGrimoireCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    category: str = "📝 Заметка"
    themes: Optional[str] = None   # запятые
    text: str = ""
    source: str = ""


@router.post("/arcana/grimoire")
async def arcana_grimoire_create(
    body: ArcanaGrimoireCreateBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """#203: создать запись 📖 Гримуара из Mini App (структурная форма, без Haiku)."""
    user_id = (await get_user_id(tg_id)) or ""
    themes = [t.strip() for t in (body.themes or "").split(",") if t.strip()]
    done = await arcana_gate.gateway().grimoire_record(
        title=body.title.strip(),
        category=body.category or "📝 Заметка",
        themes=themes or None,
        text=body.text or "",
        source=body.source or "",
        user_id=user_id,
    )
    if not done.ok:
        raise HTTPException(status_code=500, detail="failed to create grimoire entry")
    return {"ok": True, "id": done.entry_id}


@router.post("/arcana/rituals/{ritual_id}/result")
async def ritual_result(
    ritual_id: str,
    body: VerifyBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("ritual", ritual_id, user_id)
    if body.status not in _RITUAL_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {sorted(_RITUAL_STATUSES)}")
    ritual = await _rituals_pg_repo.find_by_id(ritual_id, user_id)
    if not ritual:
        raise HTTPException(status_code=404, detail="not found")
    from core.arcana_gate import rituals as rituals_gate
    ok, _ = await rituals_gate.verdict(user_id, ritual_id, body.status)
    if not ok:
        raise HTTPException(status_code=500, detail="failed to update Результат")
    return {"ok": True, "status": body.status}


class ClientBody(BaseModel):
    name: str
    contact: str = ""
    request: str = ""
    status: Optional[str] = None
    type: Optional[str] = None  # "🤝 Платный" | "🎁 Бесплатный"
    notes: Optional[str] = None
    birthday: Optional[str] = None  # YYYY-MM-DD


_CLIENT_TYPES_ALLOWED_CREATE = {"🤝 Платный", "🎁 Бесплатный"}
_CLIENT_TYPES_ALLOWED_EDIT = {"🤝 Платный", "🎁 Бесплатный"}  # 🌟 Self нельзя выставлять из UI


@router.post("/arcana/clients")
async def arcana_client_create(
    body: ClientBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    ctype = body.type if body.type in _CLIENT_TYPES_ALLOWED_CREATE else None
    from core.arcana_gate import clients as clients_gate
    _, pg_id_str, _ = await clients_gate.create(
        user_id, name=body.name, contact=body.contact, request=body.request, client_type=ctype)
    if not pg_id_str:
        raise HTTPException(status_code=500, detail="failed to create client")
    if body.notes or body.birthday:
        saved = False
        try:
            saved, _ = await clients_gate.change(
                user_id,
                pg_id_str,
                notes=body.notes,
                birthday=body.birthday or None,
            )
        except Exception as e:
            logger.warning("client_create extra fields write failed: %s", e)
        if not saved:
            raise HTTPException(status_code=500, detail="client created, notes and birthday not saved")
    return {"ok": True, "id": pg_id_str}


class ClientUpdateBody(BaseModel):
    notes: Optional[str] = None
    request: Optional[str] = None
    contact: Optional[str] = None
    type: Optional[str] = None  # "🤝 Платный" | "🎁 Бесплатный"
    birthday: Optional[str] = None  # YYYY-MM-DD; пустая строка = очистить


@router.post("/arcana/clients/{client_id}/edit")
async def arcana_client_edit(
    client_id: str,
    body: ClientUpdateBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    await require_own("client", client_id, user_id)
    c = await _clients_repo.find_by_id(client_id, user_id=user_id)
    if not c:
        raise HTTPException(status_code=404, detail="not found")
    # self-client (🌟 Self) — тип менять нельзя
    is_self = c.type_code == "self"

    type_code_update = None
    if body.type is not None and not is_self:
        if body.type not in _CLIENT_TYPES_ALLOWED_EDIT:
            raise HTTPException(status_code=400, detail="invalid type")
        type_code_update = _CLIENT_TYPE_TO_CODE.get(body.type)

    has_update = any([
        body.notes is not None,
        body.request is not None,
        body.contact is not None,
        body.birthday is not None,
        type_code_update is not None,
    ])
    if not has_update:
        return {"ok": True, "noop": True}

    # связанный с человеком клиент: единственный источник ДР — people.birthday (ADR-0027, PR-8b)
    birthday_own = body.birthday if body.birthday else None
    if body.birthday is not None:
        from core.repos import pg_client_links
        if await asyncio.to_thread(pg_client_links.set_linked_birthday, user_id, client_id, birthday_own):
            birthday_own = None
    try:
        from core.arcana_gate import clients as clients_gate
        saved, _ = await clients_gate.change(
            user_id,
            client_id,
            notes=body.notes,
            request=body.request,
            contact=body.contact,
            birthday=birthday_own,
            type_code=type_code_update,
        )
    except Exception as e:
        logger.error("arcana_client_edit failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to update client")
    if not saved:
        raise HTTPException(status_code=404, detail="not saved")
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# LISTS — create, done, delete (archive)
# ═══════════════════════════════════════════════════════════════

_LIST_TYPES = {
    "buy": "🛒 Покупки",
    "check": "📋 Чеклист",
    "inv": "📦 Инвентарь",
}


async def _get_list_item_pg(item_id: str, user_id: str):
    """Найти item владельца в nexus_lists (first) или arcana_inventory. 404 если не найден.

    Returns (item, is_arcana: bool). Чужая строка и строка без владельца — «не найдено» (#367).
    """
    if user_id:
        nx_item = await _nexus_lists_repo.get_by_id(item_id, user_id)
        if nx_item:
            return nx_item, False
        ai_item = await _arcana_inv_repo.get_by_id(item_id, user_id)
        if ai_item:
            return ai_item, True
    raise HTTPException(status_code=404, detail="not found")


class ListCreateBody(BaseModel):
    type: str  # buy|check|inv
    name: str
    cat: Optional[str] = None
    qty: Optional[float] = None
    note: Optional[str] = None
    price: Optional[float] = None         # факт-цена при покупке
    # v1.2 — планируемые покупки
    price_plan: Optional[float] = None
    source: Optional[str] = None
    stage: Optional[int] = None
    group: Optional[str] = None
    priority: Optional[str] = None
    expires: Optional[str] = None
    bot: Optional[str] = None  # nexus | arcana (default nexus)


@router.post("/lists")
async def list_create(
    body: ListCreateBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    return await idempotent(tg_id, idempotency_key, lambda: _list_create(body, tg_id))


def _refused():
    raise HTTPException(status_code=500, detail="failed to create list item")


async def _care_create(body: "ListCreateBody", user_id: str) -> Optional[dict[str, Any]]:
    """Cosmetics and hygiene go to the Atelier. None: it did not take the thing, and the list keeps it."""
    placed, _left = await asyncio.to_thread(care_list.place, user_id, [body.model_dump()], have=body.type == "inv")
    if not placed:
        return None
    return {"ok": True, "id": None, "kind": "atelier", "there": placed[0].undo_id is None, "undo_id": placed[0].undo_id}


async def _list_create(body: "ListCreateBody", tg_id: int) -> dict[str, Any]:
    from core.arcana_gate import supplies as supplies_gate
    if body.type not in _LIST_TYPES:
        raise HTTPException(status_code=400, detail=f"type must be one of {sorted(_LIST_TYPES)}")
    user_id = (await get_user_id(tg_id)) or ""
    notion_type = _LIST_TYPES[body.type]
    is_arcana = (body.bot or "").lower() == "arcana"
    care = not is_arcana and body.type != "check" and categories.is_care(body.cat)
    if care:
        done = await _care_create(body, user_id)
        if done:
            return done
        body = body.model_copy(update={"cat": categories.get("other").stored})
    try:
        if is_arcana and notion_type in (supplies_gate.PURCHASES, supplies_gate.STOCK):
            added = await supplies_gate.add(user_id, notion_type, [{
                "name": body.name, "category": body.cat or "", "qty": body.qty, "note": body.note or "",
                "group": body.group or ""}])
            return {"ok": True, "id": added[0].item_id} if added else _refused()
        if is_arcana:
            item = await _arcana_inv_repo.add_item(
                name=body.name,
                list_type=notion_type,
                category=categories.checked(body.cat or "", categories.LISTS),
                quantity=body.qty,
                note=body.note or "",
                group_name=body.group or "",
                user_id=user_id,
            )
        else:
            item = await _nexus_lists_repo.add_item(
                name=body.name,
                list_type=notion_type,
                category=categories.checked(body.cat or "", categories.LISTS),
                quantity=body.qty,
                note=body.note or "",
                price_actual=body.price,
                price_plan=body.price_plan,
                store=body.source or "",
                stage=body.stage,
                group_name=body.group or "",
                priority=body.priority or "",
                expires_at=body.expires,
                user_id=user_id,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("list_create PG failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to create list item")
    return {"ok": True, "id": item.id, **({"kind": "kept"} if care else {})}


@router.post("/lists/{item_id}/done")
@undoable("list")
async def list_done(
    item_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Помечает Done. Не пишет в Финансы (для этого есть /checkout)."""
    user_id = (await get_user_id(tg_id)) or ""
    item, is_arcana = await _get_list_item_pg(item_id, user_id)
    try:
        if is_arcana:
            await _arcana_inv_repo.update_status(item_id, user_id, "Done")
        else:
            await _nexus_lists_repo.update_status(item_id, user_id, "Done")
    except Exception as e:
        logger.error("list_done failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to mark done")
    return {"ok": True}


# ── v1.2: /checkout — Done + автозапись в Финансы ────────────────────────────

class ListCheckoutBody(BaseModel):
    price: Optional[float] = None    # фактическая цена; если None — берём Цена план
    note: Optional[str] = None        # описание расхода


@router.post("/lists/{item_id}/checkout")
@undoable("list")
async def list_checkout(
    item_id: str,
    body: ListCheckoutBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Помечает пункт Done и при наличии цены создаёт запись в 💰 Финансы.

    Логика факт-цены:
    1. body.price если передан;
    2. Цена план из самой записи (только для nexus_lists — у arcana_inventory поля нет);
    3. ничего → finance_created=False, расход не создаётся.

    Бесплатная идемпотентность: если айтем уже done — финзапись не создаётся повторно.
    """
    from core.list_manager import CATEGORY_TO_FINANCE

    user_id = (await get_user_id(tg_id)) or ""
    item, is_arcana = await _get_list_item_pg(item_id, user_id)

    name = item.name or ""
    category = item.category or "💳 Прочее"
    bot_label = "🌒 Arcana" if is_arcana else BOT_NEXUS
    price_plan = float(getattr(item, "price_plan", None) or 0)
    actual = body.price if body.price is not None else price_plan
    actual = float(actual or 0)

    # Free idempotency: item already done → skip finance write
    already_done = (item.status == "done")

    try:
        if is_arcana:
            await _arcana_inv_repo.update_status(item_id, user_id, "Done")
        else:
            update_fields: dict = {"status": "done"}
            if actual > 0:
                update_fields["price_actual"] = actual
            await _nexus_lists_repo.update(item_id, user_id, **update_fields)
    except Exception as e:
        logger.error("list_checkout: update failed for %s: %s", item_id[:8], e)
        raise HTTPException(status_code=500, detail="failed to mark done")

    if already_done:
        logger.info("list_checkout: item %s already done, skipping finance write", item_id[:8])
        return {"ok": True, "amount": actual, "finance_created": False, "finance_id": None}

    async def _write_finance() -> dict:
        finance_id = None
        if actual > 0:
            finance_cat = CATEGORY_TO_FINANCE.get(category, "💳 Прочее")
            today_iso, _tz = await today_user_tz(tg_id)
            try:
                finance_id = await _fin_repo.add(
                    date=today_iso.isoformat() if hasattr(today_iso, "isoformat") else str(today_iso),
                    amount=actual,
                    category=finance_cat,
                    type_="💸 Расход",
                    source="💳 Карта",
                    description=body.note or name or "покупка",
                    bot_label=bot_label,
                    user_id=user_id,
                )
            except Exception as e:
                logger.error("list_checkout: finance_add failed: %s", e)
        return {
            "ok": True,
            "amount": actual,
            "finance_created": bool(finance_id),
            "finance_id": finance_id,
        }

    return await idempotent(tg_id, idempotency_key, _write_finance)


@router.post("/lists/{item_id}/delete")
async def list_delete(
    item_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Soft delete — переводим в Archived, не удаляем физически."""
    user_id = (await get_user_id(tg_id)) or ""
    item, is_arcana = await _get_list_item_pg(item_id, user_id)
    try:
        if is_arcana:
            await _arcana_inv_repo.update_status(item_id, user_id, "Archived")
        else:
            await _nexus_lists_repo.update_status(item_id, user_id, "Archived")
    except Exception as e:
        logger.error("list_delete failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to archive")
    return {"ok": True}


_LIST_PRIO_EMOJI_TO_PG = {"🔴": "срочно", "🟡": "важно", "⚪": "можно_потом", "": ""}
_BARTER_CAT = "🔄 Бартер"


class ListItemPatchBody(BaseModel):
    # Все поля опциональны — патчим только присланное. #45: карточка списка/
    # инвентаря открывается и редактируется (магазин, заметка, категория и т.д.).
    name: Optional[str] = Field(default=None, max_length=300)
    category: Optional[str] = Field(default=None, max_length=100)  # полный «🍜 Продукты»
    note: Optional[str] = Field(default=None, max_length=2000)
    qty: Optional[float] = Field(default=None, ge=0)
    expires: Optional[str] = None       # "YYYY-MM-DD" | "" (снять)
    recurring: Optional[bool] = None
    store: Optional[str] = Field(default=None, max_length=200)   # только nexus_lists
    price_plan: Optional[float] = Field(default=None, ge=0)      # только nexus_lists; 0 → снять
    priority: Optional[str] = None      # "🔴"/"🟡"/"⚪"/"" — только nexus_lists
    location: Optional[str] = Field(default=None, max_length=200)  # где лежит — только инвентарь nexus_lists; "" → снять


@router.patch("/lists/{item_id}")
@undoable("list")
async def list_patch(
    item_id: str,
    body: ListItemPatchBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Правка позиции списка / инвентаря из Mini App (#45)."""
    user_id = (await get_user_id(tg_id)) or ""
    _item, is_arcana = await _get_list_item_pg(item_id, user_id)

    fields: dict[str, Any] = {}
    if body.name is not None:
        n = body.name.strip()
        if not n:
            raise HTTPException(status_code=400, detail="name cannot be empty")
        fields["name"] = n
    if body.category is not None:
        cat = body.category.strip()
        if cat == _BARTER_CAT and not is_arcana:
            raise HTTPException(status_code=400, detail="barter category is arcana-only")
        fields["category"] = cat
    if body.note is not None:
        fields["note"] = body.note.strip()
    if body.qty is not None:
        fields["quantity"] = body.qty or None
    if body.recurring is not None:
        fields["is_recurring"] = body.recurring
    if body.expires is not None:
        e = body.expires.strip()
        if not e:
            fields["expires_at"] = None
        else:
            try:
                fields["expires_at"] = datetime.strptime(e[:10], "%Y-%m-%d").date()
            except ValueError:
                raise HTTPException(status_code=400, detail="invalid expires date")

    if not is_arcana:
        if body.store is not None:
            fields["store"] = body.store.strip()
        if body.price_plan is not None:
            fields["price_plan"] = body.price_plan or None
        if body.priority is not None:
            fields["priority"] = _LIST_PRIO_EMOJI_TO_PG.get(body.priority.strip(), "")
        if body.location is not None:
            if getattr(_item, "list_type", "") != "инвентарь":
                raise HTTPException(status_code=400, detail="location is for inventory items only")
            fields["location"] = body.location.strip() or None

    if not fields:
        return {"ok": True, "unchanged": True}

    repo = _arcana_inv_repo if is_arcana else _nexus_lists_repo
    try:
        ok = await repo.update(item_id, user_id, **fields)
    except Exception as e:
        logger.error("list_patch failed: %s", e)
        raise HTTPException(status_code=500, detail="failed to update item")
    if not ok:
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# NOTES / MEMORY (минимум для FAB)
# ═══════════════════════════════════════════════════════════════

class NoteBody(BaseModel):
    text: str
    cat: Optional[str] = None


@router.post("/memory")
async def memory_create(
    body: NoteBody,
    tg_id: int = Depends(current_user_id),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """FAB «В память» — как в боте: Haiku парсит текст (категория/связь/ключ),
    долги уходят в `debts`, алиас канонизируется, потом уведомление в Nexus
    (#6). `body.cat` из формы игнорируется — категорию ставит парсер."""
    return await idempotent(tg_id, idempotency_key, lambda: _memory_create(body, tg_id))


async def _memory_create(body: "NoteBody", tg_id: int) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    from core.memory import parse_and_store
    r = await parse_and_store(body.text, user_id, bot_label="☀️ Nexus", owner_tg=tg_id)
    if r["kind"] == "secret":
        raise HTTPException(status_code=422, detail=memory_secrets.reply(r["secret"]))
    if r["kind"] == "error":
        raise HTTPException(status_code=500, detail="failed to create memory")
    if r["kind"] == "cats":                                   # CATS_BACKEND is not local: written in the cat app, or refused
        if not r["ok"]:                                       # not written: an error, so that the form does not close as saved
            raise HTTPException(status_code=424, detail=r["say"])
        return {"ok": True, "id": None, "kind": "cats", "message": r["say"]}
    if r["kind"] == "cat_health":                             # вес / визит / лекарство кота: записано в таблицы здоровья (+ задача-напоминание)
        return {"ok": True, "id": None, "kind": "cat_health", "health": {k: v for k, v in r["health"].items() if k != "summary_html"}}
    if r["kind"] == "obraz_unknown":
        raise HTTPException(status_code=424, detail=appearance.UNKNOWN_OUTCOME)
    if r["kind"] == "obraz":                                  # внешность Кай: строка в профиль стиля ателье, не в Память (#352)
        return {"ok": True, "id": None, "kind": "obraz", "section": r["obraz"]["section"]}
    if r["kind"] == "debt":
        return {"ok": True, "id": None, "kind": "debt"}
    if r["kind"] in ("choose_person", "ask_person", "ask_subject"):          # тёзки / неизвестное имя: ничего не записано, ждём ответ клиента
        return {"ok": True, "id": None, "kind": r["kind"], "ask": r["ask"]}
    from core import memory_clash, memory_proposal_ui
    text = memory_proposal_ui.note(r)                          # only a question about an older fact goes to the chat
    if text:
        await notify_user(tg_id, text, bot="nexus", reply_markup=memory_proposal_ui.keyboard(r))
    if not r.get("duplicate"):
        memory_clash.later(tg_id, user_id, r["memory_id"])
    return {"ok": True, "id": r["memory_id"]}


class RouteFinishBody(BaseModel):
    ask: dict[str, Any]
    choice: dict[str, Any]


@router.post("/memory/route/finish")
async def memory_route_finish(body: RouteFinishBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """Ответ на вопрос «какой из них / создать карточку?»: person_id (из кандидатов), create (+карточка) или misc (Разное)."""
    user_id = (await get_user_id(tg_id)) or ""
    from core.memory import finish_route
    r = await finish_route(user_id, body.ask, body.choice)
    if r["kind"] == "obraz_unknown":
        raise HTTPException(status_code=424, detail=appearance.UNKNOWN_OUTCOME)
    if r["kind"] == "obraz":                                  # «это про меня» + внешность → профиль стиля
        return {"ok": True, "id": None, "kind": "obraz"}
    if r["kind"] != "memory":
        raise HTTPException(status_code=400, detail="route failed")
    from core import memory_clash, memory_proposal_ui
    text = memory_proposal_ui.note(r)
    if text:
        await notify_user(tg_id, text, bot="nexus", reply_markup=memory_proposal_ui.keyboard(r))
    if not r.get("duplicate"):
        memory_clash.later(tg_id, user_id, r["memory_id"])
    return {"ok": True, "id": r["memory_id"], "person_id": r.get("person_id")}


class MemoryPatchBody(BaseModel):
    is_current: bool


@router.patch("/memory/{memory_id}")
async def memory_set_current(
    memory_id: str,
    body: MemoryPatchBody,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """#6: обратимая «неактуально» — toggle is_current (не archive/delete).
    Запись остаётся в БД и в поиске, помечена (не)актуальной."""
    user_id = (await get_user_id(tg_id)) or ""
    if not user_id or not await _memory_repo.get_by_id(memory_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="not found")
    n = await _memory_repo.set_current([memory_id], body.is_current, user_id=user_id)
    if not n:
        raise HTTPException(status_code=500, detail="failed to update memory")
    return {"ok": True, "is_current": body.is_current}


@router.delete("/memory/{memory_id}")
async def memory_delete(
    memory_id: str,
    tg_id: int = Depends(current_user_id),
) -> dict[str, Any]:
    """Удаление записи из 🧠 Память — жёсткий DELETE (не archive): строка
    физически уходит из Postgres вместе с колонкой embedding, что автоматом
    убирает факт и из RAG-поиска (core/memory_rag.py читает embedding из
    той же строки, отдельного vector store нет)."""
    user_id = (await get_user_id(tg_id)) or ""
    if not user_id or not await _memory_repo.get_by_id(memory_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="not found")
    ok = await _memory_repo.delete(memory_id, user_id=user_id)
    if not ok:
        raise HTTPException(status_code=500, detail="failed to delete memory")
    return {"ok": True}
