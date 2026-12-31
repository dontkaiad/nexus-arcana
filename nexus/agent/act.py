"""The hands of the agent: each planned addition goes through the checks and the write that already exist, and the line of
the reply is made from what was really written. Nothing is changed or deleted except by the undo of what this wrote."""
from __future__ import annotations

import asyncio
import difflib
import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from core.record_card import plain, record_card
from nexus.handlers.tasks import named_reminder, task_card
from core import atelier, categories, deeds, list_manager, llm_budget, llm_fallback, mcp_lists, mcp_memory, mcp_tasks, memory_secrets, models
from core.atelier import care_list
from core.classifier import _haiku_task_category
from core.repeat_words import first_run, read_before, read_repeat, strip, unsupported
from core.date_extract import apply_daypart, parse_when
from core.duration import format_duration, parse_duration_minutes
from core.lists_parser import parse_buy_text
from core.memory_map import scope
from core.option_helper import strip_emoji
from core.people import norm_forms
from core.repos import pg_nexus_lists_mcp_repo as lists_repo
from core.repos.lists_repo import ListsRepo
from core.repos import pg_people_repo
from nexus.agent.money import shown, sums
from nexus.repos import agent_repo
from nexus.note_tags import pick_tags
from nexus.repos.pg_notes_repo import PgNotesRepo


logger = logging.getLogger("nexus.agent")

TITLE_MAX = 200
PRIORITY = "🟡 Важно"
FAILED_MARK = "Не записал:"
NOTE_TAGS = {"arcana": "аркана", "atelier": "ателье"}
NOTE_PLACES = {"notes": "заметка", "arcana": "заметка для Арканы", "atelier": "заметка для Ателье"}


@dataclass
class Ctx:
    user_id: str
    chat_id: int
    tg_id: int
    thought_id: int
    text: str                      # her words as they came: read, never changed
    links: list
    tz_offset: int
    heard: str = ""                # her answer to the question: her words too
    said_at: Optional[datetime] = None   # when a thought kept for later was said: «завтра» is counted from then
    categories: Dict[str, str] = field(default_factory=dict)      # of the purchases that have no history
    claude_only: bool = False      # the thought saw a client's data or holds a forwarded message (ADR-0078)
    backup: bool = False           # it was planned on the backup provider
    written: bool = False
    spoken_at: Optional[datetime] = None   # when the words were first said: money is dated by it
    merges: List[Dict[str, Any]] = field(default_factory=list)    # «объединить?» of Memory: asked after the reply
    new_facts: List[Any] = field(default_factory=list)           # checked against her bans after the reply
    whom: Optional["Whom"] = None      # «о ком это?», to be asked with the reply
    sole_task: bool = False        # the thought holds one task: its repeat and «напомни за» are read from all the words


@contextmanager
def _small_call(ctx: Ctx):
    """The area of one category call, the only calls of the writing that may go to the backup: whatever else a write asks a
    model (the repeats of Memory read old facts) stays on Claude."""
    with llm_fallback.allowed(home_only=ctx.claude_only, on_backup=ctx.backup) as area:
        area.written = ctx.written
        yield


_SPAN = r"(?:\d+(?:[.,]\d+)?\s*(?:часа|часов|час|ч|минуты|минуту|минут|мин)\b|полчаса\b|час\b)"
# «на два часа» is how long only when no «дня», «утра», «раньше» follows: those are a time of day or a shift
_LASTS = re.compile(r"(?:\bдлител\w*|\bпродолжительност\w*|\bдлится|\bпродлится|\bзайм[её]т|(?<!перенести )(?<!перенеси )\bна)"
                    rf"[\s:]+((?:{_SPAN}\s*)+)(?!\s*(?:дня|утра|вечера|ночи|раньше|позже|:))", re.I)


def _lasts(words: str) -> Tuple[Optional[int], str]:
    """How long the task takes, when she said it, and the words said for it. Read by code."""
    found = _LASTS.search(words or "")
    return (parse_duration_minutes(found.group(1).strip()), found.group(0).strip()) if found else (None, "")


def _title(raw: str) -> str:
    return " ".join(str(raw or "").split())[:TITLE_MAX]


