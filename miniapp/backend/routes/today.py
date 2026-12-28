"""miniapp/backend/routes/today.py — GET /api/today (PG-native, Notion-free)."""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends

from core.claude_client import ask_claude
from core.deeds import series_place
from core.user_manager import get_user_id
from core.budget import (
    budget_day_limit_from_plan,
    is_parallel_limit,
)
from core.recurrence import series_falls_on
from core.repos.pg_finance_repo import PgNexusBudgetRepo
from core.repos.pg_tasks_repo import PgTasksRepo, Task as PgTask

from miniapp.backend import cache
from miniapp.backend.auth import current_user_id
from miniapp.backend._helpers import (
    BOT_NEXUS,
    cat_from_notion,
    extract_time,
    first_emoji,  # re-exported для back-compat тестов
    prio_from_notion,
    rich_text,
    select_name,
    time_origin,
    title_text,
    to_local_date,
    today_user_tz,
)

logger = logging.getLogger("miniapp.today")

router = APIRouter()

_budget_repo = PgNexusBudgetRepo()
_tasks_repo = PgTasksRepo()

_WEEKDAYS_RU = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]



def _parse_iso(s: str):
    from datetime import datetime, timezone
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _task_summary(task: PgTask, tz_offset: int) -> dict:
    # PG-native: читаем атрибуты доменного объекта, не Notion-страницу.
    created = getattr(task, "created_at", None)
    if created is not None and not isinstance(created, str):
        # PgTask может хранить datetime — фронту нужен ISO-стринг.
        created = created.isoformat()
    repeat = task.repeat if task.repeat not in ("Нет", "", None) else None
    return {
        "id": task.id,
        "title": task.title,
        "cat": task.category or "",
        "prio": prio_from_notion(task.priority),
        "deadline_raw": task.deadline or "",
        "deadline_all_day": bool(getattr(task, "deadline_all_day", False)),
        "tz_offset": getattr(task, "tz_offset", None),
        "reminder_raw": task.reminder or "",
        "repeat_time": (task.repeat_time or "").strip(),
        "repeat": repeat,
        # v1.2.5 (bug #1B): маркер «выполнено сегодня» для повторяющихся.
        "completed_raw": task.completed_at or "",
        # wave8.22: для задач без срока — дата создания, чтобы фронт показал «N дней назад».
        "created_at": created,
    }


def _occurrence(repeat_time: str, repeat: Optional[str], today_date, deadline_date, reminder_date) -> bool:
    """Is today a real occurrence of a repeating series (wave8.58: anchor ± k × interval)."""
    m = re.search(r"every_(\d+)d", repeat_time or "")
    interval = int(m.group(1)) if m else None
    if interval:
        anchor = reminder_date or deadline_date
        return bool(anchor) and (today_date - anchor).days % interval == 0
    if repeat_time and repeat in ("Еженедельно", "Ежемесячно"):
        return series_falls_on(today_date, repeat, deadline_date, reminder_date)
    return True


def occurs_on(task: PgTask, today_date, tz_offset: int) -> bool:
    """Does an open, not overdue task belong to the plan of `today_date`."""
    deadline = to_local_date(task.deadline, tz_offset)
    reminder = to_local_date(task.reminder, tz_offset)
    repeat_time = (task.repeat_time or "").strip()
    repeat = task.repeat if task.repeat not in ("Нет", "", None) else None
    if repeat_time and any(series_place(task)):
        # moved for one time: on the new day instead of its own, and after both by the series
        at_reminder, at_deadline = (date.fromisoformat(x[:10]) if x else None for x in series_place(task))
        last = max(x for x in (deadline, reminder, at_reminder, at_deadline) if x)
        return today_date in (deadline, reminder) or (
            today_date > last and _occurrence(repeat_time, repeat, today_date, at_deadline, at_reminder))
    if repeat_time:
        return _occurrence(repeat_time, repeat, today_date, deadline, reminder) or today_date in (deadline, reminder)
    return today_date in (deadline, reminder)


async def _fetch_nexus_tasks(user_id: str) -> list[PgTask]:
    # Активные задачи Nexus из PG (Статус != Done/Complete). Overdue включены
    # (они не Done), классификация по дедлайну — ниже в get_today.
    return await _tasks_repo.active(user_id)


async def _spent_today(user_id: str, today_iso: str, tomorrow_iso: str) -> int:
    """Потрачено сегодня для «Бюджета дня». 📦 Разовые / 🔒 Фикс исключены —
    у них свой лимит на весь период, не дневная норма (тот же принцип, что в
    finance.py::_view_today, коммит 894228b; предикат core.budget.is_parallel_limit)."""
    try:
        entries = await _budget_repo.query(
            date_from=today_iso,
            date_to=today_iso,
            type_="💸 Расход",
            page_size=100,
            user_id=user_id,
        )
        return int(round(sum(
            e.amount for e in entries if not is_parallel_limit(e.category or "")
        )))
    except Exception as e:
        logger.warning("_spent_today PG query failed: %s", e)
        return 0


