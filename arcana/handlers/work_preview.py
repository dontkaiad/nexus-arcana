"""arcana/handlers/work_preview.py — preview-flow создания Работы (паритет с Nexus tasks).

Поток:
1. handle_add_work_preview парсит текст через Sonnet (PARSE_WORK_SYSTEM из works.py),
   НЕ пишет в Notion, создаёт pending в SQLite, шлёт превью карточки с
   [✅ Сохранить] [❌ Отмена].
2. Любое следующее сообщение от Кай (пока pending активен) парсится через
   Haiku → обновляет deadline / reminder / title в pending → редактирует превью.
3. work_save callback — создаёт запись в 🔮 Работы, ставит reminder через
   arcana_reminder_flow, удаляет pending, шлёт «⚡ Работа создана!».
4. work_cancel callback — удаляет pending, «❌ Отменено».
"""
from __future__ import annotations

import hashlib
import json
import logging
import re as _re
import sqlite3 as _sqlite3
import time as _time
import traceback as tb
from datetime import datetime, timedelta, timezone
from typing import Optional

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from core.arcana_gate import works as works_gate
from core import llm_health
from core.claude_client import LLMUnavailable, ask_claude
from core.client_resolve import client_find  # noqa: F401  # client_find via mock.patch
from core.duration import format_duration, parse_duration_minutes
from core.error_log import log_error
from core.llm_json import parse_llm_json
from core.shared_handlers import get_user_tz
from core.location import resolve_offset as _resolve_offset
from core.utils import cancel_button, react
from arcana.handlers import practice_undo

logger = logging.getLogger("arcana.work_preview")


async def get_effective_tz(uid: int, text: str) -> tuple:
    """tz для разбора ЭТОГО текста — явная зона/город в сообщении побеждает
    сохранённый tz_{uid}, без записи в память (перелёты, #26x). Фоллбэк идёт
    через модульный `get_user_tz` (не `core.location` напрямую) — тесты
    мокают именно `work_preview.get_user_tz`."""
    override, city = _resolve_offset(text or "")
    if override is not None:
        return override, (city or f"UTC{override:+d}")
    stored = await get_user_tz(uid)
    return stored, f"UTC{stored:+d}"

router = Router()

_PRIORITY_EMOJI = {"Срочно": "🔴", "Важно": "🟡", "Можно потом": "⚪"}

# ── SQLite pending store ──────────────────────────────────────────────────────
from core.data_paths import data_db_path as _data_db_path  # volume /app/data, не корень
_PENDING_DB = _data_db_path("pending_works.db")
_PENDING_TTL = 1800  # 30 минут — как в Nexus


def _pdb() -> _sqlite3.Connection:
    con = _sqlite3.connect(_PENDING_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS pending "
        "(uid INTEGER PRIMARY KEY, slug TEXT, data TEXT, ts REAL)"
    )
    con.commit()
    return con


def _make_slug(uid: int) -> str:
    raw = f"{uid}-{_time.time()}".encode()
    return hashlib.sha1(raw).hexdigest()[:16]


def _pending_set(uid: int, slug: str, data: dict) -> None:
    with _pdb() as con:
        con.execute(
            "INSERT OR REPLACE INTO pending (uid, slug, data, ts) VALUES (?,?,?,?)",
            (uid, slug, json.dumps(data, ensure_ascii=False), _time.time()),
        )


def _pending_get(uid: int) -> Optional[dict]:
    with _pdb() as con:
        row = con.execute(
            "SELECT slug, data, ts FROM pending WHERE uid=?", (uid,)
        ).fetchone()
    if not row:
        return None
    if _time.time() - row[2] > _PENDING_TTL:
        _pending_del(uid)
        return None
    data = json.loads(row[1])
    data["_slug"] = row[0]
    return data


def _pending_get_by_slug(slug: str) -> Optional[tuple]:
    """Вернуть (uid, data) или None."""
    with _pdb() as con:
        row = con.execute(
            "SELECT uid, data, ts FROM pending WHERE slug=?", (slug,)
        ).fetchone()
    if not row:
        return None
    if _time.time() - row[2] > _PENDING_TTL:
        with _pdb() as con:
            con.execute("DELETE FROM pending WHERE slug=?", (slug,))
        return None
    return row[0], json.loads(row[1])


