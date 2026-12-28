"""Reminders and deadlines of a task: scheduling, the user's time zone, reading dates and clock times.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
import asyncio
import json
import random
from functools import partial
from aiogram.types import Message
from datetime import date, timedelta, timezone
from typing import List, Optional, Tuple
from core.date_extract import REL_TIME_RE, apply_daypart, parse_when
from nexus.handlers import tasks

logger = tasks.logger


class _NexusReminderAdapter(tasks.ReminderAdapter):
    """Различия Задачи Nexus для общего движка core.reminder_scheduler.

    Все обращения к _repo/_bot/save_task_reminder/_get_user_tz/_care идут через
    глобалы модуля в момент вызова (а не через замыкание при импорте) — на этом
    держатся патчи в тестах и ленивая инициализация scheduler'а."""

    name = "task"
    callback_prefix = "task"
    default_title = "Задача"
    ask_reminder = "Сделано?"
    ask_deadline = "Сделал?"
    on_desk = True

    async def complete(self, task_id: str, title: str, *, tg_id: int, chat_id: int, tz_offset: int) -> str:
        import html
        await tasks.delete_task_reminder(task_id)
        res = await tasks.mark_done(task_id, tg_id, chat_id=chat_id)
        if res.outcome == tasks.deeds.FAILED:
            raise RuntimeError("status not saved")
        shown = html.escape(title, quote=False)
        if not res.ok and res.outcome != tasks.deeds.ALREADY:
            return f"{shown}: {tasks.done_text(res)}"
        spent = ""
        if res.expense:
            spent = f"\n📤 Записал расход: {res.expense.amount:,.0f}₽ — {html.escape(res.expense.description, quote=False)}"
        if res.ask:
            try:
                await tasks.ask_expense(partial(tasks._bot.send_message, chat_id), res)
            except Exception as e:  # noqa: BLE001 — дело уже закрыто, ответ на плашке важнее
                logger.warning("expense question not sent: %s", type(e).__name__)
        if res.recurring:
            nxt = (f" Следующий раз: {tasks.day_words(date.fromisoformat(res.next_date), tasks._now(tg_id).date())}."
                   if res.next_date else "")
            return f"✅ {shown} — сделано.{nxt}{spent}"
        phrase = f" {random.choice(tasks._DONE_PHRASES)}" if res.outcome == tasks.deeds.DONE else ""
        return f"✅ {shown} — сделано.{phrase}{tasks.streak_line(res)}{spent}"

    async def snooze(self, task_id: str, title: str, wall: str, *, tg_id: int, chat_id: int,
                     tz_offset: int) -> str:
        await tasks.delete_task_reminder(task_id)
        res, shifted = await tasks._postpone_reminder(chat_id, task_id, title, wall, tg_id, tz_offset)
        return shifted if res.ok else tasks.move_refusal(res)

    async def move(self, item: tasks.ReminderItem, reminder_wall: Optional[str], deadline_wall: Optional[str],
                   tz_offset: int) -> None:
        props: dict = {"Статус": tasks._status("Not started")}
        if reminder_wall:
            props["Напоминание"] = tasks._date_with_tz(reminder_wall, tz_offset)
        if deadline_wall:
            props["Дедлайн"] = tasks._date_with_tz(deadline_wall, tz_offset)
        await tasks._repo.set_props(item.id, props)

    async def archive(self, task_id: str, *, tg_id: int = 0) -> dict:
        """Убрать дело. Про запись меню спрашивает само, до этого. → чем вернуть."""
        res = await tasks.deeds.cancel(task_id, user_id=await tasks.get_user_id(tg_id) or "", tg_id=tg_id,
                                       source="reminder")
        if not res.ok or not res.undo:
            raise RuntimeError(f"cancel: {res.outcome}")
        return res.undo

    async def unarchive(self, task_id: str, undo: dict, *, tg_id: int = 0) -> None:
        await tasks.deeds.restore(task_id, user_id=await tasks.get_user_id(tg_id) or "", undo=undo)

    async def _owner_of(self, task_id: str) -> str:
        task = await tasks._repo.retrieve_for_job(task_id)
        return getattr(task, "user_id", "") or ""

    async def booking_ahead(self, task_id: str) -> bool:
        from core.booking.owner_cancel import booking_ahead
        user_id = await self._owner_of(task_id)
        return bool(user_id and await booking_ahead(user_id=user_id, nexus_task_id=str(task_id)))

    async def cancel_booking(self, task_id: str) -> Optional[str]:
        from core.booking.owner_cancel import cancel_linked
        try:
            user_id = await self._owner_of(task_id)
        except Exception as e:  # noqa: BLE001 — «не получилось отменить запись», а не тишина
            logger.warning("cancel_booking: %s", type(e).__name__)
            return None
        if not user_id:
            return None
        note = await cancel_linked(user_id=user_id, nexus_task_id=str(task_id), notify=tasks._notify_friend_via_zarya)
        return None if note is None else note.strip()

    def ask_time(self, tg_id: int, task_id: str, title: str) -> None:
        tasks._pending_set(tg_id, {"task_id": task_id, "action": "reschedule", "title": title})

    async def keeps_its_time(self, raw) -> bool:
        from core.booking.repo import get_booking_by_link
        from core.booking.tables import BLOCKING_BOOKING_STATUSES
        try:
            booking = await get_booking_by_link(user_id=raw.user_id, nexus_task_id=str(raw.id))
        except Exception as e:
            logger.warning("keeps_its_time: %s", type(e).__name__)
            return True                                  # не знаем — не переносим сами
        return bool(booking) and booking.status in BLOCKING_BOOKING_STATUSES

    def now(self) -> tasks.datetime:
        return tasks._now()

    async def get(self, task_id: str):
        return await tasks._repo.retrieve_for_job(task_id)

    async def current_tz(self, tg_id: int):
        return await tasks._get_user_tz(tg_id)

    async def is_muted(self, raw, tz_offset: int) -> bool:
        # Уход за котами: в период ухода напоминания задач ситтера владельцу молчат
        # (задачу ведёт ситтер; о просрочке предупредит core.care.send_overdue_alerts).
        return await asyncio.to_thread(tasks._care.is_muted, raw, tz_offset)

    async def on_fire(self, task_id: str) -> None:
        # Одноразовое напоминание очистится сразу после отправки — запоминаем, на какое время оно
        # стояло, чтобы «⏳ Отложить» посчитал дельту (и сдвинул дедлайн/бронь на неё).
        try:
            page = await tasks._repo.retrieve_for_job(task_id)
            if page and page.reminder:
                await tasks.save_fired_reminder(task_id, page.reminder)
        except Exception as e:
            logger.warning("on_fire: fired reminder not saved for %s: %s", task_id, e)
        await tasks._repo.set_in_progress(task_id, await self._owner_of(task_id))

    async def after_sent(self, task_id: str, first_message, title: str) -> None:
        await tasks.save_task_reminder(task_id, first_message.chat.id, first_message.message_id, title)
        # Плашка «⏰ Дедлайн» — это уже не отложка напоминания: прежнее сработавшее время
        # нельзя брать за основу дельты (иначе дедлайн уедет на часы лишнего).
        if str(getattr(first_message, "text", "") or "").startswith("⏰ Дедлайн"):
            await tasks.delete_fired_reminder(task_id)

    async def forget_fired(self, task_id: str) -> None:
        await tasks.delete_fired_reminder(task_id)

    async def clear_reminder(self, task_id: str) -> None:
        await tasks._repo.clear_reminder(task_id, await self._owner_of(task_id))

    async def set_reminder(self, task_id: str, wall: str, tz_offset: int) -> None:
        await tasks._repo.set_props(task_id, {"Напоминание": tasks._date_with_tz(wall, tz_offset)})

    async def shift_series(self, item: tasks.ReminderItem, new_reminder_wall: str,
                           new_deadline_wall: Optional[str], tz_offset: int) -> None:
        props: dict = {"Напоминание": tasks._date_with_tz(new_reminder_wall, tz_offset),
                       "Статус": tasks._status("Not started")}
        if new_deadline_wall:
            # со временем, если оно было ('весь день' остаётся датой → deadline_all_day не слетает)
            props["Дедлайн"] = tasks._date_with_tz(new_deadline_wall, tz_offset)
        if any(item.series):                       # перенос на один раз кончился вместе с циклом
            props["Место в серии"] = None
            props.setdefault("Дедлайн", {"date": None})
        await tasks._repo.set_props(item.id, props)

    async def owner_groups(self):
        # Два TG-аккаунта Кай делят один user_id (#202): один проход на user_id,
        # рассылка во все его чаты (recipients) — иначе второй проход
        # replace_existing перетирал бы job первого.
        from core.config import config
        from core.user_manager import get_user
        groups: dict = {}
        tz_by_tg: dict = {}
        for tg in config.allowed_ids:
            ud = await get_user(tg)
            if not ud:
                continue
            uid = ud.get("user_id", "")
            if not uid:
                continue
            groups.setdefault(uid, []).append(tg)
            try:
                tz_by_tg[tg] = await tasks._get_user_tz(tg)
            except Exception:
                tz_by_tg[tg] = 3
        return groups, tz_by_tg

    async def fetch_future_reminder(self, user_id: str):
        from core.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_future_reminder(user_id)

    async def fetch_past_reminder(self, user_id: str):
        from core.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_past_reminder(user_id)

    async def fetch_recurring_no_reminder(self, user_id: str):
        from core.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_recurring_without_reminder(user_id)

    async def fetch_future_deadline_no_reminder(self, user_id: str):
        from core.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_future_deadline_no_reminder(user_id)

    def to_item(self, task, tz_offset: int) -> tasks.ReminderItem:
        return tasks.ReminderItem(
            id=task.id,
            title=task.title or self.default_title,
            repeat=task.repeat or "Нет",
            repeat_time=task.repeat_time or "",
            reminder_wall=tasks._to_local_wall(task.reminder, tz_offset) if task.reminder else "",
            deadline_wall=tasks._deadline_wall(task, tz_offset),
            duration_min=task.duration_min,
            raw=task,
            series=tasks.deeds.series_place(task),
        )


