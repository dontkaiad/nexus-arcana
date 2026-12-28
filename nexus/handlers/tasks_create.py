"""Creating a task: what was parsed, the questions about it, the confirmation.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
from aiogram.types import Message
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from nexus.handlers import tasks

logger = tasks.logger


# ── Handlers ───────────────────────────────────────────────────────────────────

_REMIND_WORDS = {"напомни", "напоминай", "remind", "напомнить", "напомни мне", "напоминалку", "напоминание"}


def _has_remind_word(text: str) -> bool:
    """Проверить что в тексте есть слово-триггер напоминания."""
    low = text.lower()
    return any(w in low for w in tasks._REMIND_WORDS)


_WHEN_KW_REM_RE = _re.compile(r"напомни\w*|напоминани\w*|напоминалк\w*", _re.IGNORECASE)
_WHEN_KW_DL_RE = _re.compile(r"дедлайн\w*|срок\w*", _re.IGNORECASE)


def _patch_when(iso: Optional[str], when: dict) -> Optional[str]:
    """Подставить явные дату/время из текста (when) в значение Haiku (iso).
    Что в тексте не названо — остаётся как вернул Haiku."""
    date = when.get("date") or (iso[:10] if iso else None)
    if not date:
        return iso
    time = when.get("time") or (iso[11:16] if iso and "T" in iso else None)
    return f"{date}T{time}" if time else date


def _override_when_from_text(data: dict, text: str, now: datetime) -> None:
    """Детерминированный override: явная дата/время в тексте побеждают Haiku.

    Текст режется по ключевым словам: после «напомни*» — сегмент напоминания,
    после «дедлайн/срок» — дедлайна, до первого ключевого слова — дедлайн.
    Каждый сегмент разбирает parse_when. Недостающее (дату или время)
    оставляем от Haiku: «20 числа» при сегодня=13-е → 20-е ТЕКУЩЕГО месяца,
    а не 2026-12-20, как ошибочно вернул бы Haiku. Меняет data на месте.
    """
    tz_offset = int(now.utcoffset().total_seconds() // 3600) if now.utcoffset() else 3
    kws = sorted(
        [(m.start(), m.end(), "reminder") for m in tasks._WHEN_KW_REM_RE.finditer(text)]
        + [(m.start(), m.end(), "deadline") for m in tasks._WHEN_KW_DL_RE.finditer(text)]
    )
    explicit_deadline_kw = any(k[2] == "deadline" for k in kws)
    segs: dict = {}
    if not kws:
        segs["deadline"] = text
    else:
        for i, (_s, e, kind) in enumerate(kws):
            end = kws[i + 1][0] if i + 1 < len(kws) else len(text)
            segs[kind] = (segs[kind] + " " if kind in segs else "") + text[e:end]
        if kws[0][0] > 0 and not explicit_deadline_kw:
            segs["deadline"] = text[: kws[0][0]]  # «завтра в 10 напомни в 9:30»

    for kind, seg in segs.items():
        when = tasks._parse_when(seg, tz_offset, now)
        if not (when["date"] or when["time"]):
            continue
        if kind == "reminder":
            if data.get("reminder"):
                data["reminder"] = tasks._patch_when(data["reminder"], when)
            elif not explicit_deadline_kw and data.get("deadline"):
                # «напомни <дата>» — Haiku положил её в deadline, дальше он
                # копируется в reminder_time (см. handle_task_parsed).
                data["deadline"] = tasks._patch_when(data["deadline"], when)
            elif when["date"]:
                data["reminder"] = tasks._patch_when(None, when)
        else:  # deadline
            if data.get("deadline") or when["date"]:
                data["deadline"] = tasks._patch_when(data.get("deadline"), when)


def _keep_the_promise(data: dict, tz_offset: int) -> None:
    """Названное напоминание, которое не поставить, не обещается. День при этом не теряется: он остаётся сроком."""
    named = data["reminder_time"]
    data["reminder_time"], why = tasks.named_reminder(named, tz_offset)
    if why:
        data["_no_reminder"] = why
        if not data.get("deadline") and why == "это время уже прошло":
            data["deadline"] = named[:10]


async def handle_task_parsed(message: Message, data: dict, original_text: str = "") -> None:
    """Дело из разобранной фразы: записывается сразу, вопросов нет (#693).

    `original_text` — авторитетный текст юзера от вызывающего (classifier).
    Для голосовых это транскрипт Whisper; `message.text` там пуст, поэтому
    опираться на него нельзя (иначе гвард #33 срежет легитимное напоминание)."""
    uid = message.from_user.id
    logger.info("handle_task_parsed: title=%s deadline=%s", data.get("title"), data.get("deadline"))

    if not data.get("title"):
        await message.answer("Не понял, что за дело. Напиши, что сделать.")
        return

    said = data.get("category") or ""          # на карточке та же категория, что ляжет в базу
    if said not in tasks.PRACTICE_CATEGORIES and tasks.categories.find(said):
        data["category"] = (tasks.categories.find(said, tasks.categories.TASKS) or tasks.categories.get("other")).name

    # #26x: длительность (raw text "2 часа" от classifier, поле "duration"
    # в схеме task) — детерминированный regex-парсинг, а не Haiku, тем же
    # `parse_duration_minutes`, что и в _apply_edit (issue: раньше поля
    # "duration" в схеме создания не было вообще — "длительность 2 часа"
    # молча терялось, не попадая ни в дедлайн, ни в note).
    if data.get("duration"):
        data["duration_min"] = tasks.parse_duration_minutes(data["duration"])

    # Авторитетный текст от classifier (транскрипт для голосовых); fallback
    # на message.text для прямых вызовов/текстовых сообщений. Считаем ОДИН
    # эффективный tz для всей функции (включая ветку repeat и итоговый
    # _do_save_task ниже) — явная зона в тексте ("13:00 мск") побеждает
    # сохранённый tz_{uid}, перелёты (#26x). Кладём в data["_tz_offset"], т.к.
    # _do_save_task не видит original_text и иначе переоткрыл бы сохранённый.
    original_text = original_text or message.text or ""
    tz_offset, _tz_label = await tasks._get_effective_tz(uid, original_text)
    data["_tz_offset"] = tz_offset
    has_remind = tasks._has_remind_word(original_text)

    repeat = data.get("repeat") or "Нет"
    if repeat and repeat != "Нет":
        repeat_time_raw = data.get("repeat_time") or "09:00"
        time_str, _ivl = tasks._parse_repeat_time(repeat_time_raw)
        try:
            h, m = map(int, time_str.split(":"))
        except Exception:
            h, m = 9, 0
        user_tz = timezone(timedelta(hours=tz_offset))
        now = datetime.now(user_tz)
        first_run = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if first_run <= now:
            first_run = first_run + timedelta(days=1)
        # Повторяющаяся задача: дедлайн НЕ ставим (только reminder_time для повтора)
        # Дедлайн оставляем только если пользователь задал его явно (напр. "до пт")
        if not data.get("deadline"):
            data["deadline"] = None
        data["reminder_time"] = first_run.strftime("%Y-%m-%dT%H:%M")
        logger.info("handle_task_parsed: repeat=%s ivl=%d → first_run=%s deadline=%s repeat_time_raw=%s",
                     repeat, _ivl, first_run, data["deadline"], repeat_time_raw)
        await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Явная дата/время в тексте побеждают ISO от Haiku (не повторяющиеся задачи).
    try:
        tasks._override_when_from_text(data, original_text, datetime.now(timezone(timedelta(hours=tz_offset))))
    except Exception as e:  # override — страховка, не должна ронять создание
        logger.warning("handle_task_parsed: when override failed: %s", e)

    # Гвард: если Haiku додумал reminder, но в тексте нет слова «напомни» —
    # отбрасываем галлюцинированное напоминание (issue #33).
    if not has_remind:
        if data.get("reminder"):
            logger.info(
                "handle_task_parsed: drop hallucinated reminder=%s (no remind word in text)",
                data.get("reminder"),
            )
            data.pop("reminder", None)
        if data.get("reminder_time"):
            logger.info(
                "handle_task_parsed: drop hallucinated reminder_time=%s (no remind word in text)",
                data.get("reminder_time"),
            )
            data.pop("reminder_time", None)

    # Если Haiku вернул отдельный reminder (отличается от deadline) — используем его напрямую
    if data.get("reminder") and data["reminder"] != data.get("deadline"):
        data["reminder_time"] = data.pop("reminder")
        logger.info("handle_task_parsed: explicit reminder from Haiku: %s", data["reminder_time"])
        _keep_the_promise(data, tz_offset)
        await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # «через N минут/часов» — момент напоминания, «через N дней» — дедлайн; считает код, не модель.
    rel_match = tasks._REL_TIME_RE.search(original_text)
    if rel_match:
        relative_time = tasks._parse_relative_time(original_text, tz_offset)
        unit = rel_match.group(2).lower()
        if unit.startswith("мин") or unit.startswith("ч"):
            data["reminder_time"] = relative_time
            data["deadline"] = None
        else:
            data["deadline"] = relative_time

    # «напомни <когда>»: названное время — это напоминание; дедлайн остаётся, только если он назван отдельно
    has_explicit_deadline = bool(_re.search(r"\bдедлайн\b|\bдо\s+\d", original_text, _re.IGNORECASE))
    if has_remind and data.get("deadline") and not data.get("reminder_time"):
        data["reminder_time"] = data["deadline"]
        if not has_explicit_deadline:
            data["deadline"] = None
        data["reminder_time"] = tasks._apply_user_time(data["reminder_time"], original_text)

    if data.get("reminder_time"):
        _keep_the_promise(data, tz_offset)
    elif data.get("deadline"):
        auto = tasks._default_reminder(data["deadline"], tz_offset)
        if auto:
            data["reminder_time"] = auto
            data["_auto_reminder"] = True
    if has_remind and not data.get("reminder_time") and not data.get("deadline"):
        data["_no_reminder"] = "не понял когда"

    await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