def _pending_del(uid: int) -> None:
    with _pdb() as con:
        con.execute("DELETE FROM pending WHERE uid=?", (uid,))


def has_pending(uid: int) -> bool:
    return _pending_get(uid) is not None


def drop_pending(uid: int) -> None:
    _pending_del(uid)


# ── Эвристики «уточнение vs новое сообщение» ─────────────────────────────────

_DEADLINE_PATTERNS = _re.compile(
    r"\b("
    r"завтра|послезавтра|сегодня|вчера|на\s+неделе|без\s+срока|"
    r"через\s+\d+\s*(мин\w*|час\w*|ден\w*|дн\w*|недел\w*|месяц\w*)|"
    r"через\s+(полчаса|час)|за\s+(час|день|неделю)|"
    r"в\s+(понедельник|вторник|сред\w*|четверг|пятниц\w*|суббот\w*|"
    r"воскресень\w*|пн|вт|ср|чт|пт|сб|вс)\b|"
    r"\d{1,2}[:.]\d{2}|\bв\s+\d{1,2}\b|"
    r"\b\d{1,2}\s+(январ|феврал|март|апрел|ма[йя]|июн|июл|август|"
    r"сентябр|октябр|ноябр|декабр)\w*|"
    r"\d{4}-\d{2}-\d{2}|"
    r"утром|вечером|днём|ночью|после\s+обеда|до\s+обеда|"
    r"дедлайн|напомни|напомнить|без\s+напомин\w*|без\s+срока|без\s+дедлайн\w*"
    r")\b",
    _re.IGNORECASE,
)

_NEW_INTENT_PATTERNS = _re.compile(
    r"^\s*(сделать|сделай|сделала|сделай-ка|"
    r"создать|создай|добавь|добавить|"
    r"купить|купи|закупить|закажи|заказать|"
    r"позвонить|позвони|написать|напиши|отправить|отправь|"
    r"забрать|забери|починить|почини|"
    r"провести|провела|разложить|разложила|"
    r"клиент\w*|расклад\w*|ритуал\w*|сеанс\w*|"
    r"запис\w+|удали|удалить)\b",
    _re.IGNORECASE,
)


def looks_like_deadline_clarification(text: str) -> bool:
    """Текст похож на уточнение даты/времени для существующего pending."""
    return bool(_DEADLINE_PATTERNS.search(text or ""))


_QUESTION_RE = _re.compile(
    r"^\s*(что|чего|какие|какой|какая|какое|сколько|когда|покажи|показать|выведи|есть\s+ли)\b|\?\s*$",
    _re.IGNORECASE,
)


def looks_like_question(text: str) -> bool:
    return bool(_QUESTION_RE.search(text or ""))


def looks_like_new_intent(text: str) -> bool:
    """Текст начинается как новое сообщение (новая задача/команда)."""
    return bool(_NEW_INTENT_PATTERNS.match(text or ""))


# ── Превью ────────────────────────────────────────────────────────────────────

def _format_preview(data: dict) -> str:
    title = data.get("title") or "Работа"
    category = data.get("category") or "—"
    priority = data.get("priority") or "Можно потом"
    pemoji = _PRIORITY_EMOJI.get(priority, "⚪")
    deadline = data.get("deadline")
    reminder = data.get("reminder")
    work_type = data.get("work_type") or "🌟 Личная"
    client_name = data.get("client_name")
    notes = data.get("notes")

    deadline_disp = (deadline or "не указан").replace("T", " ")
    reminder_disp = (reminder or "нет").replace("T", " ")
    repeat = data.get("repeat") or "Нет"
    is_recurring = repeat and repeat != "Нет"

    lines = [
        f"🔮 <b>{title}</b>",
        f"🏷 {category} · {pemoji} {priority}",
    ]
    if is_recurring:
        rt = data.get("repeat_time")
        dow = data.get("day_of_week")
        rep_bits = [repeat]
        if dow:
            rep_bits.append(dow)
        if rt:
            rep_bits.append(f"в {rt}")
        lines.append(f"🔄 Повтор: {' '.join(rep_bits)}")
    else:
        lines.append(f"📅 Дедлайн: {deadline_disp}")
        if data.get("duration_min"):
            lines.append(f"⏱ Длительность: {format_duration(data['duration_min'])}")
    lines.append(f"🔔 Напоминание: {reminder_disp}")
    lines.append(f"👥 {work_type}" + (f" · {client_name}" if client_name else ""))
    if notes:
        lines.append(f"📝 {notes}")

    # Спрашиваем уточнение ТОЛЬКО для одноразовой работы без дедлайна.
    # Повторяющуюся не дёргаем — repeat_time/дефолт 09:00 подставится сам.
    if not deadline and not is_recurring:
        lines.append("")
        lines.append("❓ Уточни:")
        lines.append("— Когда сделать? («завтра», «1 июня», «через 2 дня»)")
        lines.append("")
        lines.append("<i>Или нажми «Сохранить» как есть</i>")

    return "\n".join(lines)