async def _wrote(ctx: Ctx, kind: str, ref: Any, label: str) -> None:
    ctx.written = True                  # from here on the thought does not change its provider
    await agent_repo.add_write(ctx.user_id, ctx.thought_id, kind, str(ref), label[:TITLE_MAX])


def _said(ctx: Ctx, words: Any) -> str:
    """Words about time count only when she said them."""
    words = str(words or "").strip()
    return words if words and words.casefold() in f"{ctx.text}\n{ctx.heard}".casefold() else ""


async def add_note(ctx: Ctx, text: str, to: str = "notes", *, whole: bool = True) -> str:
    title = _title(text) or _title(ctx.text)
    repo = PgNotesRepo()
    tags = []
    if to in NOTE_TAGS:
        tags = [t for t in await repo.get_all_tags() if strip_emoji(t).strip().casefold() == NOTE_TAGS[to]][:1]
    else:
        about = " ".join([title, *(str(link.get("title") or "") for link in ctx.links)]).strip()
        with _small_call(ctx):
            tags = await pick_tags(about, await repo.get_all_tags())
    # her own words stay with the note, so a short title loses nothing
    body = ctx.text if whole and ctx.text.strip() != title else None
    url = next((link.get("url") for link in ctx.links if link.get("url")), None)
    today = datetime.now(timezone(timedelta(hours=ctx.tz_offset))).date().isoformat()
    note_id = await repo.add(title, tags, today, ctx.user_id, body=body, url=url)
    await _wrote(ctx, "note", note_id, title)
    where = NOTE_PLACES.get(to, NOTE_PLACES["notes"])
    return record_card(title, where if to in NOTE_TAGS else f"{where}: {', '.join(plain(t) for t in tags)}")


@dataclass
class Twin:
    """The same task is already open with another time: she says whether to move it or to keep both (#817)."""
    task: Any
    args: Dict[str, Any]
    sole: bool

    def fallback(self) -> Tuple[str, Dict[str, Any]]:
        return "add_task", {**self.args, "twin": "ok"}

    def question(self) -> Tuple[str, Dict[str, Optional[dict]]]:
        move = {"what": "task", "op": "move", "which": self.task.title, "id": str(self.task.id),
                "when_words": self.args.get("when_words") or self.args.get("remind_words") or ""}
        return (f"Такое дело уже есть: «{self.task.title}» ({_day(self.task.deadline or self.task.reminder)}). "
                "Перенести его или записать второе?",
                {"Перенести то": move, "Записать второе": {"what": "task_new", "args": self.fallback()[1], "sole": self.sole},
                 "Не записывать": None})


def _day(moment: str) -> str:
    if not moment:
        return "без срока"
    clock = f" {moment[11:16]}" if len(moment) > 10 and moment[11:16] != "00:00" else ""
    return f"{moment[8:10]}.{moment[5:7]}{clock}"


async def _twin(user_id: str, title: str, repeats: bool) -> Optional[Any]:
    """An open task of the same words, without endings; a repeating one and a one-time one stay apart. Never raises."""
    try:
        wanted = _words(title)
        return next((t for t in await deeds.open_tasks(user_id)
                     if wanted and _words(t.title) == wanted and deeds.is_recurring(t) == repeats), None)
    except Exception as e:  # noqa: BLE001 — the task is written then
        logger.warning("agent twin check failed (%s)", type(e).__name__)
        return None


