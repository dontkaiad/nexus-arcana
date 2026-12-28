"""core/assistant_writes.py — one feed over the journals of assistants' writes, and their undo (#495).

Six journals: memory, appearance lines memory sent to the Atelier, ideas, Nexus lists, tasks, the Atelier. Each is read by id,
newest first, and the cursor keeps a position per journal. Every undo is the section's own function: nothing is redone
here. A silent Atelier is named in `unavailable`, the rest of the feed stays. Texts go to the screen only, never to logs.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from core import assistant_words as words
from core import atelier, cats_gate, mcp_ideas, mcp_lists, mcp_memory, memory_domains, task_journal
from core.repos import pg_mcp_memory_repo, pg_nexus_lists_mcp_repo

logger = logging.getLogger("core.assistant_writes")

PAGE = 30
UNDO_DAYS = 7
MEMORY, APPEARANCE, IDEA, LISTS, TASKS, ATELIER, CATS = "memory", "appearance", "idea", "lists", "tasks", "atelier", "cats"
SOURCES = (MEMORY, APPEARANCE, IDEA, LISTS, TASKS, ATELIER, CATS)
_CAT_ACTIONS = {"fact": "Записал факт о коте", "weight": "Записал вес кота", "visit": "Записал визит кота", "course": "Записал лекарство кота"}
_LIST_ACTIONS = (pg_nexus_lists_mcp_repo.NEXUS_ADD, pg_nexus_lists_mcp_repo.SHOPPING_ADD)
DONE = ("undone", "already_undone", "gone")
OUTCOMES = {"undone": "Отменено", "already_undone": "Уже отменено", "gone": "Записи уже нет",
            "changed": "После записи это уже меняли, оставил как есть", "expired": "Срок отмены (7 дней) вышел",
            "not_found": "Не нашёл эту запись", "unavailable": "Не получилось, попробуй позже"}


def _row(source: str, row_id: int, *, at: datetime, action: str, title: str = "", changes: Optional[list] = None,
         undone: bool = False, changed: bool = False, actor: str = "assistant") -> Dict[str, Any]:
    state = ("undone" if undone else "expired" if datetime.now(timezone.utc) - at > timedelta(days=UNDO_DAYS)
             else "changed" if changed else "open")
    return {"key": f"{source}:{row_id}", "source": source, "id": row_id, "at": at.isoformat(), "action": action,
            "title": title, "changes": changes or [], "actor": actor, "state": state}


def _change(label: str, was: Optional[str], now: Optional[str]) -> Dict[str, Any]:
    return {"label": label, "was": was, "now": now}


def _memory(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    out = []
    for w in pg_mcp_memory_repo.journal(user_id, before, limit):
        created = w["op"] == "created"
        same = not created and w["fact_before"] == w["fact_after"]
        action = "Запомнил" if created else "Повторил факт" if same else "Изменил факт"
        live = w["fact_text"] is not None and not (created and w["is_archived"])
        out.append(_row(MEMORY, w["id"], at=w["created_at"], action=action,
                        changes=[_change("", None if created else w["fact_before"], w["fact_after"])],
                        # a later write of the assistant is not her change: it is undone first
                        undone=w["undone_at"] is not None, changed=live and w["fact_text"] != w["fact_latest"]))
    return out


def _appearance(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    return [_row(APPEARANCE, r["id"], at=datetime.fromtimestamp(r["ts"], timezone.utc), action="Добавил в профиль стиля",
                 title=words.SECTIONS.get(r["section"], ""), changes=[_change("строка", None, r["line"])],
                 undone=bool(r["undone"])) for r in memory_domains.journal(user_id, before, limit)]


def _ideas(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    from nexus.repos.pg_notes_repo import idea_journal
    return [_row(IDEA, w["id"], at=w["created_at"], action="Записал идею", title=w["title"] or "",
                 undone=w["undone_at"] is not None,
                 changed=w["is_archived"] is False and w["updated_at"] > w["created_at"])
            for w in idea_journal(user_id, before, limit)]


def _lists(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    out = []
    for w in pg_nexus_lists_mcp_repo.journal(user_id, before, limit):
        names = list(w["names"])
        lost = w["count"] - len(names)
        if lost > 0:
            names.append("название не сохранилось" if lost == 1 and w["count"] == 1 else f"ещё {lost}: название не сохранилось")
        shop = w["action"] == pg_nexus_lists_mcp_repo.SHOPPING_ADD
        out.append(_row(LISTS, w["id"], at=w["created_at"], action="Добавил в покупки" if shop else "Добавил в инвентарь",
                        title=", ".join(names), undone=w["undone_at"] is not None,
                        changed=w["present"] > 0 and w["untouched"] == 0))
    return out


def _when(wall: str) -> str:
    if not wall:
        return "пусто"
    day = datetime.fromisoformat(wall[:10]).strftime("%d.%m")
    return f"{day} {wall[11:16]}" if "T" in wall else day


def _tasks(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    out = []
    for w, task in task_journal.read(user_id, before, limit):
        created = w["action"] == task_journal.repo.CREATE
        was, now = w["before"] or {}, w["after"]
        changes = [_change(label, None if created else _when(was.get(key, "")), _when(now.get(key, "")))
                   for key, label in (("deadline", "срок"), ("reminder", "напоминание"))
                   if (now.get(key) if created else was.get(key) != now.get(key))]
        out.append(_row(TASKS, w["id"], at=w["created_at"], action="Создал задачу" if created else "Перенёс задачу",
                        title=now.get("title", ""), changes=changes, undone=w["undone_at"] is not None,
                        changed=task is not None and task_journal.changed_since(w, task)))
    return out


def _atelier_row(w: Dict[str, Any]) -> Dict[str, Any]:
    changes = [_change(words.FIELDS.get(c["field"], c["field"]), words.value(c["was"]), words.value(c["now"]))
               for c in w["changes"]]
    title = w["title"] or ""
    if w["action"] == "profile_change":
        title = words.SECTIONS.get(title, title)
    return _row(ATELIER, w["id"], at=datetime.fromisoformat(w["at"]),
                action=words.ATELIER_ACTIONS.get(w["action"], "Изменил в Ателье"), title=title, changes=changes,
                undone=w["undone"], changed=w["changed"], actor="assistant" if w["actor"] == "assistant" else "unknown")


def _cat_row(w: Dict[str, Any], assistants: set) -> Dict[str, Any]:
    return _row(CATS, w["id"], at=datetime.fromisoformat(w["created_at"]), action=_CAT_ACTIONS.get(w["kind"], "Изменил у котов"),
                title=w["title"] or "", undone=w["undone_at"] is not None,
                actor="assistant" if w["id"] in assistants else "unknown")


_READERS = {MEMORY: _memory, APPEARANCE: _appearance, IDEA: _ideas, LISTS: _lists, TASKS: _tasks}


def parse_cursor(cursor: Optional[str]) -> Dict[str, int]:
    """«memory:12,lists:5» → the last id already shown of each journal. ValueError for anything else."""
    out: Dict[str, int] = {}
    for part in (cursor or "").split(","):
        if not part:
            continue
        source, _, number = part.partition(":")
        if source not in SOURCES or not number.isdigit():
            raise ValueError("bad cursor")
        out[source] = int(number)
    return out


async def _read(source: str, user_id: str, before: Optional[int], limit: int) -> Tuple[List[Dict[str, Any]], bool]:
    """→ (rows, more of this journal than these)."""
    if source == ATELIER:
        res = await asyncio.to_thread(atelier.gateway().writes, user_id, before, limit)
        return [_atelier_row(w) for w in res["writes"]], res["next"] is not None
    if source == CATS:
        if not cats_gate.elsewhere(user_id):                  # written to the tables here: in the journal of memory
            return [], False
        res = await asyncio.to_thread(cats_gate.gateway().writes, user_id, before, limit)
        assistants = await asyncio.to_thread(memory_domains.issued_cat_writes, user_id)
        return [_cat_row(w, assistants) for w in res["writes"]], res["next"] is not None
    rows = await asyncio.to_thread(_READERS[source], user_id, before, limit + 1)
    return rows[:limit], len(rows) > limit


async def feed(user_id: str, cursor: Optional[str] = None, limit: int = PAGE) -> Dict[str, Any]:
    """→ {rows, next, unavailable}: one page, newest first."""
    seen = parse_cursor(cursor)
    got = await asyncio.gather(*(_read(s, user_id, seen.get(s), limit) for s in SOURCES), return_exceptions=True)
    rows: List[Dict[str, Any]] = []
    unavailable: List[str] = []
    more = False
    for source, result in zip(SOURCES, got):
        if isinstance(result, BaseException):
            if source not in (ATELIER, CATS):
                raise result
            logger.warning("assistant writes: %s skipped (%s)", source, type(result).__name__)
            unavailable.append(source)
            continue
        rows += result[0]
        more = more or result[1]
    rows.sort(key=lambda r: (datetime.fromisoformat(r["at"]), r["id"]), reverse=True)
    for r in rows[:limit]:
        seen[r["source"]] = r["id"]
    more = more or len(rows) > limit
    return {"rows": rows[:limit], "unavailable": unavailable,
            "next": ",".join(f"{s}:{i}" for s, i in seen.items()) if more else None}


async def _undo_one(user_id: str, source: str, row_id: int, tg_id: int = 0) -> Dict[str, Any]:
    if source == MEMORY:
        if row_id >= memory_domains.ID_BASE:
            return {"outcome": "not_found"}
        return await mcp_memory.undo_write(user_id, row_id)
    if source == APPEARANCE:
        return await memory_domains.undo(user_id, memory_domains.ID_BASE + row_id, None)
    if source == CATS:
        return await memory_domains.undo_cat(user_id, memory_domains.CATS_ID_BASE + row_id)
    if source == IDEA:
        return await mcp_ideas.undo_idea(user_id, row_id)
    if source == LISTS:
        return await asyncio.to_thread(mcp_lists.undo, user_id, row_id, _LIST_ACTIONS)
    if source == TASKS:
        return await task_journal.undo(user_id, row_id, tg_id)
    return await asyncio.to_thread(atelier.gateway().undo_write, user_id, row_id)


async def undo(user_id: str, keys: List[str], *, tg_id: int = 0) -> List[Dict[str, Any]]:
    """Undo rows of the feed in the order given (the screen sends them newest first), and newest first inside each journal
    whatever the order: two writes of one record only come back that way. One that fails does not stop the others.
    → [{key, outcome, done, message}]."""
    parsed = []
    for key in dict.fromkeys(keys):
        source, _, number = key.partition(":")
        if source not in SOURCES or not number.isdigit():
            raise ValueError("bad key")
        parsed.append((source, int(number), key))
    out = []
    ids = {s: sorted((p[1] for p in parsed if p[0] == s), reverse=True) for s in {p[0] for p in parsed}}
    for source in [p[0] for p in parsed]:
        row_id = ids[source].pop(0)
        key = f"{source}:{row_id}"
        try:
            res = await _undo_one(user_id, source, row_id, tg_id)
            outcome = "changed" if res["outcome"] == "changed_since" else res["outcome"]
        except Exception as e:  # noqa: BLE001 — the type only: an error may carry her texts
            logger.warning("assistant writes: undo %s failed (%s)", source, type(e).__name__)
            res, outcome = {}, "unavailable"
        message = OUTCOMES.get(outcome, OUTCOMES["unavailable"])
        if outcome == "undone" and res.get("kept"):
            message = f"Отменено, {res['kept']} оставил: ты их уже меняла"
        out.append({"key": key, "outcome": outcome, "done": outcome in DONE, "message": message})
    return out