def _kb(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Сохранить", callback_data=f"work_save:{slug}"),
        cancel_button("❌ Отмена", f"work_cancel:{slug}"),
    ]])


# ── Парсеры ───────────────────────────────────────────────────────────────────

_LLM_HEAD_CHARS = 400      # сколько символов ввода видит парсер
_PARSE_MAX_TOKENS = 600    # запас под JSON
_LONG_FALLBACK_MIN = 300   # длиннее — при битом JSON не переспрашиваем


def _split_head_tail(text: str, limit: int = _LLM_HEAD_CHARS) -> tuple:
    """Разрезать ввод на «голову» (≤limit, для LLM) и хвост (в notes) по границе
    слова/строки, чтобы не рвать слова и время (19:4|5). Если подходящей
    границы нет в правой половине окна — режем жёстко по limit."""
    if len(text) <= limit:
        return text, ""
    cut = max(text.rfind("\n", 0, limit), text.rfind(" ", 0, limit))
    if cut < limit // 2:
        cut = limit
    return text[:cut].rstrip(), text[cut:].strip()


def _fallback_long_work(text: str, tz_offset: int = 3) -> dict:
    """Детерминированный разбор длинного ввода, когда LLM-JSON сломан:
    title = первая строка (≤80), notes = весь текст, category по ключевому слову,
    deadline — общим детерминированным парсером Nexus/Arcana (core.date_extract)
    по «голове» текста (≤400 симв.), чтобы дата из тела молитвы/шагов не мешала."""
    from arcana.handlers.works import WORK_CATEGORY_MAP
    from core.date_extract import extract_wall_datetime

    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), text.strip())
    low = first.lower()
    category = next((v for k, v in WORK_CATEGORY_MAP.items() if k in low), None)
    return {
        "title": first[:80],
        "category": category,
        "priority": "Можно потом",
        "work_type": "🌟 Личная",
        "client_name": None,
        "deadline": extract_wall_datetime(text[:_LLM_HEAD_CHARS], tz_offset),
        "reminder": None,
        "repeat": "Нет",
        "repeat_time": None,
        "day_of_week": None,
        "notes": text.strip(),
    }