async def add_task(ctx: Ctx, args: Dict[str, Any]) -> str:
    title = mcp_tasks.clean_title(_title(args.get("title")) or _title(ctx.text))
    when_words, remind_words = _said(ctx, args.get("when_words")), _said(ctx, args.get("remind_words"))
    tz = timezone(timedelta(hours=ctx.tz_offset))
    base = ctx.said_at.astimezone(tz) if ctx.said_at else datetime.now(tz)
    now = base.replace(tzinfo=None)
    when = parse_when(when_words, ctx.tz_offset, base) if when_words else {"date": None, "time": None}
    remind = parse_when(remind_words, ctx.tz_offset, base) if remind_words else {"date": None, "time": None}
    d = datetime.fromisoformat(when["date"]).date() if when["date"] else None
    hhmm = apply_daypart(when_words, when["time"])
    if d is None and hhmm:                       # «в 18» alone: today, or tomorrow when that has passed
        d = now.date() + timedelta(days=int(hhmm <= now.strftime("%H:%M")))
    reminder, why_none = "", ""
    # a repeat and «напомни за час» are read by code, from the words of this task
    words = " ".join(filter(None, [ctx.text, ctx.heard] if ctx.sole_task else [when_words, remind_words]))
    rep, before, odd = read_repeat(words), read_before(words), unsupported(words)
    if (rep or before) and ctx.sole_task and not (d or hhmm):
        own = parse_when(strip(words), ctx.tz_offset, base)
        d = datetime.fromisoformat(own["date"]).date() if own["date"] else None
        hhmm = apply_daypart(words, own["time"])
        if d is None and hhmm:
            d = now.date() + timedelta(days=int(hhmm <= now.strftime("%H:%M")))
    if rep:
        said = d if (when["date"] or parse_when(strip(words), ctx.tz_offset, base)["date"]) else None
        reminder = first_run(rep, said, now)
        d, hhmm = None, None
    elif before:
        if d is None:
            why_none = "не знаю, за сколько до чего: срока нет"
        elif hhmm or before >= timedelta(days=1):
            moment = datetime.fromisoformat(f"{d.isoformat()}T{hhmm or '00:00'}") - before
            reminder, why_none = named_reminder(moment.strftime("%Y-%m-%dT%H:%M" if hhmm else "%Y-%m-%d"), ctx.tz_offset)
        else:
            why_none = "у срока нет времени"
    elif remind["date"] or remind["time"]:
        day = datetime.fromisoformat(remind["date"]).date() if remind["date"] else d or now.date()
        at = apply_daypart(remind_words, remind["time"])
        reminder, why_none = named_reminder(f"{day.isoformat()}T{at}" if at else day.isoformat(), ctx.tz_offset)
        d = d or day
    elif args.get("remind_words"):
        why_none = "не понял когда"
    title = mcp_tasks.clean_title(strip(title)) or title
    lasts, lasting = _lasts(words if ctx.sole_task else f"{title}\n{words}")
    if lasting:
        title = mcp_tasks.clean_title(" ".join(title.replace(lasting, " ").split())) or title
    deadline = (f"{d.isoformat()}T{hhmm}" if hhmm else d.isoformat()) if d else ""
    if args.get("twin") != "ok" and (twin := await _twin(ctx.user_id, title, bool(rep))):
        new, old = deadline or reminder, (twin.deadline if deadline else twin.reminder or twin.deadline) or ""
        if not new or old[:16].startswith(new[:16]):                  # nothing new about it: no second one
            return f"Уже есть: <b>{escape(twin.title)}</b> ({_day(twin.deadline or twin.reminder)}). Второй раз не записал."
        if not rep and ctx.whom is None:
            ctx.whom = Twin(twin, dict(args), ctx.sole_task)
            return ""
    with _small_call(ctx):
        category = await _haiku_task_category(title)
    created = await deeds.create(user_id=ctx.user_id, title=title, priority=PRIORITY, category=category,
                                 deadline=deadline, reminder=reminder, duration=lasts,
                                 tz_offset=ctx.tz_offset, tg_id=ctx.tg_id, repeat=rep.kind if rep else "",
                                 day_of_week=rep.day_of_week if rep else None, repeat_time=rep.repeat_time if rep else None)
    if not created.ok:
        raise RuntimeError("task not created")
    task_id = created.task_id
    await _wrote(ctx, "task", task_id, title)
    # «срок не понял» — только о словах про срок; о непонятом «напомни» говорит строка про напоминание
    said_due = args.get("when_words") if args.get("when_words") != args.get("remind_words") else ""
    no_due = "срок не понял" if said_due and not (when["date"] or when["time"] or rep or before or odd) else ""
    repeat = {"repeat": rep.kind, "repeat_time": rep.repeat_time, "day_of_week": rep.day_of_week} if rep else None
    note = f"повторять «{odd}» не умею, записал один раз" if odd else no_due
    if lasts:
        note = "; ".join(filter(None, [f"длится {format_duration(lasts)}", note]))
    return task_card(title, category, PRIORITY, deadline, reminder, repeat=repeat, note=note, no_reminder=why_none)


