"""core/reply_update.py — парсеры reply-дополнений и обновление записей в PG.

Когда юзер делает reply на сообщение бота, мы достаём page_id (PG id) из
message_pages и применяем правки через per-domain PG-репозитории
(`set_props`). Парсер для каждого типа свой — возвращает набор
полей-обновлений (Haiku). Notion больше не используется (#156).
"""
from __future__ import annotations

import json
import logging
import re
from html import escape
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from core.claude_client import ask_claude

logger = logging.getLogger("core.reply_update")

_DOW_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


def _date_context(tz_offset: int) -> str:
    """'Сегодня: ...' + ближайшие даты дней недели — без этого Haiku не может
    посчитать 'перенеси на среду' в конкретную ISO-дату (#reply-broken)."""
    now = datetime.now(timezone(timedelta(hours=tz_offset)))
    today = now.date()
    lines = [f"Сегодня: {today.isoformat()}, {_DOW_RU[now.weekday()]}."]
    for i, name in enumerate(_DOW_RU):
        days_ahead = (i - now.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        lines.append(f"  {name} → {(today + timedelta(days=days_ahead)).isoformat()}")
    return "\n".join(lines)


# ────────────────────────── Промпты парсинга по типу ─────────────────────────

_RITUAL_REPLY_SYSTEM = (
    "Ты парсишь дополнение к уже записанному ритуалу. Извлеки ТОЛЬКО то, "
    "что явно упомянуто в тексте. Ответь JSON без markdown:\n"
    '{"forces": "силы или null", '
    '"structure": "последовательность/структура или null", '
    '"consumables": "расходники или null", '
    '"offerings": "подношения или null", '
    '"place": "место проведения в именительном падеже (дом, лес, кладбище, перекрёсток, церковь, водоём, поле, другое) или null", '
    '"notes": "заметки или null", '
    '"duration_min": число или null}\n'
    "Если поле не упоминается — ставь null. Не додумывай."
)

_SESSION_REPLY_SYSTEM = (
    "Ты парсишь дополнение к уже записанному раскладу таро. Извлеки ТОЛЬКО то, "
    "что явно упомянуто. Ответь JSON без markdown:\n"
    '{"client_name": "имя клиента если расклад привязывают к нему или null", '
    '"question": "новый/уточнённый вопрос или null", '
    '"area": "Отношения|Финансы|Работа|Здоровье|Род|Общая ситуация или null", '
    '"category": "сфера жизни|родовой узел|магические воздействия|диагностика перед ритуалом|диагностика способностей или null", '
    '"notes": "заметки или null"}\n\n'
    "Примеры client_name:\n"
    "- 'это для Нюши' → client_name: 'Нюша'\n"
    "- 'расклад Олегу' → client_name: 'Олег'\n"
    "- 'привязать к Ане' → client_name: 'Аня'\n"
    "- 'сделал личный' → client_name: null (это не имя)\n\n"
    "Примеры category:\n"
    "- 'сфера', 'жизненная сфера' → 'сфера жизни'\n"
    "- 'родовой', 'род' → 'родовой узел'\n"
    "- 'магия', 'воздействия', 'порча' → 'магические воздействия'\n"
    "- 'перед ритуалом', 'диаг ритуал' → 'диагностика перед ритуалом'\n"
    "- 'способности', 'диаг способ' → 'диагностика способностей'\n"
    "Если поле не упоминается — null."
)

def _work_reply_system(tz_offset: int = 3) -> str:
    return (
        "Ты парсишь дополнение к записанной работе/задаче. Ответь JSON без markdown:\n"
        '{"category": "расклад|ритуал|соцсети|расходники|обучение|прочее или null", '
        '"deadline": "YYYY-MM-DD HH:MM или null", '
        '"priority": "срочно|важно|можно потом или null", '
        '"notes": "заметки или null"}\n'
        "Если поле не упомянуто — null.\n\n"
        + _date_context(tz_offset)
        + "\nСлова 'перенеси на X' / 'дедлайн X' → deadline = ISO-дата дня недели X "
        "из таблицы выше (без времени, если время не названо)."
    )


def _task_reply_system(tz_offset: int = 3) -> str:
    return (
        "Ты парсишь дополнение к записанной задаче Nexus. Ответь JSON без markdown:\n"
        '{"deadline": "YYYY-MM-DD HH:MM или null", '
        '"reminder": "YYYY-MM-DD HH:MM или null", '
        '"category": "строка или null", '
        '"priority": "срочно|важно|можно потом или null", '
        '"note": "текст свободной заметки к задаче или null"}\n'
        "Если поле не упомянуто — null.\n"
        "'добавь заметку X' / 'заметка: X' / 'примечание X' → note='X' "
        "(сохраняем как есть, вместе с суммами и деталями торга).\n"
        "Можно вернуть НЕСКОЛЬКО полей сразу (напр. и priority, и deadline).\n\n"
        + _date_context(tz_offset)
        + "\nСлова 'перенеси на X' / 'дедлайн X' / 'перенос на X' → deadline = ISO-дата "
        "дня недели X из таблицы выше (без времени, если время не названо).\n"
        "КРИТИЧНО: слова 'напомни X' / 'напоминание X' / 'напоминалка X' / 'напоминай X' "
        "→ ЭТО reminder, НЕ deadline! Дата/время после этих слов идёт ТОЛЬКО в reminder, "
        "deadline остаётся null (если только дедлайн не назван отдельно в том же тексте).\n"
        "Примеры:\n"
        "  'перенеси на среду' → deadline='<дата среды из таблицы>', reminder=null\n"
        "  'перенеси на пятницу в 18' → deadline='<дата пятницы> 18:00', reminder=null\n"
        "  'напоминание завтра в 11' → reminder='<завтрашняя дата> 11:00', deadline=null\n"
        "  'напомни в среду в 10' → reminder='<дата среды из таблицы> 10:00', deadline=null"
    )


_CLIENT_REPLY_SYSTEM = (
    "Ты парсишь reply Кай на сообщение бота про клиента. Ответь JSON без markdown:\n"
    '{"contact": "контакт или null", '
    '"request": "запрос/тема или null", '
    '"notes": "заметки или null", '
    '"new_type": "Платный" | "Бесплатный" | "Self" | null, '
    '"new_name": "новое имя или null"}\n\n'
    "Правила:\n"
    "- '🤝', 'платный', 'платной', 'в платный', 'paid' → new_type='Платный'\n"
    "- '🎁', 'бесплатно', 'бесплатной/бесплатным', 'в подарок', 'без оплаты', 'free' → new_type='Бесплатный'\n"
    "- '🌟', 'self', 'это я', 'себе/себя/моё', 'личный', \"she's a self\" → new_type='Self'\n"
    "- 'переименуй в X', 'имя X', 'назови X' → new_name='X'\n"
    "- 'добавь заметку Y', 'заметка: Y' → notes='Y'\n"
    "Если поле не упомянуто — null."
)

# #188: reply на плашку 🧠 Памяти («🧠 Запомнил [кат]: факт») раньше падал в
# общий classify() и не понимался (page_type "memory" не был зарегистрирован
# в message_pages вообще). move_to_notes — отдельный флаг, не field-апдейт:
# вызывающая сторона (nexus/handlers/reply_update.py) обрабатывает его ДО
# apply_updates, потому что перенос в 📝 Заметки — это архивация факта +
# создание note в другом PG-репозитории (NotesRepo, Nexus-специфичный), а не
# простая правка колонки.
def _memory_reply_system(tz_offset: int = 3) -> str:  # tz_offset unused, matches dynamic-system signature
    from core.memory import CATEGORIES
    cats = " / ".join(CATEGORIES)
    return (
        "Ты обрабатываешь reply на уже сохранённый факт в 🧠 Память бота. "
        "Ответь ТОЛЬКО JSON без markdown:\n"
        '{"move_to_notes": true/false, '
        '"fact": "исправленный/уточнённый текст факта или null", '
        '"category": "новая категория или null"}\n\n'
        "move_to_notes=true — ТОЛЬКО если явно просят перенести эту запись в "
        "заметки («это в заметки», «перенеси в заметки», «это не факт, а "
        "заметка/идея»).\n"
        "fact — ТОЛЬКО если пользователь исправляет/уточняет текст самого "
        "факта (не перенос в другой раздел).\n"
        f"category — ТОЛЬКО если явно просят сменить категорию, ИЗ списка: {cats}\n"
        "Если ничего из вышеперечисленного не подходит — "
        "move_to_notes=false, fact=null, category=null."
    )


# #192: reply на плашку «Добавлено в покупки» (nexus/handlers/lists.py,
# handle_list_buy) — по образцу #188 (_memory_reply_system выше). Плашка
# мапится (save_message_page) на ПОСЛЕДНИЙ созданный item; move_to_notes —
# такой же отдельный флаг, обрабатывается ДО apply_updates вызывающей
# стороной (nexus/handlers/reply_update.py), т.к. перенос в 📝 Заметки —
# архивация list-item + создание note в другом PG-репозитории, не
# field-апдейт этой строки.
# add_item — второе поле (изначально не было в скоупе #192): reply вида
# «и ещё соль» на подтверждение покупки раньше не понимался вообще (Haiku
# возвращал только move_to_notes=false, updates пустел, юзер видел «✏️ Не
# поняла что дополнить»), хотя это самый естественный ответ на плашку
# «Добавлено в покупки». Добавляет позицию в ТОТ ЖЕ список/категорию, что
# у оригинальной позиции (см. _apply_list) — не field-апдейт этой строки,
# а создание новой, поэтому обрабатывается через apply_updates как обычно
# (в отличие от move_to_notes, ему не нужен спец-путь в вызывающей стороне).
def _list_reply_system(tz_offset: int = 3) -> str:  # tz_offset unused, matches dynamic-system signature
    return (
        "Ты обрабатываешь reply на подтверждение добавленной позиции списка "
        "(покупка/чеклист). Ответь ТОЛЬКО JSON без markdown:\n"
        '{"move_to_notes": true/false, '
        '"add_item": "текст новой позиции для добавления в тот же список или null"}\n\n'
        "move_to_notes=true — ТОЛЬКО если явно просят перенести эту позицию в "
        "заметки («отправь в заметки», «это в заметки», «перенеси в заметки», "
        "«это не покупка, а заметка/идея»).\n"
        "add_item — ТОЛЬКО если явно называют ЕЩЁ ОДНУ позицию, которую нужно "
        "добавить в тот же список («и ещё соль», «добавь хлеб», «туда же "
        "молоко»). Это НЕ исправление уже добавленной позиции — исправления "
        "пока не поддерживаются, в этом случае add_item=null.\n"
        "Если ни то ни другое не подходит — move_to_notes=false, add_item=null."
    )


# #256: reply на подтверждение подзадач/чеклиста («📋 X — N подзадач:») раньше
# вообще не был зарегистрирован в message_pages — "добавь ещё пункты" падал
# в обычный classify() как новое сообщение, который на многострочный текст
# создавал отдельные новые задачи вместо того чтобы дописать в тот же чеклист
# (незаложенная логика, не просто баг: reply-дополнение для чеклиста-группы
# из НЕСКОЛЬКИХ пунктов не поддерживалось, в отличие от _list_reply_system,
# который умеет добавить только ОДНУ позицию к одиночной записи).
def _checklist_reply_system(tz_offset: int = 3) -> str:  # tz_offset unused, matches dynamic-system signature
    return (
        "Ты обрабатываешь reply на подтверждение созданного чеклиста/подзадач "
        "(«📋 Название — N подзадач:» или «📋 Название (N пунктов)»). "
        "Ответь ТОЛЬКО JSON без markdown:\n"
        '{"add_items": ["новый пункт 1", "новый пункт 2", ...] или []}\n\n'
        "add_items — пункты, которые явно просят добавить В ТОТ ЖЕ чеклист "
        "(«добавь ещё пункты», перечисление новых строк, «и ещё X, Y»). "
        "Каждая строка/перечисленный пункт — отдельный элемент массива. "
        "Если просьба неясна или это не про добавление пунктов — add_items=[]."
    )


_TYPE_TO_SYSTEM = {
    "ritual":  _RITUAL_REPLY_SYSTEM,
    "session": _SESSION_REPLY_SYSTEM,
    "client":  _CLIENT_REPLY_SYSTEM,
}

# task/work промпты зависят от "сегодня" (относительные даты типа "среда") —
# строятся динамически через _task_reply_system/_work_reply_system, а не
# берутся статически из _TYPE_TO_SYSTEM.
_TYPE_TO_DYNAMIC_SYSTEM = {
    "task": _task_reply_system,
    "work": _work_reply_system,
    "memory": _memory_reply_system,
    "list": _list_reply_system,
    "checklist": _checklist_reply_system,
}


# ────────────────────────── Маппинги полей Notion ────────────────────────────

_RITUAL_FIELDS = {
    "forces":       ("Силы",             "text"),
    "structure":    ("Структура",        "text"),
    "consumables":  ("Расходники",       "text"),
    "offerings":    ("Подношения/Откуп", "text"),
    "place":        ("Место",            "text"),
    "notes":        ("Заметки",          "text"),
    "duration_min": ("Время (мин)",      "number"),
}

_SESSION_FIELDS = {
    "question": ("Тема",      "title"),
    "area":     ("Область",   "multi_select"),
    "category": ("Категория", "category_code"),
    "notes":    ("Трактовка_append", "append_text"),
}

_WORK_FIELDS = {
    "category": ("Категория", "select"),
    "deadline": ("Дедлайн",   "date"),
    "priority": ("Приоритет", "select"),
}

_TASK_FIELDS = {
    "deadline": ("Дедлайн",     "date"),
    "reminder": ("Напоминание", "date"),
    "category": ("Категория",   "select"),
    "priority": ("Приоритет",   "select"),
    "note":     ("Заметка",     "append_text"),
}

_CLIENT_FIELDS = {
    "contact": ("Контакт_append", "append_text"),
    "request": ("Запрос_append",  "append_text"),
    "notes":   ("Заметки_append", "append_text"),
    "new_type": ("Тип клиента",   "client_type"),
    "new_name": ("Имя",           "title"),
}

_TYPE_TO_FIELDS = {
    "ritual":  _RITUAL_FIELDS,
    "session": _SESSION_FIELDS,
    "work":    _WORK_FIELDS,
    "task":    _TASK_FIELDS,
    "client":  _CLIENT_FIELDS,
}


_WORK_CATEGORY_MAP = {
    "расклад":    "🃏 Расклад",
    "ритуал":     "✨ Ритуал",
    "соцсети":    "📱 Соцсети",
    "расходники": "🛒 Расходники",
    "обучение":   "📚 Обучение",
    "прочее":     "🗂️ Прочее",
}

_PRIORITY_MAP = {
    "срочно":      "Срочно",
    "важно":       "Важно",
    "можно потом": "Можно потом",
}


# ────────────────────────── Основной API ─────────────────────────────────────


def _parse_json_safe(raw: str) -> Optional[dict]:
    try:
        clean = (
            raw.strip()
            .removeprefix("```json").removeprefix("```")
            .removesuffix("```").strip()
        )
        return json.loads(clean)
    except Exception:
        return None


def _coerce_date(val: str) -> str:
    """'YYYY-MM-DD HH:MM' → 'YYYY-MM-DDTHH:MM'."""
    if not val:
        return ""
    return val.replace(" ", "T") if " " in val else val


async def parse_reply(page_type: str, reply_text: str, tz_offset: int = 3) -> Dict[str, Any]:
    """Спарсить reply-текст для данного типа. Вернёт dict с ненулевыми полями."""
    dynamic = _TYPE_TO_DYNAMIC_SYSTEM.get(page_type)
    system = dynamic(tz_offset) if dynamic else _TYPE_TO_SYSTEM.get(page_type)
    if not system:
        return {}
    raw = await ask_claude(reply_text, system=system, max_tokens=300,
                           role="parse", temperature=0)
    data = _parse_json_safe(raw) or {}
    # Убрать null/пустые
    return {k: v for k, v in data.items() if v not in (None, "", [])}


_URL = re.compile(r"https?://\S+")
_PUT_LINK = re.compile(r"^(?:(?:и|а|вот|ещё|еще|добавь|допиши|запиши|сохрани|прикрепи|приложи|закинь|кинь|туда|сюда|к|в|на|эту|эта|этот|это|"
                       r"ссылк[уиа]|ссылочку|видео|задач[уие]|делу|дело|заметк[уие])\b[\s,.:!—-]*)*$", re.I)


def note_of_links(text: str) -> str:
    """«добавь в заметку эту ссылку <url>» или одна ссылка → что дописать в заметку, без модели. '' — в тексте есть что-то ещё."""
    links = _URL.findall(text)
    return "\n".join(links) if links and _PUT_LINK.match(_URL.sub(" ", text).strip()) else ""


_CLEAR_DATE = re.compile(r"^\s*(убери\s+(?:дату|срок)|сними\s+(?:дату|срок)|без\s+(?:даты|срока))\s*[.!]*\s*$", re.I)


def asks_to_clear_date(text: str) -> bool:
    """«убери дату» / «без даты» — a rule, no model call (#512). The whole reply, not a phrase inside a longer one."""
    return bool(_CLEAR_DATE.match(text or ""))


async def clear_dates(page_type: str, page_id: str, *, user_id: str = "", tg_id: int = 0,
                      chat_id: Optional[int] = None) -> str:
    """Drop the deadline and the reminder of a task or a work. → 'cleared' | 'repeating' | 'missing'."""
    if page_type == "task":
        from core.repos.pg_tasks_repo import PgTasksRepo
        repo = PgTasksRepo()
        item = await repo.retrieve_page(page_id, user_id)
        if not item:
            return "missing"
        if (item.repeat_time or "").strip() or item.repeat not in ("Нет", "", None):
            return "repeating"
        from core.deeds import move
        res = await move(page_id, user_id=user_id, tg_id=tg_id, chat_id=chat_id, deadline="")
        return "cleared" if res.ok else "missing"
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    item = await repo.find_by_id(page_id, user_id) if user_id else None
    if not item:
        return "missing"
    if (item.repeat or "Нет") != "Нет":
        return "repeating"
    return "cleared" if await repo.clear_dates(page_id, user_id) else "missing"


async def merge_task_when_updates(
    page_id: str, updates: Dict[str, Any], reply_text: str, tz_offset: int = 3, user_id: str = "") -> Dict[str, Any]:
    """Детерминированно пересобрать deadline/reminder ответа LLM.

    LLM не видит существующую задачу, поэтому «напоминание на 15 часов»
    превращалось в сегодня 15:00 (дата задачи терялась). Если в updates ровно
    одно из deadline/reminder и в reply_text есть дата и/или время — берём их
    из parse_when, а недостающее (дату или время) — из задачи (merge_when).
    Ничего не нашли / LLM поставила оба поля → updates без изменений.
    """
    from datetime import datetime, timedelta, timezone
    from core.date_extract import parse_when, merge_when

    keys = [k for k in ("deadline", "reminder") if updates.get(k)]
    if len(keys) != 1:
        return updates
    when = parse_when(reply_text, tz_offset, datetime.now(timezone(timedelta(hours=tz_offset))))
    if not (when["date"] or when["time"]):
        return updates
    try:
        from nexus.repos.tasks_repo import _repo as _tasks_repo
        from core.date_extract import dt_to_local_wall
        task = await _tasks_repo.retrieve_page(page_id, user_id)
    except Exception:
        return updates
    if not task:
        return updates

    def _wall(iso: str, all_day: bool = False) -> str:
        if not iso or not isinstance(iso, str):
            return ""
        if all_day:
            return iso[:10]
        try:
            dt = datetime.fromisoformat(iso)
        except (ValueError, TypeError):
            return ""
        return dt_to_local_wall(dt, tz_offset)

    old_rem = _wall(task.reminder)
    old_dl = _wall(task.deadline, bool(getattr(task, "deadline_all_day", False)))
    key = keys[0]
    existing = (old_rem, old_dl) if key == "reminder" else (old_dl,)
    merged = merge_when(when, *existing, default_time="10:00" if key == "reminder" else None)
    if not merged:
        return updates
    out = dict(updates)
    out[key] = merged.replace("T", " ")
    return out


NEW_CLIENT = "_new_client"      # in `applied`: a named client with no card, to be asked about


async def apply_updates(
    page_id: str,
    page_type: str,
    db_id: Optional[str],
    updates: Dict[str, Any],
    user_id: str = "",
    tz_offset: int = 3,
) -> Dict[str, Any]:
    """Применить reply-правки к записи через per-domain PG `set_props`.

    Диспатч по `page_type` (task/client/session/ritual/work). Notion не
    используется — каждый PG-репозиторий сам резолвит select/FK и сам
    дописывает append-поля (read-modify-write внутри `set_props`).
    `db_id` игнорируется (PG-репозитории не нуждаются в database_id).
    `tz_offset` нужен "task" (см. `_apply_task`) и "work" (см. `_apply_work`)
    — Haiku возвращает наивные локальные строки, а PG-запись без явного
    оффсета молча интерпретирует их как UTC (issue: reply "напоминание
    завтра в 11" / "перенеси на X" сохранялось со сдвигом на tz_offset
    часов).
    Возвращает dict {human_field_name: value} для подтверждения юзеру.
    """
    if not updates:
        return {}
    if page_type == "task":
        return await _apply_task(page_id, updates, user_id)
    if page_type == "client":
        return await _apply_client(page_id, updates, user_id)
    if page_type == "session":
        return await _apply_session(page_id, updates, user_id)
    if page_type == "ritual":
        return await _apply_ritual(page_id, updates, user_id)
    if page_type == "work":
        return await _apply_work(page_id, updates, tz_offset, user_id)
    if page_type == "memory":
        return await _apply_memory(page_id, updates, user_id)
    if page_type == "list":
        return await _apply_list(page_id, updates, user_id)
    if page_type == "checklist":
        return await _apply_checklist(page_id, updates, user_id)
    return {}


# ── inline prop-builders (Notion-format dict для PgTasksRepo.set_props) ────────

def _p_select(name: Any) -> Dict[str, Any]:
    return {"select": {"name": str(name)}}


def _p_date(iso: str) -> Dict[str, Any]:
    return {"date": {"start": iso}}


def _with_tz_suffix(iso: str, tz_offset: int) -> str:
    """Append '+HH:00' to a naive 'YYYY-MM-DDTHH:MM' string so PgTasksRepo's
    _parse_iso stores the correct instant instead of silently treating a
    naive datetime as UTC (mirrors nexus.handlers.tasks._date_with_tz — same
    fix, this module's own write path, to avoid a nexus.handlers import
    cycle). Date-only strings pass through unchanged."""
    if "T" in iso and "+" not in iso and "Z" not in iso:
        sign = "+" if tz_offset >= 0 else "-"
        iso = f"{iso}{sign}{abs(tz_offset):02d}:00"
    return iso


async def _apply_task(page_id: str, updates: Dict[str, Any], user_id: str = "") -> Dict[str, Any]:
    """✅ Задачи Nexus → `core.deeds.edit`; заметка дописывается, незнакомая категория или приоритет не пишутся."""
    from core import deeds
    what = {k: str(updates[k]) for k in ("category", "priority") if updates.get(k)}
    if updates.get("note"):
        what["note_add"] = str(updates["note"])
    applied: Dict[str, Any] = {}
    if not what:
        return applied
    res = await deeds.edit(page_id, user_id=user_id, **what)
    if not res.ok:
        applied[_REJECTED] = [{deeds.CLOSED: "Задача отменена, править нечего.",
                               deeds.NOT_FOUND: "🔍 Не нашёл задачу."}.get(res.outcome, "⚠️ Ошибка при обновлении.")]
        return applied
    for r in res.rejected:
        if r.what == "category":
            from core.classifier import _TASK_CATS
            _reject(applied, "категории", r.value, r.known or list(_TASK_CATS))
        else:
            _reject(applied, "приоритета", r.value, r.known)
    for key, name in (("category", "Категория"), ("priority", "Приоритет")):
        if key in res.values:
            applied[name] = res.values[key]
    if "note" in res.values:
        applied["Заметка"] = f"+ {res.values['note']}"
    return applied


async def _apply_client(page_id: str, updates: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """👥 Клиенты → PgClientsRepo.update_profile. contact/request/notes —
    append (read-modify-write на PG-колонке)."""
    from arcana.repos.pg_clients_repo import PgClientsRepo
    repo = PgClientsRepo()
    applied: Dict[str, Any] = {}
    kw: Dict[str, Any] = {}

    nt = updates.get("new_type")
    if nt:
        t = str(nt).strip().lower()
        if "self" in t or "🌟" in t:
            code = "self"
        elif "беспл" in t or "🎁" in t or "free" in t:
            code = "free"
        else:
            code = "paid"
        kw["type_code"] = code
        applied["Тип клиента"] = nt
        # Self-кеш клиента (core.client_resolve) мог измениться — сбросить best-effort.
        try:
            from core.client_resolve import _SELF_CLIENT_CACHE
            _SELF_CLIENT_CACHE.clear()
        except Exception:
            pass

    if updates.get("new_name"):
        kw["name"] = str(updates["new_name"])
        applied["Имя"] = updates["new_name"]

    append_keys = [k for k in ("contact", "request", "notes") if updates.get(k)]
    if append_keys:
        try:
            cur = await repo.find_by_id(int(page_id), user_id=user_id)
        except (ValueError, TypeError):
            cur = None
        for k in append_keys:
            existing = (getattr(cur, k, "") if cur else "") or ""
            new_part = str(updates[k])
            kw[k] = (existing + "\n" + new_part).strip() if existing else new_part
            applied[k] = f"+ {updates[k]}"

    if kw:
        try:
            saved = await repo.update_profile(int(page_id), user_id=user_id, **kw)
        except (ValueError, TypeError):
            saved = False
        if not saved:
            from arcana.repos.clients_repo import NOT_SAVED
            return {_REJECTED: [NOT_SAVED]}
    return applied


async def _apply_memory(page_id: str, updates: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """🧠 Память → PgMemoryRepo.update_fields (#188). Только fact/category —
    move_to_notes обрабатывается вызывающей стороной ДО apply_updates (это
    архивация + новая запись в другом домене, не field-апдейт этой строки)."""
    from core.repos.memory_repo import _repo as mem_repo
    fact = updates.get("fact")
    category = updates.get("category")
    if not fact and not category:
        return {}
    ok = await mem_repo.update_fields(page_id, fact=fact, category=category, user_id=user_id)
    if not ok:
        return {}
    applied: Dict[str, Any] = {}
    if fact:
        applied["Факт"] = fact
    if category:
        applied["Категория"] = category
    return applied


async def _apply_list(page_id: str, updates: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """list page_type → добавляет новую позицию в тот же список, что и
    оригинальная (add_item — единственное поле, которое сюда реально
    доходит; move_to_notes снимается ДО apply_updates вызывающей стороной,
    см. _list_reply_system). Список/категория/юзер берутся с оригинальной
    позиции (get_by_id) — reply «и ещё соль» не обязан их повторять."""
    add_item_text = updates.get("add_item")
    if not add_item_text or not user_id:
        return {}
    from core import list_manager as _lm
    from core.repos.lists_repo import _repo as lists_repo
    from core.repos.pg_nexus_lists_repo import _notion_type

    item = await _lm._nexus_repo.get_by_id(page_id, user_id)
    bot_name = "☀️ Nexus"
    if not item:
        item = await _lm._arcana_repo.get_by_id(page_id, user_id)
        bot_name = "🌒 Arcana"
    if not item:
        return {}

    created = await lists_repo.add(
        [{"name": str(add_item_text), "category": item.category or "💳 Прочее",
          "group": item.group_name or ""}],
        _notion_type(item.list_type), bot_name, item.user_id,
    )
    if not created:
        return {}
    return {"Добавлено": str(add_item_text)}


async def _apply_checklist(page_id: str, updates: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """checklist page_type → добавить НЕСКОЛЬКО новых пунктов в тот же
    чеклист-группу (#256). page_id = "task:<id>" (rel_type:task_id, записано
    save_message_page при отправке подтверждения — см.
    nexus/handlers/lists.py:subtask_items/checklist_items). Группа/юзер
    берутся с уже существующих пунктов чеклиста (get_items_for_task) — reply
    не обязан их повторять, как и в _apply_list.

    Только rel_type="task" (Nexus) — у Arcana add_items() уводит "🌒 Arcana"
    bot_name в _arcana_repo (arcana_inventory), не в тот же nexus_lists-путь
    с work_rel; чинить это — отдельная задача, не расширять непроверенным
    кодом здесь."""
    add_items = updates.get("add_items")
    if not add_items:
        return {}
    rel_type, _, ref_id = page_id.partition(":")
    if rel_type != "task" or not ref_id:
        return {}
    from core import list_manager as _lm
    from core.repos.lists_repo import _repo as lists_repo

    existing = await _lm._nexus_repo.get_items_for_task(ref_id, user_id)
    if not existing:
        return {}
    group = existing[0].group_name or "Подзадачи"
    user_id = existing[0].user_id or user_id

    items = [{"name": str(it), "group": group, "task_rel": ref_id} for it in add_items]
    created = await lists_repo.add(items, "📋 Чеклист", "☀️ Nexus", user_id)
    if not created:
        return {}
    return {f"пункт {i + 1}": c["name"] for i, c in enumerate(created)}


async def _apply_session(
    page_id: str, updates: Dict[str, Any], user_id: str,
) -> Dict[str, Any]:
    """🃏 Расклады → PgSessionsRepo.set_props. client_name → find_or_create_client
    (PG) → client_id + type='client'. notes → дописать Трактовку."""
    from arcana.repos.pg_sessions_repo import PgSessionsRepo
    fields: Dict[str, Any] = {}
    applied: Dict[str, Any] = {}

    if updates.get("question"):
        fields["question"] = updates["question"]
        applied["Тема"] = updates["question"]
    if updates.get("area"):
        fields["area"] = updates["area"]
        applied["Область"] = updates["area"]
    if updates.get("notes"):
        fields["append_interpretation"] = updates["notes"]
        applied["Трактовка"] = f"+ {updates['notes']}"
    if updates.get("category"):
        from arcana.handlers.sessions import CATEGORY_CODE_MAP
        cat_code = CATEGORY_CODE_MAP.get(updates["category"].strip().lower())
        if cat_code:
            fields["category_code"] = cat_code
            applied["Категория"] = cat_code

    cn = updates.get("client_name")
    if cn:
        client_name = str(cn).strip()
        # fail-closed: привязка клиента требует юзера (find_or_create в его БД).
        if client_name and user_id:
            from core.arcana_gate import clients as clients_gate
            from core.client_resolve import is_valid_client_name
            card = await clients_gate.find(user_id, client_name)
            if card:
                fields["client_id"] = card.id
                fields["type_code"] = "client"
                applied["Клиент"] = client_name
            elif is_valid_client_name(client_name):
                applied[NEW_CLIENT] = client_name      # the caller asks: no card is made here (ADR-0083)
            else:
                applied["Клиент не найден"] = client_name

    if fields:
        await PgSessionsRepo().set_props(page_id, user_id, **fields)
    return applied


async def _apply_ritual(page_id: str, updates: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """🕯 Ритуалы → PgRitualsRepo.set_props."""
    from arcana.repos.pg_rituals_repo import PgRitualsRepo, known_places, place_code
    fields: Dict[str, Any] = {}
    applied: Dict[str, Any] = {}
    for key, label in (
        ("forces", "Силы"), ("structure", "Структура"),
        ("consumables", "Расходники"), ("offerings", "Подношения/Откуп"),
        ("notes", "Заметки"),
    ):
        if updates.get(key):
            fields[key] = updates[key]
            applied[label] = updates[key]
    if updates.get("place"):
        if place_code(str(updates["place"])):
            fields["place"] = updates["place"]
            applied["Место"] = updates["place"]
        else:
            _reject(applied, "места", updates["place"], known_places())
    if updates.get("duration_min") is not None:
        fields["duration_min"] = updates["duration_min"]
        applied["Время (мин)"] = updates["duration_min"]
    if fields:
        await PgRitualsRepo().set_props(page_id, user_id, **fields)
    return applied


async def _apply_work(page_id: str, updates: Dict[str, Any], tz_offset: int = 3,
                      user_id: str = "") -> Dict[str, Any]:
    """🔮 Работы → PgWorksRepo.set_props."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    fields: Dict[str, Any] = {}
    applied: Dict[str, Any] = {}
    if updates.get("category"):
        cat = _WORK_CATEGORY_MAP.get(str(updates["category"]).lower(), updates["category"])
        fields["category"] = cat
        applied["Категория"] = cat
    if updates.get("priority"):
        word = str(updates["priority"]).strip().lower()
        if word in _PRIORITY_MAP:
            fields["priority"] = updates["priority"]
            applied["Приоритет"] = _PRIORITY_MAP[word]
        else:
            _reject(applied, "приоритета", updates["priority"], list(_PRIORITY_MAP.values()))
    if updates.get("deadline"):
        fields["deadline"] = _coerce_date(str(updates["deadline"]))
        applied["Дедлайн"] = fields["deadline"]
    if fields and not (user_id and await PgWorksRepo().set_props(page_id, user_id, tz_offset=tz_offset, **fields)):
        return {}                                   # not the owner's work: nothing was changed
    return applied


_REJECTED = "_rejected"


def _reject(applied: Dict[str, Any], what: str, raw: Any, known: list) -> None:
    """Значение, которого нет в справочнике: не пишем и говорим об этом (#366)."""
    applied.setdefault(_REJECTED, []).append(
        f"⚠️ Не сохранено: {what} «{escape(str(raw), quote=False)}» нет. Есть: {', '.join(known)}")


def reply_head(applied: Dict[str, Any]) -> str:
    """«Дополнено» пишем только когда что-то действительно записано."""
    only_rejected = _REJECTED in applied and len(applied) == 1
    return "" if only_rejected else "✏️ Дополнено:\n"


async def format_applied(applied: Dict[str, Any], nothing: str = "ничего не распознала") -> str:
    """Сформировать человекочитаемую сводку обновлений."""
    if not applied:
        return nothing
    lines = []
    for field, value in applied.items():
        if field == _REJECTED:
            lines.extend(value)
            continue
        val_str = str(value)
        if len(val_str) > 60:
            val_str = val_str[:60] + "…"
        lines.append(f"  • {field}: {val_str}")
    return "\n".join(lines)


def get_db_id_for_type(page_type: str) -> Optional[str]:
    """Deprecated (#156): db_id больше не нужен — PG-репозитории резолвят
    select/FK сами. Оставлен для совместимости сигнатуры хендлеров; всегда None.
    """
    return None