async def _parse_work_text(text: str, tz_offset: int) -> dict:
    """Первичный парсинг через Haiku — короткая структура, Sonnet излишне.

    Промпт усилен few-shot примерами, чтобы Haiku стабильно отдавал JSON
    с правильными deadline-форматами и client_name.
    """
    from arcana.handlers.works import (
        PARSE_WORK_SYSTEM,
        WORK_CATEGORY_MAP,
        WORK_PRIORITY_MAP,
    )

    tz = timezone(timedelta(hours=tz_offset))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M")
    system = PARSE_WORK_SYSTEM + f"\n\nСейчас: {now_str} (UTC+{tz_offset})"
    # В LLM уходит только «голова» (название/дата/клиент); хвост кодом → notes.
    head, tail = _split_head_tail(text)
    usage: dict = {}
    raw = await ask_claude(
        head, system=system, max_tokens=_PARSE_MAX_TOKENS,
        role="parse",
        temperature=0,
        usage_out=usage,
        strict=True,   # сбой API → LLMUnavailable, не пустой ответ (→ не «partial»/fallback)
    )
    # ask_claude отдаёт только текст (без stop_reason): output_tokens >= лимита ≡ max_tokens.
    if usage.get("output_tokens", 0) >= _PARSE_MAX_TOKENS:
        logger.warning(
            "work parse hit max_tokens (%s): ответ обрезан, len(text)=%s",
            _PARSE_MAX_TOKENS, len(text),
        )
    data = parse_llm_json(raw, label="work_parse")

    title = data.get("title") or "Работа"
    deadline_raw = data.get("deadline") or None
    priority_raw = (data.get("priority") or "можно потом").lower()
    category_raw = (data.get("category") or "").lower()
    client_name = data.get("client_name") or None
    type_raw = (data.get("type") or "личная").lower()
    notes = data.get("notes") or None
    if tail:
        notes = f"{notes}\n{tail}" if notes else tail

    priority = WORK_PRIORITY_MAP.get(priority_raw, "Можно потом")
    category = WORK_CATEGORY_MAP.get(category_raw) if category_raw else None
    work_type = "🤝 Клиентская" if client_name or "клиент" in type_raw else "🌟 Личная"

    _REPEATS = {"нет", "ежедневно", "еженедельно", "ежемесячно"}
    repeat_raw = (data.get("repeat") or "Нет").strip().capitalize()
    repeat = repeat_raw if repeat_raw.lower() in _REPEATS else "Нет"
    repeat_time = data.get("repeat_time") or None
    day_of_week = data.get("day_of_week") or None
    # Длительность дела («на 2 часа», «с 14 до 17») — тем же детерминированным regexp, что у Задач Nexus
    # (core/duration.py). Задана пользователем → пишется с duration_source='user' и сдвигает пинг дедлайна.
    duration_min = parse_duration_minutes(data["duration"]) if data.get("duration") else None

    deadline = None
    if deadline_raw and repeat == "Нет":
        deadline = deadline_raw.replace(" ", "T") if " " in deadline_raw else deadline_raw

    return {
        "title": title,
        "category": category,
        "priority": priority,
        "work_type": work_type,
        "client_name": client_name,
        "deadline": deadline,
        "reminder": None,
        "repeat": repeat,
        "repeat_time": repeat_time,
        "day_of_week": day_of_week,
        "notes": notes,
        "duration_min": duration_min,
    }


async def _parse_clarification(text: str, tz_offset: int) -> dict:
    """Уточнение: парсим дедлайн/напоминание через Haiku (дёшево)."""
    tz = timezone(timedelta(hours=tz_offset))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M")
    is_night = datetime.now(tz).hour < 5
    night_note = (
        "ВАЖНО: сейчас ночь (до 05:00) — 'завтра' = СЕГОДНЯ (тот же календарный день)!"
        if is_night else ""
    )
    system = (
        "Пользователь уточняет когда сделать работу и/или когда напомнить.\n"
        "Верни ТОЛЬКО JSON без markdown:\n"
        '{"deadline": "YYYY-MM-DD или YYYY-MM-DDTHH:MM или null", '
        '"reminder": "YYYY-MM-DDTHH:MM или null"}\n\n'
        "Правила:\n"
        "- 'завтра' / 'в пятницу' / 'через 2 дня' → deadline\n"
        "- 'в 10:00' / 'за час' / 'завтра в 15' → reminder\n"
        "- 'дедлайн X' → deadline=X\n"
        "- 'напомни X' → reminder=X\n"
        f"{night_note}\n\nСейчас: {now_str} (UTC+{tz_offset})"
    )
    raw = await ask_claude(
        text, system=system, max_tokens=120,
        role="parse",
        temperature=0,
    )
    parsed = parse_llm_json(raw, label="work_clarification")
    out = {}
    dl = parsed.get("deadline")
    rm = parsed.get("reminder")
    if dl:
        out["deadline"] = dl.replace(" ", "T") if " " in dl else dl
    if rm:
        out["reminder"] = rm.replace(" ", "T") if " " in rm else rm
    return out


def _auto_reminder(deadline: str, tz_offset: Optional[int] = None) -> str:
    """Дефолтное напоминание = дедлайн - 1 день (паттерн Nexus).

    С ``tz_offset``: если это время уже прошло, возвращает "" — как Nexus
    ``_default_reminder`` (→ None). Иначе периодический re-arm (#210) через минуту
    прислал бы ложное «⏰ Пропущено», а дедлайн-пинг (#69) не поставился бы."""
    iso = deadline if "T" in deadline else f"{deadline}T09:00"
    try:
        dt = datetime.strptime(iso[:16], "%Y-%m-%dT%H:%M")
    except Exception:
        return iso
    rem = dt - timedelta(days=1)
    if tz_offset is not None and rem.replace(tzinfo=timezone(timedelta(hours=tz_offset))) <= datetime.now(timezone.utc):
        return ""
    return rem.strftime("%Y-%m-%dT%H:%M")