async def _history(user_id: str, name: str) -> str:
    """«Прочее» is no history: a thing lands there when nobody knew its place or the Atelier was silent once."""
    known = await asyncio.to_thread(lists_repo.last_category, user_id, name)
    if categories.is_care(known):
        return categories.CARE
    return known if known in mcp_lists.CATEGORIES and known != mcp_lists.DEFAULT_CATEGORY else ""


async def new_categories(ctx: Ctx, actions: list) -> None:
    """The things of a thought (to buy or at home) that were never on a list get a category in one small call, the way the old path does it
    (hints from Memory, then the parser of purchases). Whatever fails leaves «Прочее»: nothing is lost to it."""
    try:
        names = {}
        for a in actions:
            args = a.get("input") or {}
            if a.get("tool") != "add_to_list":
                continue
            for raw in args.get("items") or []:
                name = _title(raw.get("name"))
                if name and not await _history(ctx.user_id, name):
                    names.setdefault(name.casefold(), name)
        if not names or not await asyncio.to_thread(llm_budget.agent_may_run):
            return
        asked = list(names.values())
        hints = await list_manager.search_memory_categories(asked, ctx.user_id)
        with _small_call(ctx):
            got = await parse_buy_text("\n".join(asked), bot_hint="☀️ Nexus", memory_cats=hints,
                                       model=models.model_for("agent"), label="agent:category")
        by_name = {i["name"].casefold(): i.get("category") for i in got}
        in_order = [i.get("category") for i in got] if len(got) == len(asked) else [None] * len(asked)
        for key, placed in zip(names, in_order):
            category = by_name.get(key) or placed
            if category in mcp_lists.CATEGORIES or category == categories.CARE:
                ctx.categories[key] = category
    except Exception as e:  # noqa: BLE001
        logger.warning("agent categories failed (%s)", type(e).__name__)


def _named_price(said: str, price: Any) -> Optional[float]:
    """A price counts only when that sum stands in her words: the model cannot make one up."""
    return next((v for v in sums(said) if price and abs(v - float(price)) < 0.005), None)


def _named_group(said: str, group: Any) -> str:
    """A group counts only when she named it; an ending may differ («в косметичку» — «косметичка»)."""
    group = _title(group)
    words = re.findall(r"\w+", group.casefold())
    low = said.casefold()
    return group if words and all(w[:max(3, len(w) - 2)] in low for w in words) else ""


def _said_of(name: str, extras: dict, group_said: bool = False) -> str:
    """The thing as the reply names it: with the price and, unless it is said once for all, the group."""
    group, price = extras.get(name.casefold(), ("", None))
    tail = ", ".join(filter(None, [f"{shown(price)}₽" if price else "", "" if group_said else group]))
    return f"{name} ({tail})" if tail else name


async def _care(ctx: Ctx, items: list, have: bool, extras: dict) -> Tuple[str, list]:
    """Cosmetics and hygiene go to the Atelier. → (the card, what it did not take: that stays in the list)."""
    if not items:
        return "", []
    placed, left = await asyncio.to_thread(care_list.place, ctx.user_id, items, have=have)
    for p in placed:
        if p.undo_id:
            await _wrote(ctx, "care", p.undo_id, p.name)
    added = [_said_of(p.name, extras) for p in placed if p.undo_id]
    there = [p.name for p in placed if not p.undo_id]
    where = "в вещи Ателье" if have else "в вишлист Ателье"
    already = "уже там: " + ", ".join(there) if there else ""
    card = record_card(", ".join(added), where, already) if added else record_card(", ".join(there), "уже в Ателье") if there else ""
    return card, [{k: v for k, v in i.items() if k != "category"} for i in left]


CHECKLIST = "📋 Чеклист"
NEXUS = "☀️ Nexus"
_lists = ListsRepo()