async def _discretionary_free(user_id: str, today_iso: str, tz_offset: int) -> int:
    """«Свободно» в «Мой день» — теперь та же величина, что бот показывает как
    «Свободных» (#237: core.budget.discretionary_free, единая формула для
    обеих сторон — раньше расходились и обе игнорировали 📦 Разовые)."""
    try:
        from core.budget import discretionary_free
        res = await discretionary_free(user_id, tz_offset)
        return int(round(res[0])) if res else 0
    except Exception as e:
        logger.warning("_discretionary_free failed: %s", e)
        return 0


async def _adhd_context_memories(user_id: str) -> list[str]:
    try:
        from core.repos.memory_repo import _repo as _mem_repo
        mems = await _mem_repo.find_by_category(
            "🦋 СДВГ", is_current=True, user_id=user_id, page_size=3,
        )
        return [m.fact for m in mems if m.fact]
    except Exception as e:
        logger.warning("adhd memories fetch failed: %s", e)
        return []


# wave8.62 (issue #71): слова-плейсхолдеры — маркер галлюцинации Haiku
# («положи штуку в одно место»). Совет с любым из них считаем браком.
PLACEHOLDER_WORDS = {
    "штука", "штуку", "штукой", "штуки", "вещь", "вещи", "вещью",
    "что-то", "чего-то", "нечто", "что-нибудь",
}

# Статичный fallback — отдаём когда Haiku дважды выдал брак.
# НЕ кешируется, чтобы следующий заход попробовал сгенерить заново.
_FALLBACK_TIP = "Главное на сегодня — закрой одну задачу, не пытайся все."


def _validate_tip(text: str) -> "tuple[bool, str]":
    """Возвращает (valid, reason)."""
    words = set(text.lower().split())
    bad = words & PLACEHOLDER_WORDS
    if bad:
        return False, f"placeholder words: {bad}"
    word_count = len(text.split())
    if word_count > 20:
        return False, f"too long: {word_count} words"
    if word_count < 5:
        return False, f"too short: {word_count} words"
    return True, ""


_TIP_SYSTEM = (
    "Ты — внешний мозг Кай. Напиши ОДНО предложение, максимум 15 слов — "
    "СДВГ-friendly совет на сегодня. Женский род. Конкретный, практичный.\n"
    "ЗАПРЕЩЕНО: плейсхолдеры ('штука', 'вещь', 'что-то', 'нечто'), "
    "общие фразы ('что-то делать'), markdown, эмодзи, двоеточия в начале.\n"
    "У каждой задачи в списке указан срок (или его отсутствие) — сверяй с "
    "сегодняшней датой. НЕЛЬЗЯ советовать делать что-то \"прямо сейчас\", "
    "если её срок НЕ сегодня (другой день или без срока вообще) — для таких "
    "давай совет по подготовке/планированию, не по немедленному действию.\n"
    "ЗАПРЕЩЕНЫ двусмысленные/пошлые слова со случайным вторым значением "
    "(например \"кончишь\" вместо \"закончишь\"/\"завершишь\") — только "
    "нейтральная лексика.\n"
    "НЕ придумывай относительные дни (\"завтра\", \"послезавтра\", "
    "\"на выходных\") для обоснования срочности — если срок задачи сегодня, "
    "объясняй важность через СЕГОДНЯ (что будет сегодня вечером/дальше по "
    "дню), а не выдуманным \"завтра\", которое не имеет отношения к её сроку.\n"
    "Примеры качества:\n"
    "ХОРОШО: «Поставь телефон на видное место у кровати — иначе утром "
    "забудешь дома.»\n"
    "ХОРОШО: «Перед выходом проверь: ключи, кошелёк, наушники — раз, два, "
    "три, готово.»\n"
    "ПЛОХО: «Положи штуку в одно место рядом с вещами — будет удобно.» "
    "(плейсхолдеры)\n"
    "ПЛОХО: «Не забывай про важные дела.» (общая фраза без конкретики)\n"
    "ПЛОХО: «Позвони Артёму прямо сейчас» когда его срок — другой день "
    "(врёт про срочность)\n"
    "ПЛОХО: «Упакуй роутер сейчас, чтобы не искать его завтра» когда срок "
    "задачи СЕГОДНЯ (при чём тут завтра? срок сегодня, а не завтра)"
)


async def _ask_tip(prompt: str) -> str:
    try:
        text = await ask_claude(prompt=prompt, system=_TIP_SYSTEM,
                                max_tokens=80, temperature=0.4,
                                role="short_text")
    except Exception as e:
        logger.error("ADHD tip generation failed: %s", e)
        return ""
    return (text or "").strip()