def _first_recurring_reminder(repeat_time: Optional[str], tz_offset: int) -> str:
    """Первое future-напоминание повторяющейся Работы из «Времени повтора».

    repeat_time — 'HH:MM' или 'HH:MM|every_Nd'; None → 09:00. Если время
    сегодня уже прошло — переносим на завтра. Паритет с nexus
    _handle_recurring_task_reset (ветка «reminder не был проставлен»).
    """
    from core.recurrence import parse_repeat_time
    canon_time, _ivl = parse_repeat_time(repeat_time or "")
    try:
        h, m = map(int, canon_time.split(":"))
    except Exception:
        h, m = 9, 0
    tz = timezone(timedelta(hours=tz_offset))
    now_local = datetime.now(tz)
    fr = now_local.replace(hour=h, minute=m, second=0, microsecond=0)
    if fr <= now_local:
        fr = fr + timedelta(days=1)
    return fr.strftime("%Y-%m-%dT%H:%M")


# ── Partial pending (нет деталей — ждём дополнения) ─────────────────────────

async def _save_partial_pending(
    message: Message, text: str, user_id: str = "", parsed: dict = None
) -> None:
    """Сохраняем фрагмент как pending типа 'partial', шлём вопрос-уточнение.
    Следующее сообщение от Кай сольётся с фрагментом и пойдёт в обычный
    parse_work_text. В ⚠️ Ошибки НЕ пишем."""
    uid = message.from_user.id
    slug = _make_slug(uid)
    data = {
        "_partial": True,
        "fragment": text,
        "title": (parsed or {}).get("title") or "",
        "category": (parsed or {}).get("category"),
        "priority": (parsed or {}).get("priority") or "Можно потом",
        "work_type": (parsed or {}).get("work_type") or "🌟 Личная",
        "client_name": (parsed or {}).get("client_name"),
        "client_id": None,
        "deadline": (parsed or {}).get("deadline"),
        "reminder": None,
        "repeat": (parsed or {}).get("repeat") or "Нет",
        "repeat_time": (parsed or {}).get("repeat_time"),
        "day_of_week": (parsed or {}).get("day_of_week"),
        "notes": (parsed or {}).get("notes"),
        "user_id": user_id,
        "msg_id": None,
        "chat_id": message.chat.id,
    }
    _pending_set(uid, slug, data)
    await message.answer(
        "❓ Что за работа? Опиши коротко:\n"
        "• категория (расклад / ритуал / соцсети / расходники)\n"
        "• для кого (если клиент)\n\n"
        "<i>Или /cancel чтобы отменить</i>"
    )


# ── Главные хендлеры ──────────────────────────────────────────────────────────