@dataclass
class Which:
    """Several open tasks fit the name of a checklist: she picks the one it belongs to."""
    name: str
    items: List[str]
    tasks: List[Any]

    def question(self) -> Tuple[str, Dict[str, Optional[dict]]]:
        todo = {"what": "checklist", "items": self.items}
        choices: Dict[str, Optional[dict]] = {t.title[:36]: {**todo, "name": t.title, "task": str(t.id)} for t in self.tasks[:4]}
        choices["Отдельным делом"] = {**todo, "name": self.name, "task": ""}
        return f"К какому делу пункты: {', '.join(self.items)}?", choices

    def fallback(self) -> Tuple[str, Dict[str, Any]]:
        return "add_to_list", {"list": "checklist", "name": self.name, "task": "",
                               "items": [{"name": i} for i in self.items]}


def _words(text: str) -> set:
    """The words of a title as they are compared: without the little ones, without endings. A number always counts."""
    return {re.sub(r"(?<=..)[аеиоуыэюяьй]+$", "", w)[:5]
            for w in re.findall(r"[a-zа-я0-9]+", (text or "").casefold().replace("ё", "е")) if len(w) > 2 or w.isdigit()}


async def checklist(ctx: Ctx, args: Dict[str, Any]) -> str:
    """A list under a task: under the open one the name fits, else under a new task of that name."""
    items = [t for t in (_title(i.get("name")) for i in args.get("items") or []) if t]
    name, task_id = _title(args.get("name")), args.get("task")
    if not items or not name:
        return f"Не записал чеклист, не понял {'пункты' if name else 'к чему он'}: {escape(_title(ctx.text))}"
    if task_id is None:                                            # not chosen by her yet
        wanted = _words(name)
        fits = [t for t in await deeds.open_tasks(ctx.user_id) if wanted and wanted <= _words(t.title)]
        exact = [t for t in fits if _words(t.title) == wanted]
        fits = exact or fits
        if len(fits) > 1 and ctx.whom is None:
            ctx.whom = Which(name, items, fits)
            return ""
        task_id, name = (str(fits[0].id), fits[0].title) if len(fits) == 1 else ("", name)
    if not task_id:
        created = await deeds.create(user_id=ctx.user_id, title=name, priority=PRIORITY, category="💳 Прочее")
        if not created.ok:
            raise RuntimeError("task not created")
        task_id = created.task_id
        await _wrote(ctx, "task", task_id, name)
    rows = await _lists.add([{"name": i, "group": name, "task_rel": task_id} for i in items], CHECKLIST, NEXUS, ctx.user_id)
    if not rows:
        raise RuntimeError("checklist not written")
    await _wrote(ctx, "checklist", ",".join(r["id"] for r in rows), f"чеклист «{name}»")
    return record_card(", ".join(r["name"] for r in rows), f"чеклист «{name}»")