# ЕДИНЫЙ движок напоминаний (core/reminder_scheduler.py) — тот же, что у Arcana.
# bot/scheduler читаются лениво из глобалов модуля (init_scheduler присваивает их позже).
_flow = tasks.ReminderScheduler(adapter=_NexusReminderAdapter())
_flow.bind(lambda: tasks._bot, lambda: tasks._scheduler)


async def restore_reminders_on_startup(periodic: bool = False) -> None:
    """Восстановить APScheduler jobs из PG: проходы 1–4 (логика — в core.reminder_scheduler).

    ``periodic=True`` — интервальный re-arm каждые 90 с (#210): APScheduler теряет
    in-memory job'ы при рестарте, pass 1/3/4 идемпотентны, а pass 2 для повторяющихся в
    periodic-режиме молчит, пока идёт цикл (иначе «⏰ Пропущено» сразу после живого «🔔»), и сдвигает
    серию, когда срок следующего цикла пришёл, а ответа нет."""
    await tasks._flow.restore(periodic=periodic)


def _now(uid: int = 0) -> tasks.datetime:
    offset = tasks._user_tz_offset.get(uid, 3)
    return tasks.datetime.now(timezone(timedelta(hours=offset)))


def _ensure_datetime(iso: str, default_time: str = "09:00") -> str:
    """Normalize date-only string to datetime: '2026-04-11' → '2026-04-11T09:00'."""
    if not iso:
        return iso
    if "T" not in iso:
        return iso[:10] + "T" + default_time
    return iso