async def handle_add_work_preview(
    message: Message, text: str, user_id: str = ""
) -> None:
    """Создать pending + показать превью. НЕ пишет в Notion."""
    try:
        uid = message.from_user.id
        tz_offset, _tz_label = await get_effective_tz(uid, text)

        try:
            data = await _parse_work_text(text, tz_offset)
        except LLMUnavailable:
            # LLM недоступен: ничего не создаём и не копим partial-pending из мусора.
            await message.answer(llm_health.UNAVAILABLE_REPLY)
            llm_health.mark_notified()
            return
        except json.JSONDecodeError:
            if len(text) > _LONG_FALLBACK_MIN:
                # Длинный детальный ввод — не «короткий/неоднозначный»: не переспрашиваем.
                logger.warning(
                    "work parse: битый JSON на длинном вводе (%s симв.) — fallback", len(text)
                )
                data = _fallback_long_work(text, tz_offset)
            else:
                # Короткий/неоднозначный ввод без структуры — сохраняем фрагмент
                # как pending и просим Кай дописать детали. В ⚠️ Ошибки НЕ пишем,
                # это нормальный пользовательский кейс, не сбой.
                await _save_partial_pending(message, text, user_id)
                return
        # Парсер вернул JSON, но без сути (дефолтный title + нет категории/клиента/дедлайна)
        # — фрагментарный ввод, просим уточнить.
        is_partial = (
            (data.get("title") or "").strip() in ("", "Работа")
            and not data.get("category")
            and not data.get("client_name")
            and not data.get("deadline")
            and (data.get("repeat") or "Нет") == "Нет"
        )
        if is_partial:
            await _save_partial_pending(message, text, user_id, parsed=data)
            return

        # Резолвим клиента: find_or_create. Если клиента нет в БД — создаём
        # как 🤝 Платный + анонсируем «🆕 Создала клиента ...».
        client_id = None
        if data.get("client_name"):
            try:
                from core.client_resolve import resolve_or_create
                client_id = await resolve_or_create(
                    message, data["client_name"],
                    user_id=user_id,
                )
            except Exception as e:
                logger.warning("resolve_or_create failed: %s", e)
        data["client_id"] = client_id
        data["user_id"] = user_id

        slug = _make_slug(uid)
        text_content = _format_preview(data)
        msg = await message.answer(
            text_content, parse_mode="HTML", reply_markup=_kb(slug)
        )
        data["msg_id"] = msg.message_id
        data["chat_id"] = msg.chat.id
        _pending_set(uid, slug, data)

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_add_work_preview error: %s", trace)
        await log_error(
            (message.text or "")[:200], "processing_error",
            traceback=trace, bot_label="🌒 Arcana", error_code="–",
        )
        await message.answer("❌ что-то сломалось · пусть Кай правит код")


async def handle_work_clarification(message: Message, confirmed: bool = False) -> bool:
    """Если у юзера активен pending — парсим уточнение, обновляем превью.
    Возвращает True если обработано. ``confirmed`` — пользователь уже нажала «это уточнение»."""
    uid = message.from_user.id
    pending = _pending_get(uid)
    if not pending:
        return False

    text = (message.text or "").strip()
    if not text:
        return False

    # Partial pending: склеиваем фрагмент с новым текстом и парсим заново.
    if pending.get("_partial"):
        combined = f"{pending.get('fragment', '')} {text}".strip()
        drop_pending(uid)
        await handle_add_work_preview(
            message, combined, pending.get("user_id") or "",
        )
        return True

    # Вопрос («что у меня сегодня») — не уточнение, хоть в нём и есть дата: превью остаётся, отвечает роутер (#361).
    if not confirmed and looks_like_question(text):
        return False

    is_deadline = confirmed or looks_like_deadline_clarification(text)
    is_new = not confirmed and looks_like_new_intent(text)

    # Однозначно новое сообщение → дропаем pending, отдаём классификатору
    if is_new and not is_deadline:
        logger.info("work_pending dropped: new intent text=%r", text[:60])
        drop_pending(uid)
        return False

    # Ни то, ни другое — или сразу оба («сделать расклад клиенту завтра») → переспросить
    if is_deadline == is_new:
        from arcana.handlers.intent_resolve import ask_clarify_or_new
        await ask_clarify_or_new(
            message, text, pending.get("title") or "Работа",
        )
        return True

    tz_offset, _tz_label = await get_effective_tz(uid, text)
    try:
        upd = await _parse_clarification(text, tz_offset)
    except Exception as e:
        logger.warning("parse_clarification failed: %s", e)
        upd = {}

    if not upd.get("deadline") and not upd.get("reminder"):
        await react(message, "🤔")
        await message.answer(
            "🤔 Не поняла уточнение. Примеры: завтра, через 2 дня, в 10:00"
        )
        return True

    if upd.get("deadline"):
        pending["deadline"] = upd["deadline"]
    if upd.get("reminder"):
        pending["reminder"] = upd["reminder"]

    slug = pending.pop("_slug")
    _pending_set(uid, slug, pending)

    text_content = _format_preview(pending)
    msg_id = pending.get("msg_id")
    try:
        await message.bot.edit_message_text(
            chat_id=pending.get("chat_id") or message.chat.id,
            message_id=msg_id,
            text=text_content,
            parse_mode="HTML",
            reply_markup=_kb(slug),
        )
    except Exception:
        new_msg = await message.answer(
            text_content, parse_mode="HTML", reply_markup=_kb(slug)
        )
        pending["msg_id"] = new_msg.message_id
        pending["chat_id"] = new_msg.chat.id
        _pending_set(uid, slug, pending)

    await react(message, "⚡")
    return True