async def add_to_list(ctx: Ctx, args: Dict[str, Any]) -> str:
    if args.get("list") == "checklist":
        return await checklist(ctx, args)
    have = args.get("list") == "have"
    items, extras = [], {}
    said = f"{ctx.text}\n{ctx.heard}"
    for raw in args.get("items") or []:
        item: Dict[str, Any] = {"name": _title(raw.get("name"))}
        if raw.get("quantity"):
            item["quantity"] = raw["quantity"]
        if not have:
            group, price = _named_group(said, raw.get("group")), _named_price(said, raw.get("price"))
            if group:
                item["group"] = group
            if price:
                item["price_plan"] = price
            if group or price:
                extras[item["name"].casefold()] = (group, price)
        category = await _history(ctx.user_id, item["name"]) or ctx.categories.get(item["name"].casefold(), "")
        if category:
            item["category"] = category
        items.append(item)
    care_card, not_taken = await _care(ctx, [i for i in items if i.get("category") == categories.CARE], have, extras)
    items = [i for i in items if i.get("category") != categories.CARE] + not_taken
    write = mcp_lists.add_inventory if have else mcp_lists.add_shopping
    added, skipped, lost = [], [], []
    for start in range(0, len(items), mcp_lists.ITEMS_MAX):          # a long list in portions: nothing is cut off
        portion = items[start:start + mcp_lists.ITEMS_MAX]
        try:
            res = await asyncio.to_thread(write, ctx.user_id, portion)
        except Exception as e:  # noqa: BLE001
            logger.warning("agent list write failed (%s)", type(e).__name__)
            lost += [i["name"] for i in portion]
            continue
        if res["undo_id"]:
            await _wrote(ctx, "list", res["undo_id"], ", ".join(res["_names"]))
            added += res["_names"]
        skipped += res["skipped_existing"]
    already = "уже есть: " + ", ".join(skipped) if skipped else ""
    if any(name.casefold() in extras for name in skipped):
        already += " (группу и цену не менял)"
    parts = []
    if added:
        of = [extras.get(name.casefold(), ("", None)) for name in added]
        groups = {group for group, _ in of}
        one = next(iter(groups)) if len(groups) == 1 else ""          # one group for all is said once
        names = [_said_of(name, extras, group_said=bool(one)) for name in added]
        where = "в инвентарь" if have else "в покупки" + (f", группа «{one}»" if one else "")
        parts.append(record_card(", ".join(names), where, already))
    elif skipped:
        parts.append(record_card(", ".join(skipped), "уже есть"))
    if not_taken:
        parts.append("Ателье не записало, осталось здесь: " + escape(", ".join(i["name"] for i in not_taken)))
    if care_card:
        parts.append(care_card)
    if lost:
        parts.append(f"{FAILED_MARK} " + escape(", ".join(lost)))
    return "\n".join(parts)


NOT_IN_MEMORY = "В память не записал"
AS_NOTE = "Записать заметкой"
NEW_CARD = "Создать карточку"


@dataclass
class Whom:
    """«О ком это?»: asked once per reply, answered by a button that code carries out (live._chosen)."""
    about: str
    facts: List[str]
    namesakes: List[dict]          # several cards answer to the name; empty: nobody has it
    similar: List[dict]            # names close to it, when nobody has it

    def fallback(self) -> Tuple[str, Dict[str, Any]]:
        return "add_note", {"text": "; ".join(_named(self.about, f) for f in self.facts)}

    def question(self) -> Tuple[str, Dict[str, Optional[dict]]]:
        said = "; ".join(f"«{f}»" for f in self.facts)
        said_about = {"about": self.about, "facts": self.facts}
        choices: Dict[str, Optional[dict]] = {}

        def button(label: str, todo: dict) -> None:
            label = label[:36] if label[:36] not in choices else f"{label[:30]} №{len(choices) + 1}"
            choices[label] = todo

        for c in self.namesakes[:4]:
            cat = c["type"] == "cat"
            who = "" if cat else (c.get("relation") or c.get("who") or "")
            button(f"{'кот ' if cat else ''}{c['name']}" + (f" · {who}" if who else ""),
                   {"what": "fact", **said_about, "cat_id" if cat else "person_id": int(c["id"])})
        for c in self.similar:                                      # a close name is offered first
            button(c["name"], {"what": "fact", "about": c["name"], "facts": self.facts, "person_id": int(c["id"])})
        if not self.namesakes:
            button(NEW_CARD, {"what": "card", **said_about})
        choices[AS_NOTE] = {"what": "fact_note", **self.fallback()[1]}
        ask = (f"с именем «{self.about}» несколько. О ком это: {said}?" if self.namesakes
               else f"карточки «{self.about}» нет. Факт пока не записан: {said}. Создать карточку?")
        return f"{NOT_IN_MEMORY}: {ask}", choices


def _named(about: str, fact: str) -> str:
    """The fact with whom it is about, for where it is kept without a card."""
    return fact if about == "я" or about.casefold() in fact.casefold() else f"{about}: {fact}"


def _whom(user_id: str, about: str, fact: str, candidates: List[dict]) -> Whom:
    namesakes = []
    if pg_people_repo.resolve_mention(user_id, about, fact)[0] or any(c["type"] == "cat" for c in candidates):
        for c in candidates:
            card = {} if c["type"] == "cat" else pg_people_repo.get_person(user_id, int(c["id"])) or {}
            namesakes.append({**c, "relation": card.get("relation"), "who": card.get("about")})
    return Whom(about, [fact], namesakes, [] if namesakes else pg_people_repo.similar(user_id, about))