def _say(value: str, uid: int = 0) -> str:
    """Дата словами («завтра в 10:00», «19 декабря»); не дата — как есть."""
    try:
        return tasks.when_words(value, tasks._now(uid).date())
    except (ValueError, TypeError):
        return value


def _format_task_dates(
    deadline_raw: str,
    reminder_raw: str,
    is_repeat: bool = False,
    repeat_label: str = "",
    tz_offset: Optional[int] = None,
    origin_tz: Optional[int] = None,
) -> str:
    """Единый формат дат задачи для /tasks и дейли-пинга (issue #169).

    Дедлайн и напоминание — две независимые даты (обе полный timestamp, любая
    может отсутствовать, могут различаться по дню/часу — штатно). Разводим
    визуально, иконками как в пушах бота ("⏰ Дедлайн" / "🔔 Напоминание"):
      - дедлайн     → "⏰ DD.MM HH:MM" (HH:MM только если у дедлайна есть время)
      - напоминание → "🔔 DD.MM HH:MM"
      - показываем ТОЛЬКО присутствующие, склейка через " · "
      - повторяющиеся → "🔄 <label>", дат не показываем

    Вход — УЖЕ локализованные настенные строки (см. `_to_local_wall`), формат
    'YYYY-MM-DD' или 'YYYY-MM-DDTHH:MM'. Возвращает строку (может быть пустой).

    Если известны ТЕКУЩИЙ пояс (`tz_offset`) и пояс постановки (`origin_tz`) и они различаются, рядом со временем
    показываем исходное: «⏰ 20.12 16:00 (14:00 МСК)» (docs/specs/TIMEZONE.md). Совпали или неизвестны — без скобок.
    """
    if is_repeat:
        return f"🔄 {repeat_label}" if repeat_label else "🔄"

    parts = []
    for icon, raw in (("⏰", deadline_raw or ""), ("🔔", reminder_raw or "")):
        if not raw or len(raw) < 10:
            continue
        date_part = raw[:10]
        s = f"{icon} {date_part[8:10]}.{date_part[5:7]}"
        if "T" in raw:
            time_part = raw.split("T", 1)[1][:5]
            if time_part:
                s += f" {time_part}"
                if tz_offset is not None:
                    note = tasks.wall_origin_note(raw, tz_offset, origin_tz)
                    if note:
                        s += f" ({note})"
        parts.append(s)
    return " · ".join(parts)