# ── Callbacks ─────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("work_save:"))
async def cb_work_save(call: CallbackQuery) -> None:
    slug = call.data.split(":", 1)[1]
    found = _pending_get_by_slug(slug)
    if not found:
        await call.answer("⏰ Превью устарело", show_alert=True)
        try:
            await call.message.edit_reply_markup()
        except Exception:
            pass
        return
    uid, data = found
    if uid != call.from_user.id:
        await call.answer("Не твой превью.", show_alert=True)
        return

    tz_offset = await get_user_tz(uid)

    try:
        from core.date_extract import wall_to_aware
        deadline_str = data.get("deadline") or ""
        # Соглашение Nexus (#267): локальное настенное + пояс юзера → aware,
        # в PG лежит настоящий UTC (раньше локальное клеилось как UTC).
        deadline_dt = wall_to_aware(deadline_str, int(tz_offset)) if deadline_str else None
        repeat = data.get("repeat") or "Нет"
        added = await works_gate.add(
            reminder=wall_to_aware(data["reminder"][:16], int(tz_offset)) if data.get("reminder") else None,
            title=data.get("title") or "Работа",
            priority=data.get("priority") or "Можно потом",
            deadline=deadline_dt,
            category=data.get("category"),
            client_id=data.get("client_id"),
            user_id=data.get("user_id") or "",
            repeat=repeat,
            repeat_time=data.get("repeat_time"),
            day_of_week=data.get("day_of_week"),
            notes=data.get("notes"),
            tz_offset=int(tz_offset),
            duration_min=data.get("duration_min"),
        )
        result, write_id = (added.work_id if added.ok else None), added.write_id
    except Exception as e:
        logger.error("works_repo.create failed: %s", e)
        result, write_id = None, 0

    if not result:
        await call.answer("⚠️ Ошибка сохранения работы", show_alert=True)
        return

    _pending_del(uid)

    if not write_id:                                    # the same work is there: nothing of it is touched
        await call.message.edit_text(f"ℹ️ <b>Такая работа уже есть</b>\n🔮 {data.get('title') or 'Работа'}",
                                     parse_mode="HTML")
        await call.answer("Уже есть")
        return

    # Reminder: указанное юзером ИЛИ (одноразовая) deadline - 1 день ИЛИ
    # (повторяющаяся) первый future-run из repeat_time / дефолт 09:00.
    reminder = data.get("reminder")
    if not reminder and repeat != "Нет":
        reminder = _first_recurring_reminder(data.get("repeat_time"), int(tz_offset))
    if not reminder and data.get("deadline"):
        reminder = _auto_reminder(data["deadline"], int(tz_offset))
    if reminder:
        try:
            import asyncio as _asyncio
            from datetime import datetime as _dt
            from arcana.bot import arcana_reminder_flow
            from arcana.repos.works_tables import works as t_works
            from core.db import get_engine
            from core.user_manager import get_tg_ids_for_user

            # #306: рассылаем во ВСЕ чаты владельца (Кай делит один user_id
            # между двумя tg_id, #202), а не только в тот, откуда создавалась
            # Работа — иначе напоминание уходит в "другой" аккаунт.
            recipients = await get_tg_ids_for_user(data.get("user_id") or "")
            await arcana_reminder_flow.schedule_reminder(
                chat_id=call.message.chat.id,
                title=data.get("title") or "Работа",
                reminder_dt=reminder,
                page_id=result,
                tz_offset=int(tz_offset),
                recipients=recipients or None,
            )

            def _set_reminder():
                from core.date_extract import wall_to_aware
                rd = wall_to_aware(reminder[:16], int(tz_offset))
                with get_engine().begin() as conn:
                    conn.execute(
                        t_works.update()
                        .where(t_works.c.id == int(result))
                        .values(reminder=rd)
                    )
            await _asyncio.to_thread(_set_reminder)
        except Exception as e:
            logger.warning("schedule reminder on save failed: %s", e)
    elif data.get("deadline"):
        # Напоминания нет (дедлайн скоро) → пинг в сам дедлайн, как Nexus (#69).
        try:
            from arcana.bot import arcana_reminder_flow
            from core.user_manager import get_tg_ids_for_user
            recipients = await get_tg_ids_for_user(data.get("user_id") or "")
            await arcana_reminder_flow.schedule_deadline_check(
                chat_id=call.message.chat.id,
                title=data.get("title") or "Работа",
                deadline_dt=data["deadline"],
                page_id=result,
                tz_offset=int(tz_offset),
                recipients=recipients or None,
            )
        except Exception as e:
            logger.warning("schedule deadline on save failed: %s", e)

    deadline_disp = (data.get("deadline") or "без даты").replace("T", " ")
    reminder_disp = (reminder or "нет").replace("T", " ")
    priority = data.get("priority") or "Можно потом"
    pemoji = _PRIORITY_EMOJI.get(priority, "⚪")
    category = data.get("category") or "—"
    title = data.get("title") or "Работа"
    work_type = data.get("work_type") or "🌟 Личная"
    client_name = data.get("client_name")
    notes = data.get("notes")

    if repeat != "Нет":
        _rt = data.get("repeat_time")
        _dow = data.get("day_of_week")
        _bits = [repeat] + ([_dow] if _dow else []) + ([f"в {_rt}"] if _rt else [])
        when_line = f"🔄 Повтор: {' '.join(_bits)}\n"
    else:
        when_line = f"📅 Дедлайн: {deadline_disp}\n"
        if data.get("duration_min"):
            when_line += f"⏱ Длительность: {format_duration(data['duration_min'])}\n"

    text_content = (
        f"⚡ <b>Работа создана!</b>\n"
        f"🔮 {title}\n"
        f"🏷 {category} · {pemoji} {priority}\n"
        f"{when_line}"
        f"🔔 Напоминание: {reminder_disp}\n"
        f"👥 {work_type}"
        + (f" · {client_name}" if client_name else "")
        + (f"\n📝 {notes}" if notes else "")
    )

    if category == "✨ Ритуал":
        text_content += (
            "\n\n<i>Когда сделаешь — напиши «провела ритуал …» с деталями.</i>"
        )
    elif category == "🃏 Расклад":
        text_content += (
            "\n\n<i>Когда разложишь — напиши «расклад: карты …».</i>"
        )

    # Inline-кнопки: предложить разбить на подзадачи (паритет с Nexus)
    save_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="📋 Подзадачи",
            callback_data=f"task_subtask_work_{result}",
        ),
        InlineKeyboardButton(text="👌 Ок", callback_data="work_ok"),
    ]])
    save_kb.inline_keyboard.append([practice_undo.button("work_undo", write_id)])

    try:
        await call.message.edit_text(
            text_content, parse_mode="HTML", reply_markup=save_kb,
        )
    except Exception:
        await call.message.answer(text_content, parse_mode="HTML", reply_markup=save_kb)

    # message_pages mapping для reply-обновлений
    try:
        from core.message_pages import save_message_page
        await save_message_page(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            page_id=result,
            page_type="work",
            bot="arcana",
        )
    except Exception:
        pass

    await call.answer("⚡ Работа создана")


@router.callback_query(F.data.startswith("work_undo:"))
async def cb_work_undo(query: CallbackQuery, user_id: str = "") -> None:
    await practice_undo.press(query, user_id, works_gate.undo)


@router.callback_query(F.data == "work_ok")
async def cb_work_ok(call: CallbackQuery) -> None:
    """«👌 Ок» — убрать клавиатуру под «Работа создана»."""
    try:
        await call.message.edit_reply_markup()
    except Exception:
        pass
    await call.answer()


@router.callback_query(F.data.startswith("work_cancel:"))
async def cb_work_cancel(call: CallbackQuery) -> None:
    slug = call.data.split(":", 1)[1]
    found = _pending_get_by_slug(slug)
    if found:
        uid, _ = found
        if uid != call.from_user.id:
            await call.answer("Не твой превью.", show_alert=True)
            return
        _pending_del(uid)
    try:
        await call.message.edit_text("❌ Отменено", reply_markup=None)
    except Exception:
        pass
    await call.answer("😈")
    await react(call, "😈")
