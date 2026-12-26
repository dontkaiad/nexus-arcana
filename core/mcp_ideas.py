"""core/mcp_ideas.py — идеи в Заметки из MCP, их список и отмена (ADR-0050). Без LLM: текст уже понял агент.

Идея — заметка Nexus (`notes`) с существующим тегом «идея», без срока и без напоминаний. Тут: проверка полей, теги только из
существующих (новых не создаём), дата по поясу владелицы, запись заметки + тегов + журнала одной транзакцией
(`nexus/repos/pg_notes_repo.py`), список последних идей, отмена (заметка в архив, свои записи, 7 дней) и тексты уведомлений.
Маршруты (miniapp/backend/routes/mcp_notes.py) и кнопка «Отменить» в боте зовут одни и те же `add_idea` и `undo_idea`.

Тексты идей не пишутся ни в журнал, ни в алерты: исключения наверх идут как есть, логирует вызывающий — только тип.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from core.mcp_memory import _CTRL, McpMemoryError, send_alert  # noqa: F401 — send_alert: тот же формат строки в лог-группу

IDEA_MAX = 500
TAGS_MAX = 5
TAG_NAME_MAX = 40
LIST_DEFAULT = 20
LIST_MAX = 50
IDEA_LIMIT_PER_DAY = 50
IDEA_UNDO_LIMIT_PER_DAY = 50
IDEA_LIST_LIMIT_PER_DAY = 300
UNDO_CALLBACK = "mcp_idea_undo:"

UNDO_WORDS = {
    "undone": "↩️ Отменено",
    "already_undone": "Уже отменено",
    "expired": "Срок отмены (7 дней) вышел",
    "not_found": "Не нашёл эту идею",
    "changed": "Идею уже меняли после записи, оставляю как есть",
}


def clean_idea(raw: str) -> str:
    """1..500 символов, одна строка, без управляющих символов и без < >: текст уходит в Telegram с parse_mode=HTML."""
    text = (raw or "").strip()
    if not 1 <= len(text) <= IDEA_MAX:
        raise McpMemoryError(422, "bad_text", f"text must be 1..{IDEA_MAX} characters")
    if _CTRL.search(text):
        raise McpMemoryError(422, "bad_text", "text must be one line without control characters")
    if "<" in text or ">" in text:
        raise McpMemoryError(422, "bad_text", "text must not contain < or >")
    return text


def clean_tags(raw: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    for item in raw or []:
        name = " ".join((item or "").split())
        if not 1 <= len(name) <= TAG_NAME_MAX or _CTRL.search(item or ""):
            raise McpMemoryError(422, "bad_tags", f"a tag is 1..{TAG_NAME_MAX} characters on one line")
        if name not in out:
            out.append(name)
    if len(out) > TAGS_MAX:
        raise McpMemoryError(422, "bad_tags", f"at most {TAGS_MAX} tags")
    return out


def clean_limit(raw: Optional[int]) -> int:
    n = LIST_DEFAULT if raw is None else int(raw)
    if not 1 <= n <= LIST_MAX:
        raise McpMemoryError(422, "bad_limit", f"limit must be 1..{LIST_MAX}")
    return n


async def _today(tg_id: int) -> str:
    """Календарный день владелицы по её поясу: так же, как у заметки из бота."""
    from core.location import get_user_tz
    offset = await get_user_tz(tg_id)
    return datetime.now(timezone(timedelta(hours=offset))).strftime("%Y-%m-%d")


def _repo():
    from nexus.repos.pg_notes_repo import PgNotesRepo
    return PgNotesRepo()


async def add_idea(user_id: str, tg_id: int, *, text: str, tags: Optional[List[str]] = None) -> Dict[str, Any]:
    """Проверить, записать. → {id, undo_id, date, tags, text} (`text` — для сообщения владелице; наружу `public()`)."""
    text, tag_names = clean_idea(text), clean_tags(tags)
    res = await _repo().add_idea(user_id, text, await _today(tg_id), tag_names)
    if res["outcome"] == "no_idea_tag":
        raise McpMemoryError(409, "no_idea_tag", "the idea tag does not exist in the owner's notes; nothing was written")
    if res["outcome"] == "unknown_tag":
        raise McpMemoryError(422, "unknown_tag", "unknown tag; nothing was written and no tag was created. Existing tags: "
                             + ", ".join(res["known"]))
    return {"id": res["note_id"], "undo_id": res["write_id"], "date": res["date"], "tags": res["tags"], "text": text}


def public(result: Dict[str, Any]) -> Dict[str, Any]:
    """Ответ агенту: без текста идеи."""
    return {k: v for k, v in result.items() if k != "text"}


async def list_ideas(user_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    return await _repo().list_ideas(user_id, clean_limit(limit))


async def undo_idea(user_id: str, write_id: int) -> Dict[str, Any]:
    """Одна функция отмены: и для маршрута, и для кнопки. → {outcome, note_id?}."""
    return await _repo().undo_idea(user_id, int(write_id))


# ── тексты ───────────────────────────────────────────────────────────────────

def chat_text(text: str) -> str:
    """Об отдельных записях бот не пишет (#492): пустой текст не отправляется. Журнал и отмена через MCP остаются."""
    return ""


def undo_keyboard(write_id: int) -> dict:
    return {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"{UNDO_CALLBACK}{int(write_id)}"}]]}


def undo_chat_text(note_id: int) -> str:
    return ""


def alert_written(note_id: int) -> str:
    """В лог-группу: только тип и id."""
    return f"🤖 Claude записал идею: #{int(note_id)}"


def alert_undone(note_id: int) -> str:
    return f"🤖 Отменена идея: #{int(note_id)}"