def _default_reminder(deadline: str, tz_offset: int) -> Optional[str]:
    """Дефолтное напоминание по дедлайну ('YYYY-MM-DD[THH:MM]', локальное время)
    или None, если оно уже в прошлом / дедлайн не разобрать."""
    if not deadline:
        return None
    tz = timezone(timedelta(hours=tz_offset))
    try:
        if "T" in deadline:
            dl = tasks.datetime.strptime(deadline[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=tz)
            rem = dl - timedelta(minutes=tasks.DEFAULT_REMINDER_LEAD_MIN)
        else:
            day = tasks.datetime.strptime(deadline[:10], "%Y-%m-%d")
            rem = day.replace(hour=tasks.DEFAULT_ALLDAY_REMINDER_HOUR, tzinfo=tz)
    except ValueError:
        return None
    if rem <= tasks.datetime.now(tz):
        return None
    return rem.strftime("%Y-%m-%dT%H:%M")


def named_reminder(reminder: str, tz_offset: int) -> tuple:
    """Названное напоминание → (что поставить, почему не ставим). Одно правило для всех путей создания дела (#693).

    Названный день без часа получает час по умолчанию; если он уже прошёл и это сегодня — ближайший целый час не раньше
    чем через час, пока он ещё сегодня. Явно названное прошедшее время не переносится."""
    now = tasks.datetime.now(timezone(timedelta(hours=tz_offset))).replace(tzinfo=None)
    try:
        if "T" in reminder:
            when = tasks.datetime.strptime(reminder[:16], "%Y-%m-%dT%H:%M")
        else:
            day = tasks.datetime.strptime(reminder[:10], "%Y-%m-%d")
            when = day.replace(hour=tasks.DEFAULT_ALLDAY_REMINDER_HOUR)
            if when <= now and day.date() == now.date():
                later = now + timedelta(hours=1, minutes=59, seconds=59)
                later = later.replace(minute=0, second=0, microsecond=0)
                if later.date() == now.date():
                    when = later
    except ValueError:
        return "", "не понял когда"
    if when <= now:
        return "", "это время уже прошло"
    return when.strftime("%Y-%m-%dT%H:%M"), ""


async def _schedule_reminder(chat_id: int, title: str, reminder_dt: str, task_id: str, tz_offset: int = 3,
                             recipients: Optional[List[int]] = None) -> None:
    """Тонкая обёртка над общим движком (core.reminder_scheduler). Имя и сигнатура
    сохранены: её зовут ~15 мест и патчат тесты."""
    await tasks._flow.schedule_reminder(chat_id, title, reminder_dt, task_id, tz_offset, recipients=recipients)


async def _schedule_deadline_check(chat_id: int, title: str, deadline_dt: str, task_id: str, tz_offset: int = 3,
                                   recipients: Optional[List[int]] = None,
                                   duration_min: Optional[int] = None) -> None:
    """Тонкая обёртка над общим движком; ``duration_min`` сдвигает пинг на конец дела."""
    await tasks._flow.schedule_deadline_check(chat_id, title, deadline_dt, task_id, tz_offset,
                                        recipients=recipients, duration_min=duration_min)


async def _get_user_tz(uid: int) -> int:
    """tz пользователя из единого источника (core.location, #170)."""
    return await tasks._location_get_user_tz(uid)


async def _get_effective_tz(uid: int, text: str) -> Tuple[int, str]:
    """tz ДЛЯ РАЗБОРА ЭТОГО КОНКРЕТНОГО текста — явная зона/город в самом
    сообщении ("13:00 мск", "по питерскому времени") побеждает сохранённый
    tz_{uid}, БЕЗ побочной записи в память (перелёты: пишет ДО прилёта в
    старом поясе про время в целевом, #26x). Возвращает (offset, label —
    для подстановки в Haiku-промпт вместо старого захардкоженного "МСК").

    Фолбэк идёт через локальный `_get_user_tz` (не напрямую
    `core.location.get_user_tz`) — многие тесты мокают именно
    `tasks._get_user_tz`; вызов напрямую тихо ломал бы им фолбэк на
    реальную PG (Connection refused в тестовом окружении без Postgres)."""
    override, city = tasks._resolve_offset(text or "")
    if override is not None:
        return override, (city or f"UTC{override:+d}")
    stored = await tasks._get_user_tz(uid)
    return stored, f"UTC{stored:+d}"


async def _update_user_tz(message: Message, text: str, user_id: str = "") -> None:
    uid = message.from_user.id

    # Город/UTC → offset через общий справочник (#170).
    offset, matched_city = tasks._resolve_offset(text)

    # Справочник не распознал город (нишевый/незнакомый) — спрашиваем Claude
    # (Haiku) за offset И канонiчное название города В ОДНОМ вызове, иначе
    # matched_city остаётся None и set_user_location молча не пишет city_ —
    # погода/Mini App продолжают показывать старую локацию, даже когда tz
    # обновился верно (issue: "я в уфе" — офсет от Haiku приходил, а город в
    # памяти не менялся, потому что справочник не совпал по падежу и Haiku
    # об этом никто не спрашивал).
    confident = True
    if offset is None:
        system = """Пользователь указывает где он находится (город/регион). Ответь ТОЛЬКО JSON без markdown:
{"offset": <смещение UTC в часах, целое число, или null>, "city": "<канонiчное имя города на английском для геокодинга погоды, или null>", "confident": <true|false>}

Примеры:
"я в екатеринбурге" → {"offset":5,"city":"Yekaterinburg","confident":true}
"переехала в дубай" → {"offset":4,"city":"Dubai","confident":true}
"я в улан-баторе" → {"offset":8,"city":"Ulaanbaatar","confident":true}
confident=false ТОЛЬКО если реально не можешь определить ни город, ни офсет по тексту (не путать с "непопулярный город" — если понял что за город, offset обычно ясен)."""
        try:
            raw = await tasks.ask_claude(text, system=system, max_tokens=100, role="parse", temperature=0)
            parsed = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            confident = bool(parsed.get("confident", True))
            if confident:
                offset = int(parsed["offset"])
                matched_city = parsed.get("city") or matched_city
            else:
                offset = None
        except Exception as e:
            # Сбой модели (сеть / битый JSON) — НЕ то же самое, что «Москва»: пояс не трогаем и честно говорим,
            # что не поняли. Раньше здесь молча ставился UTC+3, и серии уезжали при каждой ошибке API.
            logger.warning("_update_user_tz: model failed, zone unchanged: %s", e)
            await message.answer(
                "🌍 Не получилось разобрать город — попробуй ещё раз или напиши смещение, например UTC+5. "
                "Пояс остался прежним."
            )
            return

    if not confident or offset is None or not -12 <= offset <= 14:
        await message.answer(
            "🌍 Не распознан город — уточни страну или область (например «Россия, Башкортостан» "
            "или просто UTC+5), и я обновлю пояс и погоду. Пояс остался прежним."
        )
        return

    # ЕДИНАЯ точка смены пояса (бот, /tz обоих ботов, Mini App): core/tz_change.py.
    res = await tasks.change_user_tz(uid, offset=offset, city=matched_city, user_id=user_id)
    await message.answer(f"🕐 {tasks.tz_change_reply(res)}")


# ── Human date → ISO converter ────────────────────────────────────────────────







async def _human_date_to_iso(value: str, uid: int = 0) -> Optional[str]:
    """Конвертировать человекочитаемую дату в ISO строку.

    Обрабатывает: ISO даты (passthrough), 'завтра', 'послезавтра',
    'через N дней [в HH:MM]', дни недели, fallback через Claude Haiku.
    """
    import re as _re
    v = value.strip()

    # Уже ISO дата
    if _re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v

    tz_offset = await tasks._get_user_tz(uid)
    now = tasks.datetime.now(timezone(timedelta(hours=tz_offset)))

    # "завтра", "послезавтра", "сегодня"
    low = v.lower().strip()
    if low in tasks._HUMAN_DATE_MAP:
        result = now + timedelta(days=tasks._HUMAN_DATE_MAP[low])
        return result.strftime("%Y-%m-%d")

    # "через N дней/часов/минут": дата и названное время
    if REL_TIME_RE.search(low):
        when = parse_when(low, tz_offset, now)
        hhmm = apply_daypart(low, when["time"])
        return f"{when['date']}T{hhmm}" if hhmm else when["date"]

    # День недели: "в пятницу", "в понедельник"
    for day_name, wd in tasks._WEEKDAY_MAP.items():
        if day_name in low:
            current_wd = now.weekday()
            diff = (wd - current_wd) % 7
            if diff == 0:
                diff = 7  # следующая неделя
            result = now + timedelta(days=diff)
            return result.strftime("%Y-%m-%d")

    # Fallback: Claude Haiku
    try:
        now_str = now.strftime("%Y-%m-%d %H:%M")
        system = f"Пользователь указывает дату. Верни ТОЛЬКО дату в формате YYYY-MM-DD. Без объяснений.\nСейчас: {now_str} (UTC+{tz_offset})"
        raw = await tasks.ask_claude(v, system=system, max_tokens=20, role="parse", temperature=0)
        raw = raw.strip()
        if _re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            return raw
    except Exception as e:
        logger.error("_human_date_to_iso Claude fallback error: %s", e)

    return None


# ── Relative time parser ───────────────────────────────────────────────────────












# Ночная логика «завтра» = «сегодня» (до 05:00) — детерминированная страховка
# поверх prompt-инструкции для Haiku, аналогично core/classifier.py
# _BARE_TOMORROW_RE (маленькая модель не гарантированно следует инструкции
# из промпта на каждый запрос). \b исключает «послезавтра».
_NIGHT_OWL_TOMORROW_RE = _re.compile(r"\bзавтра\b", _re.IGNORECASE)


def _correct_night_owl_tomorrow(dt_str: Optional[str], text: str, tz_offset: int) -> Optional[str]:
    """Правит дату на «сегодня», если в тексте голое «завтра», сейчас ночь
    (до 05:00) и Claude всё равно посчитал реальное завтра. Если Claude сам
    уже вернул сегодня — не трогаем (иначе можно откатить верную дату)."""
    if not dt_str or not text or not tasks._NIGHT_OWL_TOMORROW_RE.search(text):
        return dt_str
    now_local = tasks.datetime.now(timezone(timedelta(hours=tz_offset)))
    if now_local.hour >= 5:
        return dt_str
    today_str = now_local.strftime("%Y-%m-%d")
    wrong_tomorrow_str = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")
    if dt_str.startswith(wrong_tomorrow_str):
        fixed = today_str + dt_str[len(wrong_tomorrow_str):]
        logger.info("night-owl 'завтра' correction: %s -> %s", dt_str, fixed)
        return fixed
    return dt_str


# ── Явное время в тексте задачи (issues #33, #89) ──────────────────────────────

# Извлекаемое время: «18:30», «13 часов», «в 13». «через N часов» исключено
# (это relative, считается в _parse_relative_time), «в 3 июля» — дата, не время.
_EXPLICIT_CLOCK_RE = _re.compile(
    r"\b(\d{1,2}):(\d{2})\b"
    r"|(?<!через )\b(\d{1,2})\s*час(?:а|ов)?\b"
    r"|\bв\s+(\d{1,2})\b(?!\s*(?:[:.\d]|янв|фев|мар|апр|ма[яе]|июн|июл|авг|сен|окт|ноя|дек))",
    _re.IGNORECASE,
)

# Неизвлекаемые маркеры времени: «утром/вечером» (час знает только Haiku)
# и «13.07» (точка — неоднозначно дата/время, доверяем парсингу Haiku).
_DAYPART_RE = _re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\bутр\w*\b|\bвечер\w*\b|\bднём\b|\bночь\w*\b",
    _re.IGNORECASE,
)


def _extract_explicit_clock(text: str) -> Optional[str]:
    """Достать явное время «HH:MM» из текста: «18:30», «13 часов», «в 13»."""
    for m in tasks._EXPLICIT_CLOCK_RE.finditer(text):
        if m.group(1) is not None:
            h, mi = int(m.group(1)), int(m.group(2))
        elif m.group(3) is not None:
            h, mi = int(m.group(3)), 0
        else:
            h, mi = int(m.group(4)), 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return "%02d:%02d" % (h, mi)
    return None


def _apply_user_time(reminder_time: str, original_text: str) -> str:
    """Сверить время напоминания с тем, что реально написал пользователь.

    - Claude добавил время (T09:00), а в тексте его нет → срезать до даты,
      время переспросим (issue #33).
    - Claude вернул дату без времени, а в тексте время есть («13 часов»)
      → подставить из текста (issue #89).
    """
    user_clock = tasks._extract_explicit_clock(original_text)
    user_specified = bool(user_clock) or bool(tasks._DAYPART_RE.search(original_text))
    if "T" in reminder_time and not user_specified:
        return reminder_time[:10]
    if "T" not in reminder_time and user_clock:
        return "%sT%s" % (reminder_time[:10], user_clock)
    return reminder_time