async def _generate_adhd_tip(tg_id: int, today_str: str,
                             task_summaries: list[dict], user_id: str) -> str:
    cached = cache.get_tip(tg_id, today_str)
    # wave8.6: старые кэшированные советы с markdown (звёздочки, длинные) —
    # игнорируем. wave8.62: не отдаём кэш, не прошедший валидацию (issue #71).
    if cached and "**" not in cached and _validate_tip(cached)[0]:
        return cached

    memories = await _adhd_context_memories(user_id)
    # #234: раньше сюда шли голые title без срока — Haiku не могла понять,
    # что задача на другой день, и советовала "звони Артёму прямо сейчас"
    # для задачи с дедлайном через неделю. Теперь срок явный в каждой строке.
    lines = []
    for t in task_summaries[:10]:
        title = t.get("title") or ""
        if not title:
            continue
        deadline = (t.get("deadline_raw") or "")[:10]
        if deadline == today_str:
            lines.append(f"- {title} (срок: сегодня)")
        elif deadline:
            lines.append(f"- {title} (срок: {deadline}, НЕ сегодня)")
        else:
            lines.append(f"- {title} (без срока)")
    tasks_ctx = "\n".join(lines) or "нет активных задач"
    mem_ctx = "\n".join(f"- {m}" for m in memories) or "нет"

    prompt = (
        f"Сегодня {today_str}.\n\n"
        f"Активные задачи:\n{tasks_ctx}\n\n"
        f"Что знаю про её СДВГ:\n{mem_ctx}"
    )

    text = await _ask_tip(prompt)
    valid, reason = _validate_tip(text)
    if not valid:
        # Haiku недетерминирован — один retry с тем же промптом.
        logger.warning("tip_quality_fail (retry) %r — %s", text, reason)
        text = await _ask_tip(prompt)
        valid, reason = _validate_tip(text)
    if not valid:
        logger.warning("tip_quality_fail (fallback) %r — %s", text, reason)
        return _FALLBACK_TIP

    cache.set_tip(tg_id, today_str, text)
    return text


