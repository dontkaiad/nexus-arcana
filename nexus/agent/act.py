"""The hands of the agent: each planned addition goes through the checks and the write that already exist, and the line of
the reply is made from what was really written. Nothing is changed or deleted except by the undo of what this wrote."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Dict, List, Optional

from core import mcp_lists, mcp_memory, mcp_tasks, task_create
from core.classifier import _haiku_task_category
from core.date_extract import parse_when
from core.memory_map import scope
from core.option_helper import strip_emoji
from core.repos import pg_nexus_lists_mcp_repo as lists_repo
from nexus.repos import agent_repo
from nexus.repos.pg_notes_repo import PgNotesRepo
from nexus.repos.pg_tasks_repo import PgTasksRepo

logger = logging.getLogger("nexus.agent")

TITLE_MAX = 200
PRIORITY = "🟡 Важно"
ALL_DAY_REMINDER = "09:00"
NOTE_TAGS = {"arcana": "аркана", "atelier": "ателье"}
NOTE_LINES = {"notes": "✍️ Заметка: {}", "arcana": "🌚 Это для Арканы, сохранил заметкой: {}",
              "atelier": "👗 Заметка для Ателье: {}"}


@dataclass
class Ctx:
    user_id: str
    chat_id: int
    tg_id: int
    thought_id: int
    text: str                      # her words as they came: read, never changed
    links: list
    tz_offset: int


def _title(raw: str) -> str:
    return " ".join(str(raw or "").split())[:TITLE_MAX]


async def _wrote(ctx: Ctx, kind: str, ref: Any, label: str) -> None:
    await agent_repo.add_write(ctx.user_id, ctx.thought_id, kind, str(ref), label[:TITLE_MAX])


def _said(ctx: Ctx, words: Any) -> str:
    """Words about time count only when she said them."""
    words = str(words or "").strip()
    return words if words and words.casefold() in ctx.text.casefold() else ""


async def add_note(ctx: Ctx, text: str, to: str = "notes", *, whole: bool = True) -> str:
    title = _title(text) or _title(ctx.text)
    repo = PgNotesRepo()
    tags = []
    if to in NOTE_TAGS:
        tags = [t for t in await repo.get_all_tags() if strip_emoji(t).strip().casefold() == NOTE_TAGS[to]][:1]
    # her own words stay with the note, so a short title loses nothing
    body = ctx.text if whole and ctx.text.strip() != title else None
    url = next((link.get("url") for link in ctx.links if link.get("url")), None)
    today = datetime.now(timezone(timedelta(hours=ctx.tz_offset))).date().isoformat()
    note_id = await repo.add(title, tags, today, ctx.user_id, body=body, url=url)
    await _wrote(ctx, "note", note_id, title)
    return NOTE_LINES[to if to in NOTE_LINES else "notes"].format(escape(title))


async def add_task(ctx: Ctx, args: Dict[str, Any]) -> str:
    title = mcp_tasks.clean_title(_title(args.get("title")) or _title(ctx.text))
    when_words, remind_words = _said(ctx, args.get("when_words")), _said(ctx, args.get("remind_words"))
    now = datetime.now(timezone(timedelta(hours=ctx.tz_offset))).replace(tzinfo=None)
    when = parse_when(when_words, ctx.tz_offset) if when_words else {"date": None, "time": None}
    remind = parse_when(remind_words, ctx.tz_offset) if remind_words else {"date": None, "time": None}
    d = datetime.fromisoformat(when["date"]).date() if when["date"] else None
    hhmm = when["time"]
    if d is None and hhmm:                       # «в 18» alone: today, or tomorrow when that has passed
        d = now.date() + timedelta(days=int(hhmm <= now.strftime("%H:%M")))
    reminder = None
    if remind["date"] or remind["time"]:
        day = datetime.fromisoformat(remind["date"]).date() if remind["date"] else d or now.date()
        at = remind["time"] or ALL_DAY_REMINDER
        reminder = datetime(day.year, day.month, day.day, int(at[:2]), int(at[3:]))
        d = d or day
    category = await _haiku_task_category(title)
    task_id = await task_create.create(PgTasksRepo(), ctx.user_id, title=title, priority=PRIORITY, category=category,
                                       d=d, hhmm=hhmm, reminder=reminder, tz_offset=ctx.tz_offset)
    if not task_id:
        raise RuntimeError("task not created")
    await _wrote(ctx, "task", task_id, title)
    at = f"{d.isoformat()}T{hhmm or ALL_DAY_REMINDER}" if d else None
    await task_create.schedule(ctx.tg_id, title, task_id, ctx.tz_offset,
                               reminder_local=reminder.strftime("%Y-%m-%dT%H:%M") if reminder else None,
                               deadline_local=at)
    line = f"⚡ Дело: {escape(title)}"
    if d:
        line += f" · {d.strftime('%d.%m')}" + (f" {hhmm}" if hhmm else "")
    elif args.get("when_words") or args.get("remind_words"):
        line += " · без срока, время не понял"
    if reminder:
        line += f" · напомню {reminder.strftime('%d.%m %H:%M')}"
    return line


async def add_to_list(ctx: Ctx, args: Dict[str, Any]) -> str:
    have = args.get("list") == "have"
    items = []
    for raw in (args.get("items") or [])[:mcp_lists.ITEMS_MAX]:
        item: Dict[str, Any] = {"name": _title(raw.get("name"))}
        if raw.get("quantity"):
            item["quantity"] = raw["quantity"]
        known = await asyncio.to_thread(lists_repo.last_category, ctx.user_id, item["name"])
        if known in mcp_lists.CATEGORIES:
            item["category"] = known
        items.append(item)
    res = await asyncio.to_thread(mcp_lists.add_inventory if have else mcp_lists.add_shopping, ctx.user_id, items)
    parts = []
    if res["undo_id"]:
        names = ", ".join(res["_names"])
        await _wrote(ctx, "list", res["undo_id"], names)
        parts.append(("🌚 В инвентаре: " if have else "🫡 Купить: ") + escape(names))
    if res["skipped_existing"]:
        parts.append("уже есть: " + escape(", ".join(res["skipped_existing"])))
    return " · ".join(parts)


async def remember(ctx: Ctx, args: Dict[str, Any]) -> str:
    fact = _title(args.get("fact"))
    try:
        res = await mcp_memory.remember(ctx.user_id, fact=fact, about=str(args.get("about") or "я"), scope=scope())
    except mcp_memory.McpMemoryError:
        # a namesake, the data of a client, a fact Memory does not take: the words are not lost
        return "В память не записал. " + await add_note(ctx, fact)
    await _wrote(ctx, "fact", res["undo_id"], res["fact"])
    tail = " (жду подтверждения)" if res["status"] == "pending" else ""
    return f"💅 Запомнил · {escape(res['about'])}: {escape(res['fact'])}{tail}"


async def do(ctx: Ctx, name: str, args: Dict[str, Any]) -> str:
    """One planned addition → one line of the reply. A failure is said, with what was not written."""
    try:
        if name == "add_task":
            return await add_task(ctx, args)
        if name == "add_note":
            return await add_note(ctx, args.get("text", ""), args.get("to") or "notes")
        if name == "add_to_list":
            return await add_to_list(ctx, args)
        if name == "remember":
            return await remember(ctx, args)
        raise KeyError(name)
    except Exception as e:  # noqa: BLE001 — only the class: the text of an error may carry her words
        logger.warning("agent write %s failed (%s)", name, type(e).__name__)
        what = args.get("title") or args.get("text") or args.get("fact") or ", ".join(
            str(i.get("name", "")) for i in args.get("items") or []) or ctx.text
        return f"🤡 Не записалось: {escape(_title(what))}"


async def _take_back(user_id: str, kind: str, ref: str) -> None:
    if kind == "task":
        from nexus.handlers.tasks import _remove_task_jobs
        if not await PgTasksRepo().set_status(ref, "Archived"):
            raise RuntimeError("task not archived")
        _remove_task_jobs(ref)
    elif kind == "note":
        if not await PgNotesRepo().archive(ref):
            raise RuntimeError("note not archived")
    elif kind == "list":
        await asyncio.to_thread(mcp_lists.undo, user_id, int(ref))
    elif kind == "fact":
        await mcp_memory.undo_write(user_id, int(ref))


async def undo(user_id: str, thought_id: int) -> Optional[List[str]]:
    """Takes back everything written from the thought, once. → labels taken back; None when something could not be."""
    done, failed = [], False
    for w in await agent_repo.take_writes(user_id, thought_id):
        try:
            await _take_back(user_id, w["kind"], w["ref"])
            done.append(w["label"])
        except Exception as e:  # noqa: BLE001
            logger.warning("agent undo %s failed (%s)", w["kind"], type(e).__name__)
            await agent_repo.put_back(user_id, w["id"])
            failed = True
    return None if failed else done
