"""«Сделано», move, cancel, rename, delete of what is already on record. Code finds the record by her words; two that fit
are asked about, a deletion and a change that reaches a friend are asked about, and every change has «Вернуть»."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from core import deeds, location, mcp_lists, memory, tz_change
from core.duration import format_duration, parse_duration_minutes
from core.date_extract import apply_daypart, parse_when
from core.location import resolve_offset
from core.record_card import record_card
from core.repos.lists_repo import ListsRepo
from core.repos.memory_repo import MemoryRepo
from nexus.repos.pg_notes_repo import PgNotesRepo

# what can be done to what; anything else is left to the old way
ALLOWED = {"task": ("done", "move", "cancel", "rename", "tag", "duration"), "buy": ("done", "delete"), "have": ("delete",),
           "note": ("tag", "delete"), "memory": ("forget", "fix"), "zone": ("set",)}
YES, NO = "Да", "Оставить"
OPTIONS_MAX = 4


@dataclass
class Outcome:
    line: str = ""
    question: str = ""
    choices: Dict[str, Optional[dict]] = field(default_factory=dict)      # button → what code then does; None: nothing
    failed: bool = False


@dataclass
class Found:
    id: str
    title: str
    label: str
    extra: Any = None


def supported(args: Dict[str, Any]) -> bool:
    return str(args.get("op")) in ALLOWED.get(str(args.get("what")), ())


def _stems(text: str) -> List[str]:
    words = re.findall(r"[a-zа-я0-9]+", str(text or "").casefold().replace("ё", "е"))
    return [w[:max(4, len(w) - 2)] for w in words if len(w) > 2]


def _fits(which: str, title: str) -> bool:
    own = " ".join(_stems(title))
    stems = _stems(which)
    return bool(stems) and all(re.search(rf"(?<![a-zа-я0-9]){re.escape(s)}", own) for s in stems)


def of_call(tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """The call of any tool that changes something, in one shape."""
    if tool == "memory_change":
        return {"what": "memory", "op": args.get("op"), "which": args.get("which"), "new_title": args.get("new_fact")}
    return {"what": "zone", "op": "set"} if tool == "set_zone" else dict(args)


async def _records(user_id: str, what: str, which: str = "") -> List[Found]:
    if what == "memory":
        return [Found(str(m.id), m.fact, m.fact) for m in await memory.find_for_change(which, user_id)]
    if what == "task":
        out = []
        for t in await deeds.open_tasks(user_id):
            day = t.deadline[8:10] + "." + t.deadline[5:7] if t.deadline else ""
            out.append(Found(t.id, t.title, f"{t.title} ({day})" if day else t.title, t))
        return out
    if what == "note":
        return [Found(n.id, n.title, n.title, n) for n in await PgNotesRepo().list_recent(user_id, 300)]
    read = mcp_lists.repo.shopping if what == "buy" else mcp_lists.repo.inventory
    return [Found(str(i["id"]), i["name"], i["name"]) for i in read(user_id, limit=300)]


def _find(records: List[Found], which: str) -> List[Found]:
    said = " ".join(str(which).split()).casefold()
    exact = [r for r in records if r.label.casefold() == said] or [r for r in records if r.title.casefold() == said]
    return exact[:1] if exact else [r for r in records if _fits(which, r.title)]


async def apply(ctx, args: Dict[str, Any]) -> Outcome:
    """The planned change: find, ask if unsure or if it cannot be taken back, else do."""
    what, op = str(args.get("what")), str(args.get("op"))
    which = str(args.get("which") or "").strip()
    if what == "zone":
        return await _zone(ctx)
    records = await _records(ctx.user_id, what, which)
    hits = records if what == "memory" else _find(records, which)          # Memory has its own search by words
    keep = {k: args[k] for k in ("what", "op", "which", "when_words", "new_title", "category", "priority") if args.get(k)}
    if not hits:
        return Outcome(f"Не нашёл: {_esc(which)}. Ничего не менял.", failed=True)
    said = f"{ctx.text}\n{ctx.heard}".casefold().replace("ё", "е")
    named = any(s in said for s in _stems(which))                # the model's words must be hers, or she is asked
    if len(hits) > 1 or not named:
        choices = {r.label[:40]: {**keep, "id": r.id} for r in hits[:OPTIONS_MAX - 1]}
        choices[NO] = None
        return Outcome(question="Что именно?", choices=choices)
    return await run(ctx, {**keep, "id": hits[0].id})


async def run(ctx, todo: Dict[str, Any], *, sure: bool = False) -> Outcome:
    """One change of one record, by its id. ``sure`` — she has said «да»."""
    what, op = todo["what"], todo["op"]
    found = await _records(ctx.user_id, what, str(todo.get("which") or ""))
    record = next((r for r in found if r.id == str(todo["id"])), None)
    if record is None:
        return Outcome("Этой записи уже нет. Ничего не менял.", failed=True)
    if what == "memory":
        return await _memory(ctx, record, todo, sure)
    if op == "delete" and not sure:
        return Outcome(question=f"Удалить «{record.title}»?", choices={YES: {**todo, "sure": True}, NO: None})
    if what == "task":
        return await _task(ctx, record, todo, sure)
    if what == "note":
        return await _note(ctx, record, todo)
    if op == "done":
        await ListsRepo().mark_item_done(record.id, ctx.user_id)
        return await _wrote(ctx, {"what": what, "op": op, "id": record.id}, record.title, "куплено")
    if not await ListsRepo().archive([record.id], ctx.user_id):
        return _not_done(record)
    return await _wrote(ctx, {"what": what, "op": op, "id": record.id}, record.title, "удалено")


def _esc(value: str) -> str:
    from html import escape
    return escape(str(value), quote=False)


def _not_done(record: Found) -> Outcome:
    return Outcome(f"Не получилось: {_esc(record.title)}", failed=True)


async def _keep(ctx, data: dict, label: str) -> None:
    from nexus.agent import act
    await act._wrote(ctx, "change", json.dumps(data, ensure_ascii=False), label)


async def _wrote(ctx, data: dict, title: str, verb: str, *tail: str) -> Outcome:
    await _keep(ctx, data, f"«{title}» — {verb}")
    return Outcome(record_card(title, verb, *tail))


async def _note(ctx, record: Found, todo: dict) -> Outcome:
    repo = PgNotesRepo()
    if todo["op"] == "delete":
        if not await repo.archive_own(record.id, ctx.user_id):
            return _not_done(record)
        return await _wrote(ctx, {"what": "note", "op": "delete", "id": record.id}, record.title, "удалено")
    tag = str(todo.get("category") or "").strip()
    if not tag:
        return Outcome(f"Не понял, какую метку поставить: {_esc(record.title)}", failed=True)
    await repo.update_tags(record.id, [tag], ctx.user_id)
    return await _wrote(ctx, {"what": "note", "op": "tag", "id": record.id, "tags": record.extra.tags}, record.title,
                        "метка: " + tag)


async def _memory(ctx, record: Found, todo: dict, sure: bool) -> Outcome:
    """Forgetting marks the fact as not current: nothing is erased, and «Вернуть» makes it current again."""
    if record.id.startswith("-"):                                        # a fact of the cat app: not changed from here
        from core.cats_gate import CatsMoved
        return Outcome(CatsMoved.say, failed=True)
    data = {"what": "memory", "op": todo["op"], "id": record.id}
    if todo["op"] == "forget":
        if not sure:
            return Outcome(question=f"Забыть «{record.title}»?", choices={YES: {**todo, "sure": True}, NO: None})
        if not await MemoryRepo().set_active([record.id], False, user_id=ctx.user_id):
            return _not_done(record)
        return await _wrote(ctx, data, record.title, "забыл")
    new = str(todo.get("new_title") or "").strip()
    if not new or not await MemoryRepo().update_fields(record.id, fact=new, user_id=ctx.user_id):
        return Outcome(f"Не понял, как исправить: {_esc(record.title)}. Ничего не менял.", failed=True)
    return await _wrote(ctx, {**data, "fact": record.title}, new, "исправил")


def new_zone(ctx) -> tuple:
    """(offset, city) of her words, or (None, None): then the old way asks the model about the town."""
    return resolve_offset(f"{ctx.text}\n{ctx.heard}")


async def _zone(ctx) -> Outcome:
    offset, city = new_zone(ctx)
    before_city = await location.get_user_city(ctx.tg_id, ctx.user_id)
    res = await tz_change.change_user_tz(ctx.tg_id, offset=offset, city=city, user_id=ctx.user_id)
    await _keep(ctx, {"what": "zone", "op": "set", "id": "", "offset": res.old, "city": before_city},
                f"пояс UTC{res.new:+d}")
    return Outcome(record_card(city or f"UTC{res.new:+d}", tz_change.tz_change_reply(res)))


def _when(ctx, todo: dict, task) -> str:
    """Her words about the new time → «YYYY-MM-DD» or with a time; '' when code does not understand them."""
    words = str(todo.get("when_words") or "")
    tz = timezone(timedelta(hours=ctx.tz_offset))
    base = ctx.said_at.astimezone(tz) if ctx.said_at else datetime.now(tz)
    got = parse_when(words, ctx.tz_offset, base) if words else {"date": None, "time": None}
    at = apply_daypart(words, got["time"])
    day = got["date"]
    if at and not day:
        day = (task.deadline or task.reminder or "")[:10] or base.strftime("%Y-%m-%d")
    return f"{day}T{at}" if day and at else day or ""


async def _task(ctx, record: Found, todo: dict, sure: bool) -> Outcome:
    op, task = todo["op"], record.extra
    data: Dict[str, Any] = {"what": "task", "op": op, "id": record.id}
    who = {"user_id": ctx.user_id, "tg_id": ctx.tg_id}
    before = await deeds.snapshot(record.id, user_id=ctx.user_id)
    if op == "done":
        res = await deeds.done(record.id, source="bot", chat_id=ctx.chat_id, tz_offset=ctx.tz_offset, **who)
        if not res.ok:
            return _not_done(record)
        tail = []
        if res.recurring:
            data.update(series=True, cycle=(task.reminder or task.deadline or "")[:10])
            tail.append(f"следующий раз {res.next_wall[8:10]}.{res.next_wall[5:7]}" if res.next_wall else "")
        if res.expense:
            tail.append(f"расход записан: {res.expense.amount:g}")
        if res.ask:
            await deeds.decline_expense(record.id, res.ask.cycle, user_id=ctx.user_id)
            tail.append("сумму из заметки в расходы не писал")
        verb, tail_line = "сделано", [t for t in tail if t]
    elif op == "move":
        when = _when(ctx, todo, task)
        if not when:
            return Outcome(f"Не понял, на когда: {_esc(record.title)}. Ничего не менял.", failed=True)
        field_ = "deadline" if task.deadline or not task.reminder else "reminder"
        res = await deeds.move(record.id, tz_offset=ctx.tz_offset, chat_id=ctx.chat_id,
                               meeting="move" if sure else "ask", **{field_: when}, **who)
        if res.outcome == "ask_meeting":
            return Outcome(question=f"У «{record.title}» есть встреча. Перенести вместе с ней? Другу придёт сообщение.",
                           choices={YES: {**todo, "sure": True}, NO: None})
        if not res.ok:
            why = "это время уже прошло" if res.outcome == "past_reminder" else "не получилось"
            return Outcome(f"{_esc(record.title)}: {why}. Ничего не менял.", failed=True)
        verb, tail_line = "перенесено", [_say(res.deadline or res.reminder)]
    elif op == "cancel":
        meeting = todo.get("meeting") or "ask"
        res = await deeds.cancel(record.id, source="bot", meeting=meeting, tz_offset=ctx.tz_offset, **who)
        if res.outcome == "ask_meeting":
            return Outcome(question=f"У «{record.title}» есть встреча. Отменить и её? Другу придёт сообщение.",
                           choices={"Отменить и встречу": {**todo, "meeting": "cancel"},
                                    "Только дело": {**todo, "meeting": "stay"}, NO: None})
        if not res.ok:
            return _not_done(record)
        verb, tail_line = "отменено", ["встреча отменена" if res.meeting_cancelled else
                                       "встреча осталась" if res.meeting_stays else ""]
    elif op == "duration":
        minutes = parse_duration_minutes(str(todo.get("new_title") or ""))
        if not minutes or not re.search(re.escape(str(todo.get("new_title")).strip()), f"{ctx.text}\n{ctx.heard}", re.I):
            return Outcome(f"Не понял, сколько длится: {_esc(record.title)}. Ничего не менял.", failed=True)
        res = await deeds.edit(record.id, chat_id=ctx.chat_id, tz_offset=ctx.tz_offset, duration=minutes, **who)
        if res.outcome != "edited":
            return _not_done(record)
        verb, tail_line = "изменено", [f"длится {format_duration(minutes)}"]
    else:                                                     # rename, tag
        fields = {"title": todo.get("new_title")} if op == "rename" else \
            {"category": todo.get("category"), "priority": todo.get("priority")}
        res = await deeds.edit(record.id, chat_id=ctx.chat_id, tz_offset=ctx.tz_offset, **who,
                               **{k: v for k, v in fields.items() if v})
        if res.outcome != "edited":
            return Outcome(f"Не понял, что поменять: {_esc(record.title)}. Ничего не менял.", failed=True)
        verb, tail_line = "изменено", [str(v) for v in fields.values() if v]
    data["before"] = await deeds.changed_since(record.id, before, user_id=ctx.user_id)
    return await _wrote(ctx, data, record.title, verb, *[t for t in tail_line if t])


def _say(wall: str) -> str:
    if not wall:
        return ""
    return f"{wall[8:10]}.{wall[5:7]}" + (f" в {wall[11:16]}" if "T" in wall else "")


async def take_back(user_id: str, ref: str, *, tg_id: int = 0) -> bool:
    """«Вернуть» of one change. False: there was nothing to put back."""
    data = json.loads(ref)
    what, op, rid = data["what"], data["op"], data["id"]
    if what == "plan":
        from nexus.agent import plan
        return await plan.take_back(user_id, data)
    if what == "ledger":
        from nexus.agent import ledger
        return await ledger.ledger_take_back(user_id, data)
    if what == "money":
        from nexus.agent import money
        return await money.take_back(user_id, data)
    if what == "zone":
        await tz_change.change_user_tz(tg_id, offset=data["offset"], city=data.get("city") or None, user_id=user_id)
        return True
    if what == "memory" and op == "forget":
        return bool(await MemoryRepo().set_active([rid], True, user_id=user_id))
    if what == "memory":
        return await MemoryRepo().update_fields(rid, fact=data["fact"], user_id=user_id)
    if what == "note":
        repo = PgNotesRepo()
        if op == "delete":
            return await repo.unarchive_own(rid, user_id)
        await repo.update_tags(rid, data["tags"], user_id)
        return True
    if what != "task":
        await ListsRepo().reopen_item(rid, user_id)
        return True
    if op == "done" and not data.get("series"):
        return (await deeds.reopen(rid, user_id=user_id, tg_id=tg_id)).ok
    if op == "done":
        await deeds.withdraw_expense(rid, data.get("cycle") or "once", user_id)
    return await deeds.put_back(rid, user_id=user_id, tg_id=tg_id, before=data.get("before"))