SPELLED = 0.6                  # how close a word of hers must be to the name the model gave for it


def _as_she_said(user_id: str, about: str, words: str) -> str:
    """The model respells names («Орёз» for «ороза»). When its name is not among her words, the word it was made of is
    taken instead, if exactly one card answers to that word; otherwise the name stays as it is."""
    from core import cats_gate
    said = list(dict.fromkeys(re.findall(r"[\w-]{3,}", words)))
    if about.casefold() in ("я", "кай") or not said or set(norm_forms(about)) & {f for w in said for f in norm_forms(w)}:
        return about
    name = pg_people_repo.plain_name(about)
    for word in difflib.get_close_matches(name, [pg_people_repo.plain_name(w) for w in said], n=3, cutoff=SPELLED):
        cards = pg_people_repo.resolve_mention(user_id, word)[0] + cats_gate.gateway().resolve_cat(user_id, [word])
        if len(cards) == 1:
            return word
    return about


async def remember(ctx: Ctx, args: Dict[str, Any]) -> str:
    fact = _title(args.get("fact"))
    about = str(args.get("about") or "я").strip() or "я"
    ids = {k: args[k] for k in ("person_id", "cat_id") if args.get(k)}          # her choice under «о ком это?»
    if not ids:
        about = await asyncio.to_thread(_as_she_said, ctx.user_id, about, f"{ctx.text}\n{ctx.heard}")
    try:
        res = await mcp_memory.remember(ctx.user_id, fact=fact, about=about, scope=scope(), **ids)
    except mcp_memory.McpMemoryError as e:
        if e.code == "secret":                                    # neither Memory nor a note keeps it
            return memory_secrets.reply(memory_secrets.find(fact) or "секрет")
        if e.code in ("unknown_person", "ambiguous_person") and not ids:
            if ctx.whom is None:
                ctx.whom = await asyncio.to_thread(_whom, ctx.user_id, about, fact, e.candidates or [])
                return ""
            if isinstance(ctx.whom, Whom) and ctx.whom.about.casefold() == about.casefold():     # one question for every fact about this name
                ctx.whom.facts.append(fact)
                return ""
            return f"{NOT_IN_MEMORY}: карточка не выбрана. " + await add_note(ctx, _named(about, fact))
        # the data of a client, a fact Memory does not take: the words are not lost
        return f"{NOT_IN_MEMORY}. " + await add_note(ctx, fact)
    if res["status"] == "unknown":
        return f"{FAILED_MARK} Ателье не ответило, не знаю, записалось ли: {escape(res['fact'])}"
    if res["undo_id"] is not None:                                  # None: the Atelier already had this line
        await _wrote(ctx, "fact", res["undo_id"], res["fact"])
    known = res.get("duplicate") or res.get("updated") and not res.get("merged")
    if res["status"] == "saved" and not known and not res.get("domain"):
        ctx.new_facts.append(res["id"])
    if res.get("proposal_id"):
        ctx.merges.append({"proposal_id": res["proposal_id"], "fact": res["fact"], "old_fact": res["old_fact"]})
    tail = "жду подтверждения" if res["status"] == "pending" else "это уже было" if known else ""
    card = record_card(res["fact"], res["about"], tail)
    # an older fact was changed: she sees what it said, and «Вернуть» brings it back
    was = "было (ушло в историю)" if res.get("replaced") else "дописал к тому, что уже было" if res.get("merged") else ""
    return f"{card}\n{was}: {escape(_title(res['old_fact']), quote=False)}" if was else card


def named_card(user_id: str, pending: Dict[str, Optional[dict]], said: str) -> Optional[dict]:
    """She typed whose fact it is instead of pressing a button → what the button of that card would do."""
    from core import cats_gate
    facts = next((t["facts"] for t in pending.values() if t and t["what"] in ("card", "fact")), None)
    if not facts:
        return None
    for word in [said, *re.findall(r"[\w-]{3,}", said)]:
        people, cats = pg_people_repo.resolve_mention(user_id, word)[0], cats_gate.gateway().resolve_cat(user_id, [word])
        if len(people) + len(cats) == 1:
            who = (people + cats)[0]
            return {"what": "fact", "about": word, "facts": facts, "person_id" if people else "cat_id": int(who["id"])}
    return None