@router.post("/today/refresh-tip")
async def refresh_tip(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """wave8.6: сбрасываем кэш СДВГ-совета и генерим заново."""
    today_date, _ = await today_user_tz(tg_id)
    today_str = today_date.isoformat()
    cache.delete_tip(tg_id, today_str)
    user_id = (await get_user_id(tg_id)) or ""
    tasks_raw = await _fetch_nexus_tasks(user_id)
    summaries = [_task_summary(t, 3) for t in tasks_raw]
    tip = await _generate_adhd_tip(tg_id, today_str, summaries, user_id)
    return {"tip": tip}


@router.get("/today")
async def get_today(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    from core.day_streak import get_streak, is_rest_day_available

    today_date, tz_offset = await today_user_tz(tg_id)
    today_str = today_date.isoformat()
    tomorrow_str = (today_date + timedelta(days=1)).isoformat()
    weekday = _WEEKDAYS_RU[today_date.weekday()]

    user_id = (await get_user_id(tg_id)) or ""

    tasks_raw = await _fetch_nexus_tasks(user_id)
    summaries = [_task_summary(t, tz_offset) for t in tasks_raw]
    # Сохраняем прежний порядок (Notion query сортировал по дедлайну ascending).
    summaries.sort(key=lambda s: s["deadline_raw"] or "9999-99-99")

    overdue: list[dict] = []
    scheduled: list[dict] = []
    today_no_time: list[dict] = []
    no_date: list[dict] = []  # wave7.3: без дедлайна и без напоминалки
    future: list[dict] = []

    for s in summaries:
        deadline_date = to_local_date(s["deadline_raw"], tz_offset)
        deadline_time = extract_time(s["deadline_raw"], tz_offset, s.get("deadline_all_day", False))
        reminder_date = to_local_date(s["reminder_raw"], tz_offset)
        repeat_time = s["repeat_time"] or None

        # v1.2.5 (bug #1B): повторяющаяся задача, у которой «Время завершения»
        # уже сегодня — выполнена в этой итерации, не показываем в расписании.
        # Появится снова на следующее вхождение (через interval_days).
        completed_today = False
        if repeat_time and s.get("completed_raw"):
            completed_local = to_local_date(s["completed_raw"], tz_offset)
            if completed_local and completed_local >= today_date:
                completed_today = True
        if completed_today:
            continue

        is_occurrence_today = _occurrence(repeat_time or "", s["repeat"], today_date, deadline_date, reminder_date)

        if deadline_date and deadline_date < today_date:
            overdue.append({
                "id": s["id"],
                "title": s["title"],
                "cat": s["cat"],
                "prio": s["prio"],
                "days_ago": (today_date - deadline_date).days,
            })
            continue

        is_today = deadline_date == today_date or reminder_date == today_date
        has_time_today = (deadline_date == today_date) and deadline_time is not None

        if (repeat_time and is_occurrence_today) or has_time_today:
            t = repeat_time if repeat_time else deadline_time
            interval_raw: Optional[str] = None
            # wave8.4: формат "HH:MM|every_Nd" — разбираем server-side.
            if t and "|" in t:
                parts = t.split("|", 1)
                t = parts[0].strip() or None
                interval_raw = parts[1].strip() or None
            reminder_min: Optional[int] = None
            if has_time_today and s["reminder_raw"]:
                dl_dt = _parse_iso(s["deadline_raw"])
                rm_dt = _parse_iso(s["reminder_raw"])
                if dl_dt and rm_dt:
                    delta = (dl_dt - rm_dt).total_seconds() / 60
                    if delta > 0:
                        reminder_min = int(round(delta))
            scheduled.append({
                "id": s["id"],
                "title": s["title"],
                "cat": s["cat"],
                "prio": s["prio"],
                "time": t,
                "time_origin": (None if repeat_time else
                                time_origin(s["deadline_raw"], tz_offset, s.get("tz_offset"),
                                            s.get("deadline_all_day", False))),
                "reminder_min": reminder_min,
                "streak": 0,
                "repeat": interval_raw or s["repeat"],
            })
            continue

        if is_today:
            # wave8.9: показываем и дедлайн, и время напоминалки, если есть
            reminder_time = extract_time(s["reminder_raw"], tz_offset)
            today_no_time.append({
                "id": s["id"],
                "title": s["title"],
                "cat": s["cat"],
                "prio": s["prio"],
                "date": today_str,
                "deadline_time": deadline_time,
                "deadline_time_origin": time_origin(s["deadline_raw"], tz_offset, s.get("tz_offset"),
                                                    s.get("deadline_all_day", False)),
                "reminder_time": reminder_time,
                "reminder_time_origin": time_origin(s["reminder_raw"], tz_offset, s.get("tz_offset")),
                "repeat": s["repeat"],
                "repeat_time": s["repeat_time"] or None,
            })
        elif deadline_date and deadline_date > today_date:
            future.append({
                "id": s["id"],
                "title": s["title"],
                "cat": s["cat"],
                "prio": s["prio"],
                "date": deadline_date.isoformat(),
                "repeat": s["repeat"],
            })
        elif not deadline_date and not reminder_date:
            created_date = to_local_date(s.get("created_at"), tz_offset)
            no_date.append({
                "id": s["id"],
                "title": s["title"],
                "cat": s["cat"],
                "prio": s["prio"],
                "repeat": s["repeat"],
                "repeat_time": s["repeat_time"] or None,
                "days_since_created": (today_date - created_date).days
                if created_date else None,
            })

    future.sort(key=lambda x: x["date"])
    # wave7.3: на главном экране — только «Сегодня», без будущих
    tasks_out = today_no_time

    scheduled.sort(key=lambda x: x["time"] or "")
    overdue.sort(key=lambda x: -x["days_ago"])

    spent_today = await _spent_today(user_id, today_str, tomorrow_str)
    day_limit = await budget_day_limit_from_plan(user_id, tz_offset)
    left = day_limit - spent_today
    pct = int(round(spent_today / day_limit * 100)) if day_limit else 0
    # «Свободно» — отдельная накопительная величина (Σ дискр. лимитов − Σ трат
    # этих категорий с начала периода). НЕ путать с «Бюджет дня» выше.
    discretionary_free = await _discretionary_free(user_id, today_str, tz_offset)

    streak_data = get_streak(tg_id, today_str)
    rest_available = is_rest_day_available(tg_id)

    tip = await _generate_adhd_tip(tg_id, today_str, summaries, user_id)

    return {
        "date": today_str,
        "weekday": weekday,
        "tz_offset": tz_offset,
        "streak": {
            "current": streak_data.get("streak", 0),
            "best": streak_data.get("best", 0),
            "last_activity_date": streak_data.get("last_activity_date"),
            "rest_day_available": rest_available,
        },
        "budget": {
            "day": day_limit,
            "spent_today": spent_today,
            "left": left,               # day_limit − spent_today (для «Бюджет дня»)
            "pct": pct,
            "discretionary_free": discretionary_free,   # для карточки «Свободно»
        },
        "overdue": overdue,
        "scheduled": scheduled,
        "tasks": tasks_out,
        "no_date": no_date,
        # Счётчик прогресса «Мой день» (0/N) — ТОЛЬКО задачи с реальным
        # дедлайном/напоминанием на сегодня: scheduled (время) + today_no_time
        # (без времени). no_date (бэклог без даты вообще) в счётчик НЕ входит.
        "progress_total": len(scheduled) + len(tasks_out),
        "adhd_tip": tip,
    }