async def new_card(ctx: Ctx, todo: Dict[str, Any]) -> List[str]:
    """Her «Создать карточку»: the card and its facts, by code. A card made meanwhile is used, not doubled."""
    about = todo["about"]
    found = (await asyncio.to_thread(pg_people_repo.resolve_mention, ctx.user_id, about))[0]
    if len(found) == 1:
        card = int(found[0]["id"])
    else:
        card = await asyncio.to_thread(pg_people_repo.create, ctx.user_id, about, [], status="confirmed")
        await _wrote(ctx, "card", card, f"карточка «{about}»")
    return [f"Карточка «{escape(about)}» заведена."] * (not found) + [
        await do(ctx, "remember", {"about": about, "fact": f, "person_id": card}) for f in todo["facts"]]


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
        return f"{FAILED_MARK} {escape(_title(what))}"


class Stays(Exception):
    """The record stays where it is, and why."""


def _checked(outcome: str) -> None:
    if outcome == "changed" or outcome == "changed_since":
        raise Stays("ты уже меняла сама")
    if outcome == "expired":
        raise Stays("срок отмены вышел")
    if outcome == "not_found":
        raise Stays("не нашёл запись")


async def _take_back(user_id: str, kind: str, ref: str, written_at: datetime, tg_id: int = 0) -> int:
    """→ how many things of the record stayed because she changed them."""
    if kind == "task":
        res = await deeds.cancel(ref, user_id=user_id, source="agent")     # no buttons here: a meeting stays
        if not res.ok and res.outcome != deeds.ALREADY:
            raise Stays("дело не убралось")
        if res.meeting_stays:
            raise Stays("дело убрал, встреча осталась")
    elif kind == "note":
        if not await PgNotesRepo().take_back(user_id, ref, written_at):
            _checked("changed")
    elif kind == "list":
        res = await asyncio.to_thread(mcp_lists.undo, user_id, int(ref))
        _checked(res["outcome"])
        return int(res.get("kept") or 0)
    elif kind == "checklist":
        ids = ref.split(",")
        open_ = {i["id"] for i in await _lists.get(CHECKLIST, NEXUS, user_id)}
        await _lists.archive([i for i in ids if i in open_], user_id)
        return len([i for i in ids if i not in open_])                 # ticked off since: she changed them
    elif kind == "care":
        _checked((await asyncio.to_thread(atelier.gateway().undo_write, user_id, int(ref)))["outcome"])
    elif kind == "change":
        from nexus.agent import changes
        if not await changes.take_back(user_id, ref, tg_id=tg_id):
            raise Stays("не получилось вернуть")
    elif kind == "card":
        if not await asyncio.to_thread(pg_people_repo.drop_if_empty, user_id, int(ref)):
            raise Stays("на ней уже есть другое")
    elif kind == "fact":
        _checked((await mcp_memory.undo_write(user_id, int(ref)))["outcome"])
    return 0


async def undo(user_id: str, thought_id: int, tg_id: int = 0, only: int = 0) -> Tuple[List[str], List[str]]:
    """Takes back everything written from the thought (or the one record `only`), once. → (taken back, stayed with the reason)."""
    done, stayed = [], []
    for w in reversed(await agent_repo.take_writes(user_id, thought_id, only)):      # newest first: a later write rests on an earlier
        try:
            kept = await _take_back(user_id, w["kind"], w["ref"], w["created_at"], tg_id)
            done.append(w["label"])
            if kept:
                stayed.append(f"{w['label']}: часть пунктов ты уже меняла сама")
        except Exception as e:  # noqa: BLE001
            logger.warning("agent undo %s failed (%s)", w["kind"], type(e).__name__)
            await agent_repo.put_back(user_id, w["id"])
            stayed.append(f"{w['label']}: {e if isinstance(e, Stays) else 'не получилось'}")
    return done[::-1], stayed[::-1]                                             # in the order they were written
