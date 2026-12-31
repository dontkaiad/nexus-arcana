"""The agent at work (step C2): off unless AGENT_KINDS names at least one kind.

A message waits a few seconds for the next one, the agent plans the whole thought, and either code writes what was planned or
the thought goes the old way as it came. It goes the old way whole when anything in the plan is of a kind not switched on, is
`leave_to_old`, or the agent did not finish: so nothing is written twice and nothing is lost.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from html import escape
from typing import Any, Awaitable, Callable, Dict, List, Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.record_card import say_in_place
from core import faces, llm_budget, llm_fallback, manner, memory_secrets
from core.budget_lines import fixed_line
from core.classifier import about_plan, asks_budget, about_ledger, about_memory, buys_with_price, only_records, plain_money, old_intent, reads_task_by_code
from core.date_extract import parse_when
from core.layout import maybe_convert
from core.link_preview import find_urls
from core.location import get_user_tz
from nexus.agent import plan, ledger, money, changes, act, brain
from nexus.handlers import inbox
from nexus.repos.inbox_repo import SECRET_MARK
from nexus.repos import agent_repo

logger = logging.getLogger("nexus.agent")

WAIT = 7.0                                   # the window of the inbox is 6 seconds
ASKED_WAIT = 2.0                             # one message that is a finished question: an answer is waited for


def finished_question(text: str) -> bool:
    """«?» at the end, or a short message that opens with a question word and does not break off."""
    said = text.strip()
    return said.endswith("?") or brain.is_question(said) and len(said.split()) <= 8 and said[-1] not in ",:;-—…"
KINDS = ("notes", "links", "tasks", "lists", "facts", "questions", "changes", "memory", "money", "debts", "budget")
KIND_OF = {"add_task": "tasks", "add_note": "notes", "add_to_list": "lists", "remember": "facts", "answer": "questions",
           "change": "changes",
           "memory_change": "memory", "set_zone": "memory", "money": "money", "ledger": "debts", "plan": "budget"}
CHANGE_TOOLS = ("change", "memory_change", "set_zone")
CB = "ag"
REPLY_MAX = 3900
PLACES = {"n": ("Заметка", "notes"), "t": ("Дело", "tasks"), "b": ("Купить", "lists"), "a": ("Для Арканы", "notes"),
          "w": ("Ателье", "notes")}

# the question about a page that did not open is answered by code: what each answer does with the note already made
LINK_ANSWERS = {"Почитать": None, "Купить": "b", "Одежда и уход": "w"}

# under words that could not be sorted: each is written by code, without the model (#377)
KEPT = {"b": "🛒 В покупки", "t": "📋 Задача", "n": "📝 Заметка", "m": "🧠 Запомнить"}

# addresses are never «read in the other layout»: with a scheme, or a host followed by a path
_ADDRESS = re.compile(r"(https?://\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S*)", re.I)


def _as_meant(text: str) -> str:
    """The wrong keyboard layout read as meant, around the addresses."""
    return "".join(piece if n % 2 else maybe_convert(piece) for n, piece in enumerate(_ADDRESS.split(text or "")))


def _read_as_meant(thought) -> None:
    """The thought as the agent reads it; the rows stay as the words came."""
    for p in thought.parts:
        p.text = _as_meant(p.text)
    thought.text = "\n".join(p.text for p in thought.parts if p.text)


# Money, a thing done, changing or deleting what is on record: the old way has its own checks for these, and the agent asks
# the same ones (core/classifier.old_intent), with no model call. Beside them, what only the agent has no tool for: writing
# to people and a few money words. A false hit costs nothing but today's behaviour.
_AGENT_ONLY = re.compile(
    r"\b(потрати\w*|заплати\w*|зарплат\w*|долг(а|у|и|ов)?|отложи|бюджет\w*|руб\w*)\b|₽|\b(вычеркни|напиши|отправь|перешли)\b", re.I)


_NOT_MONEY_ACT = re.compile(r"\b(вычеркни|напиши|отправь|перешли)\b", re.I)


def old_by_code(text: str) -> bool:
    if fixed_line(text) and not _NOT_MONEY_ACT.search(text):
        return "budget" not in kinds()    # a fixed line: `plan` with budget on, else the old way; never `money`
    if "money" in kinds() and plain_money(text) and not _NOT_MONEY_ACT.search(text):
        return False                      # an expense or an income: the sum is read by code (nexus/agent/money)
    if "budget" in kinds() and (about_plan(text) or asks_budget(text)) and not _NOT_MONEY_ACT.search(text):
        return False                      # a limit, a one-off spending or the budget screen
    if "debts" in kinds() and about_ledger(text) and not _NOT_MONEY_ACT.search(text):
        return False                      # a debt, a goal or the cushion (nexus/agent/ledger)
    if "lists" in kinds() and buys_with_price(text) and not _NOT_MONEY_ACT.search(text):
        return False                      # a price of a thing to buy: `add_to_list` keeps it, nothing is spent
    if _AGENT_ONLY.search(text or ""):
        return True
    intent = old_intent(text)
    # «сделано», a move or a deletion of a task, a list or a note is the agent's when changes are switched on
    if intent == "change" and about_memory(text):
        return "memory" not in kinds()
    return intent is not None and not ("changes" in kinds() and intent in ("change", "done") and only_records(text))


_old_path: Optional[Callable[..., Awaitable[None]]] = None
_waiting: Dict[int, List[tuple]] = {}
_timers: Dict[int, asyncio.Task] = {}
_holding: set = set()
_running: set = set()


def setup(old_path: Callable[..., Awaitable[None]]) -> None:
    """The bot gives its own path of a message: `old_path(msg, text, user_id)`."""
    global _old_path
    _old_path = old_path


def kinds() -> set:
    asked = {k.strip().lower() for k in os.environ.get("AGENT_KINDS", "").split(",")}
    return asked & set(KINDS)


def enabled() -> bool:
    return bool(kinds()) and inbox.enabled()


def _short(text: str, limit: int = 60) -> str:
    return " ".join(text.split())[:limit]


async def take(msg, text: str, user_id: str) -> bool:
    """True when the message is now the agent's: the caller does nothing more with it."""
    try:
        if not enabled() or not user_id or text.startswith("/"):
            return False
        replied = getattr(msg, "reply_to_message", None)
        if replied and replied.from_user and replied.from_user.is_bot:
            thought = await agent_repo.asked_by_message(user_id, msg.chat.id, replied.message_id)
            if thought is None:
                return False
            _spawn(answer(msg, user_id, thought, text), msg, text)
            return True
        if not await asyncio.to_thread(llm_budget.agent_may_run):     # at the ceiling the agent stops, the bot does not
            return False
    except Exception as e:  # noqa: BLE001
        logger.warning("agent intake failed (%s)", type(e).__name__)
        return False
    chat = msg.chat.id
    _waiting.setdefault(chat, []).append((msg, text, user_id))
    hold = asyncio.get_running_loop().create_task(_hold(user_id, chat, msg.message_id))
    _holding.add(hold)
    hold.add_done_callback(_holding.discard)
    old = _timers.pop(chat, None)
    if old:
        old.cancel()
    alone = len(_waiting[chat]) == 1              # a thought sent in pieces is still waited for whole
    wait = ASKED_WAIT if alone and finished_question(text) else WAIT
    _timers[chat] = asyncio.get_running_loop().create_task(_later(chat, wait))
    return True


async def _hold(user_id: str, chat_id: int, message_id: int) -> None:
    try:
        await inbox.stored(chat_id, message_id)       # the mark must not wait for anything that a restart can outlive
        await agent_repo.hold(user_id, chat_id, message_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent hold failed (%s)", type(e).__name__)


async def _later(chat: int, wait: float) -> None:
    await asyncio.sleep(wait)
    _timers.pop(chat, None)                  # a message sent from here on starts a new wait
    batch = _waiting.pop(chat, [])
    if batch:
        _spawn(run(chat, batch), batch[-1][0], "\n".join(t for _m, t, _u in batch))


def _spawn(coro, msg, words: str) -> None:
    """A failure is never silent: she is told and gets her words back (#566)."""
    async def guarded():
        try:
            await coro
        except Exception as e:  # noqa: BLE001
            logger.warning("agent failed (%s)", type(e).__name__)
            await _failed(msg, words)

    task = asyncio.get_running_loop().create_task(guarded())
    _running.add(task)
    task.add_done_callback(_running.discard)


async def _failed(msg, words: str) -> None:
    try:
        await msg.answer(f"🤡 Не получилось. Твои слова:\n{escape(words)[:REPLY_MAX]}")
    except Exception as e:  # noqa: BLE001
        logger.warning("agent could not say it failed (%s)", type(e).__name__)


async def drain() -> None:
    """Waits for the timers and the work in flight (tests)."""
    while pending := [t for t in (*_holding, *_timers.values(), *_running) if not t.done()]:
        await asyncio.wait(pending)


async def run(chat: int, batch: List[tuple]) -> None:
    """The messages of one wait, grouped by the thought the inbox made of them."""
    await inbox.settled(_holding)
    groups: Dict[Optional[int], List[tuple]] = {}
    for msg, text, user_id in batch:
        groups.setdefault(await _thought_of(user_id, chat, msg.message_id), []).append((msg, text, user_id))
    # «unsorted» until something is written: no later message joins it, and a crash leaves it in the pile. Taken before
    # the pages are waited for: a message sent meanwhile starts its own thought instead of joining this one too late
    taken: Dict[Optional[int], bool] = {}
    for thought_id, held in groups.items():
        try:
            taken[thought_id] = thought_id is not None and await agent_repo.move(
                held[-1][2], thought_id, "unsorted", frm=("new",))
        except Exception as e:  # noqa: BLE001
            logger.warning("agent take failed (%s)", type(e).__name__)
            taken[thought_id] = False
    await inbox.drain()                                   # the pages of the links, which the agent reads
    for thought_id, held in groups.items():
        msg, user_id = held[-1][0], held[-1][2]
        words = "\n".join(t for _m, t, _u in held)
        try:
            if not taken[thought_id]:
                await _old(held)
                continue
            thought = await agent_repo.get(user_id, thought_id)
            ids = {m.message_id for m, _t, _u in held}
            thought.parts = [p for p in thought.parts if p.message_id in ids]
            held = await _without_secrets(thought, held)
            if not held:
                await agent_repo.move(user_id, thought_id, "placed", frm=("unsorted",), result={"status": "secret"})
                continue
            msg, words = held[-1][0], "\n".join(t for _m, t, _u in held)
            _read_as_meant(thought)
            await work(msg, user_id, thought, held)
        except Exception as e:  # noqa: BLE001
            logger.warning("agent thought failed (%s)", type(e).__name__)
            await _failed(msg, words)


async def _without_secrets(thought, held: List[tuple]) -> List[tuple]:
    """A password is read by no model and written nowhere, a note included: she is told, the other messages go on."""
    rest = []
    for msg, text, user_id in held:
        kind = memory_secrets.find(text)
        if kind:
            await msg.answer(memory_secrets.reply(kind))
        else:
            rest.append((msg, text, user_id))
    thought.parts = [p for p in thought.parts if p.text != SECRET_MARK]
    return rest


async def _thought_of(user_id: str, chat: int, message_id: int) -> Optional[int]:
    from nexus.repos import inbox_repo
    try:
        return await inbox_repo.thought_of(user_id, chat, message_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent lookup failed (%s)", type(e).__name__)
        return None


async def _old(held: List[tuple]) -> None:
    """The old way, message by message, as before the agent."""
    for msg, text, user_id in held:
        try:
            await _old_path(msg, text, user_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("old path failed (%s)", type(e).__name__)
            await _failed(msg, text)


def _sensitive(thought) -> bool:
    """A client's words may be in it (ADR-0078): it stays on Claude, and nothing is quoted from it into a rule."""
    return bool((thought.result or {}).get("claude_only")) or any(part.is_foreign for part in thought.parts)


async def _context(msg, user_id: str, thought) -> act.Ctx:
    return act.Ctx(user_id, thought.chat_id, msg.from_user.id, thought.id, thought.text, thought.links or [],
                   await get_user_tz(thought.chat_id), claude_only=_sensitive(thought),
                   spoken_at=thought.parts[0].sent_at if thought.parts else None)


def _bare_link(thought) -> bool:
    rest = thought.text
    for url in find_urls(rest):
        rest = rest.replace(url, "")
    return bool(thought.links) and not rest.strip()


async def work(msg, user_id: str, thought, held: List[tuple]) -> None:
    ctx = await _context(msg, user_id, thought)
    if old_by_code(thought.text) and not await agent_repo.written(user_id, thought.id):
        await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={"status": "old_path"})
        await _old(held)
        return
    if "budget" in kinds() and asks_budget(thought.text):          # a screen, nothing is written and no plan is needed
        from nexus.handlers.finance import start_budget_analysis
        await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={"mode": "live", "status": "budget"})
        await start_budget_analysis(msg, user_id)
        return
    if _bare_link(thought) and "links" in kinds():
        if all(link.get("repeat_of") for link in thought.links):
            await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={"status": "repeat"})
            await msg.answer("Уже есть: эту ссылку ты присылала.")
            return
        if not any(link.get("opened") for link in thought.links):      # closed: no guess and no model
            site = thought.links[0].get("site") or "сайта"
            line = await act.add_note(ctx, f"ссылка с {site}", whole=False)
            await _send(msg, user_id, thought, [line + "\nСтраницу открыть не смог."],
                        question=("Что это?", list(LINK_ANSWERS)), result={"mode": "live", "closed_link": True})
            return
    rules = [r["text"] for r in await agent_repo.list_rules(user_id)]
    ctx.said_at = thought.parts[0].sent_at          # «завтра» of a voice message read later is counted from when it was said
    result = await brain.plan(user_id, thought, tz_offset=ctx.tz_offset, rules=rules, said_at=ctx.said_at)
    await _finish(msg, user_id, thought, ctx, result, held)


def _no_model(result: Dict[str, Any]) -> bool:
    return str(result.get("status", "")).startswith("unavailable")


_REMARK_ON = {"add_task": "task", "add_note": "note", "add_to_list": "list", "remember": "fact"}


def _said_aside(line: str) -> str:
    return f"<i>{escape(line)}</i>" if line else ""


async def _finish(msg, user_id: str, thought, ctx: act.Ctx, result: Dict[str, Any], held: List[tuple],
                  in_place: int = 0) -> None:
    """`held` empty: a thought kept from before is being sorted, and nothing goes the old way for it."""
    if _no_model(result) and not await agent_repo.written(user_id, thought.id) and not reads_task_by_code(thought.text):
        # the old way needs the same model: the words wait and she is asked later (ADR-0075, section 8)
        await _wait(msg, user_id, thought, {"status": "no_model"}, "Модель недоступна, сохранил в «Не разобрано».")
        return
    if result.get("status") == "small_talk" and held:      # a greeting: a word back, nothing is written; «ок» gets a reaction only
        from nexus.handlers.utils import react
        await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={**result, "mode": "live"})
        said = manner.line("nexus", manner.small_talk(thought.text))
        if said:
            await msg.answer(said)
            await faces.show(msg.bot, msg.chat.id, "nexus", manner.small_talk(thought.text))
        else:
            await react(msg, "🤝")
        return
    on = kinds()
    actions = result.get("actions") or []
    needed = {"links" if _bare_link(thought) and a["tool"] == "add_note" else KIND_OF.get(a["tool"], "")
              for a in actions if a["tool"] not in ("ask", "leave_to_old")}
    if any(a["tool"] in CHANGE_TOOLS and not changes.supported(changes.of_call(a["tool"], a.get("input") or {}))
           for a in actions) or any(a["tool"] == "set_zone" for a in actions) and changes.new_zone(ctx)[0] is None:
        needed.add("old way only")
    if any(a["tool"] == "money" for a in actions) and not plain_money("\n".join(filter(None, [thought.text, ctx.heard]))):
        needed.add("old way only")
    if result["status"] != "planned" or not actions or any(a["tool"] == "leave_to_old" for a in actions) or needed - on:
        if await agent_repo.written(user_id, thought.id):
            # part of it is on record already: the old way would write it twice, so the rest is only told
            await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={**result, "status": "partly"})
            said = "\n".join(filter(None, [thought.text, ctx.heard]))
            await msg.answer(f"Остальное не разобрал, ничего больше не записал. Твои слова:\n{escape(said)}"[:REPLY_MAX],
                             reply_markup=await _record_keyboard(user_id, thought.id))
            return
        if result.get("backup") and llm_fallback.claude_down():
            # the old way knows Claude only and would answer «не понял»: the words wait instead
            await _wait(msg, user_id, thought, {"status": "no_model"}, "Это пока не разберу, сохранил в «Не разобрано».")
            return
        if not held:
            await _wait(msg, user_id, thought, {**result, "status": "left"},
                        f"Это сам разобрать не могу, лежит в «Не разобрано»:\n{escape(thought.text)}")
            return
        await agent_repo.move(user_id, thought.id, "placed", frm=("unsorted",), result={**result, "status": "old_path"})
        key = (msg.chat.id, msg.message_id)
        if len(held) == 1 and result["status"] == "planned" and actions and all(a["tool"] == "add_note" for a in actions):
            _spare[key] = (user_id, thought, ctx, result)
        try:
            await _old(held)
        finally:
            _spare.pop(key, None)
        return
    ctx.claude_only, ctx.backup = ctx.claude_only or bool(result.get("claude_only")), bool(result.get("backup"))
    await act.new_categories(ctx, actions)
    ctx.sole_task = sum(a["tool"] == "add_task" for a in actions) == 1
    lines, question, answered, kinds_written = [], None, False, []
    paid = ""
    for a in actions:
        args = a.get("input") or {}
        if a["tool"] == "ask":
            asked = str(args.get("question") or "Куда это?")
            if question:                       # one question under a reply: the second is said, never dropped
                lines.append(escape(f"Отдельно уточни: {asked}"))
            else:
                question = (asked, [str(o) for o in args.get("options") or []][:4])
        elif a["tool"] in CHANGE_TOOLS:
            got = await _changed(ctx, lines, changes.apply(ctx, changes.of_call(a["tool"], args)))
            if got.question and not question:
                question = (got.question, list(got.choices))
                result = {**result, "pending": got.choices}
            elif got.question:
                lines.append(escape(f"Отдельно уточни: {got.question}"))
        elif a["tool"] in ("money", "ledger", "plan"):
            if paid:                      # one record of money per thought: two sums are asked about by the first
                if a["tool"] != paid or paid != "money":
                    said = "Остальное из этого сообщения пришли отдельно."
                    lines += [] if said in lines else [said]
                continue
            paid = a["tool"]
            if a["tool"] == "money":
                calls = [x.get("input") or {} for x in actions if x["tool"] == "money"]
                got = await _changed(ctx, lines, money.apply(ctx, msg, calls))
            else:
                calls = [x.get("input") or {} for x in actions if x["tool"] == a["tool"]]
                got = await _changed(ctx, lines, (ledger if a["tool"] == "ledger" else plan).apply(ctx, msg, calls))
            if got.question and question:
                lines.append(escape(f"Не записал, уточни отдельно: {got.question}"))
            elif got.question:
                question = (got.question, list(got.choices))
                result = {**result, "pending": got.choices}
        elif a["tool"] == "answer":
            answered = True
            lines.append(escape(str(args.get("text") or "")))
        else:
            line = await act.do(ctx, a["tool"], args)
            lines.append(line)
            if not line.startswith(act.NOT_IN_MEMORY):                  # no «учту» under what was not remembered
                kinds_written.append(_REMARK_ON.get(a["tool"], ""))
    if ctx.whom:
        ask, choices = ctx.whom.question()
        if question:                                                    # one question per reply: the fact waits as a note
            tool, todo = ctx.whom.fallback()
            ctx.whom = None
            lines.append(await act.do(ctx, tool, todo))
        else:
            question, result = (ask, list(choices)), {**result, "pending": choices}
        ctx.whom = None
    lines = [line for line in lines if line]
    # one record and nothing else to say: now and then a word of his under it
    if len(lines) == 1 and kinds_written and not question and not any(act.FAILED_MARK in line for line in lines):
        lines[0] = "\n".join(filter(None, [lines[0], _said_aside(manner.remark("nexus", kinds_written[0]))]))
    await _send(msg, user_id, thought, lines, question=question, result=result,
                answered=answered, in_place=in_place)
    await _ask_about_facts(msg, ctx)
    if held:
        await _offer(msg, user_id)


# a note the agent would make while notes are not switched on: (chat, message) → what it takes to write it
_spare: Dict[tuple, tuple] = {}
async def instead_of_question(msg) -> bool:
    """The old way does not know what a thought is and would ask «Что сделать?». The agent has read it already and knows: a note
    is written, with «Вернуть» under it. Small talk never gets here (manner.small_talk). False: nothing was written, the question goes out."""
    user_id, thought, ctx, result = _spare.pop((msg.chat.id, msg.message_id), (None,) * 4)
    if not user_id:
        return False
    try:
        if not await agent_repo.move(user_id, thought.id, "unsorted", frm=("placed",)):
            return False
        ctx.claude_only, ctx.backup = ctx.claude_only or bool(result.get("claude_only")), bool(result.get("backup"))
        lines = [await act.do(ctx, a["tool"], a.get("input") or {}) for a in result["actions"]]
        await _send(msg, user_id, thought, [line for line in lines if line], result=result)
        await _ask_about_facts(msg, ctx)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("agent spare note failed (%s)", type(e).__name__)
        return bool(await agent_repo.written(user_id, thought.id))


def _thoughts(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} мысль"
    return f"{n} мысли" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} мыслей"


def sort_keyboard(n: int, *, later: bool = False) -> InlineKeyboardMarkup:
    row = [_button(f"Разобрать {_thoughts(n)}", "s", 0)]
    return InlineKeyboardMarkup(inline_keyboard=[row + ([_button("Не сейчас", "n", 0)] if later else [])])


async def _offer(msg, user_id: str) -> None:
    """The model answers again: what was kept without it is offered, once."""
    if llm_fallback.claude_down():          # written by the backup: some of what waits still needs Claude
        return
    n = await agent_repo.offer_waiting(user_id)
    if n:
        await msg.answer(f"Модель снова работает. Разобрать {_thoughts(n)}, что ждали?",
                         reply_markup=sort_keyboard(n, later=True))


async def sort_waiting(msg, user_id: str) -> None:
    """Her «Разобрать»: the kept thoughts one by one, each read from the time it was said."""
    if not enabled() or not await asyncio.to_thread(llm_budget.agent_may_run):
        await msg.answer("Разобрать сейчас не могу: агент выключен или на потолке расхода.")
        return
    taken = await agent_repo.take_waiting(user_id)
    for number, thought_id in enumerate(taken):
        try:
            thought = await agent_repo.get(user_id, thought_id)
            _read_as_meant(thought)
            ctx = await _context(msg, user_id, thought)
            ctx.said_at = thought.parts[0].sent_at
            if old_by_code(thought.text):
                await _wait(msg, user_id, thought, {"status": "left"},
                            f"Это сам разобрать не могу, лежит в «Не разобрано»:\n{escape(thought.text)}")
                continue
            rules = [r["text"] for r in await agent_repo.list_rules(user_id)]
            result = await brain.plan(user_id, thought, tz_offset=ctx.tz_offset, rules=rules, said_at=ctx.said_at)
            if _no_model(result):
                for rest in taken[number:]:
                    await agent_repo.move(user_id, rest, "unsorted", frm=("unsorted",), result={"status": "no_model"})
                await msg.answer("Модель снова недоступна, остальное ждёт в «Не разобрано».")
                return
            await _finish(msg, user_id, thought, ctx, result, [])
        except Exception as e:  # noqa: BLE001 — one thought must not stop the others
            logger.warning("agent sort failed (%s)", type(e).__name__)
            await _failed(msg, f"мысль №{thought_id} из «Не разобрано»")


def _button(label: str, *data: Any) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label[:40], callback_data=":".join([CB, *map(str, data)]))


def _record_row(thought_id: int) -> list:
    return [_button("↩️ Вернуть", "u", thought_id), _button("✏️ Изменить", "e", thought_id)]


async def _record_rows(user_id: str, thought_id: int) -> list:
    """Several records of money from one message: a «Вернуть» of its own for each, above the one for all."""
    records = [w for w in await agent_repo.standing(user_id, thought_id)
               if w["kind"] == "change" and json.loads(w["ref"]).get("what") == "money"]
    each = [[_button(f"↩️ {w['label']}", "o", thought_id, w["id"])] for w in records] if len(records) > 1 else []
    return [*each, _record_row(thought_id)]


async def _record_keyboard(user_id: str, thought_id: int) -> Optional[InlineKeyboardMarkup]:
    """«Вернуть» and «Не туда» while something written from the thought still stands."""
    if not await agent_repo.written(user_id, thought_id):
        return None
    return InlineKeyboardMarkup(inline_keyboard=await _record_rows(user_id, thought_id))


async def _send(msg, user_id: str, thought, lines: List[str], *, question=None, result: Optional[dict] = None,
                answered: bool = False, in_place: int = 0) -> None:
    """One reply, made of what was really written; the reaction comes after the write."""
    from nexus.handlers.utils import react
    wrote = bool(await agent_repo.written(user_id, thought.id))
    failed = any(act.FAILED_MARK in line for line in lines)
    rows = []
    text = "\n\n".join(filter(None, lines))[:REPLY_MAX]
    stored = dict(result or {"mode": "live"})
    if question:
        ask, options = question
        text = f"{text}\n\n{escape(ask)}\nМожно кнопкой или ответом на это сообщение.".strip()
        rows = [[_button(o, "a", thought.id, i)] for i, o in enumerate(options)]
        stored.update(question=ask, options=options)
    if wrote:
        rows += await _record_rows(user_id, thought.id)
    sent = await say_in_place(msg, text or manner.line("nexus", "lost"),
                      InlineKeyboardMarkup(inline_keyboard=rows) if rows else None, in_place)
    if not text:
        await faces.show(msg.bot, msg.chat.id, "nexus", "lost")
    if question:
        stored["question_message"] = getattr(sent, "message_id", 0)
    state = "asked" if question else "placed" if lines and not failed else "unsorted"
    await agent_repo.move(user_id, thought.id, state, frm=("unsorted",), result=stored)
    await _link_reply(msg, user_id, thought.id, sent)
    if wrote or answered:
        await react(msg, "✍️" if wrote else "👌")


async def _ask_about_facts(msg, ctx) -> None:
    """Memory is not sure that two facts are one: each pair is asked about in its own message, both facts stand until then."""
    from core import memory_clash, memory_proposal_ui
    for m in ctx.merges:
        try:
            await msg.answer(f"🧠 Похоже на то, что уже записано.\nНовое: <b>{escape(m['fact'])}</b>\nСтарое: "
                             f"{escape(m['old_fact'])}\nОбъединить?"[:REPLY_MAX],
                             reply_markup=memory_proposal_ui.markup({"proposal_id": m["proposal_id"], "ask_merge": True}))
        except Exception as e:  # noqa: BLE001 — both facts are written; only the question is lost
            logger.warning("agent merge question failed (%s)", type(e).__name__)
    for memory_id in ctx.new_facts:                           # «обожаю X» against «не ем Y»
        await memory_clash.ask_under(msg, ctx.user_id, memory_id)
    ctx.merges, ctx.new_facts = [], []


async def _link_reply(msg, user_id: str, thought_id: int, sent) -> None:
    """A reply to this message edits the task it made, as a reply to the old path's card does."""
    try:
        refs = await agent_repo.task_refs(user_id, thought_id)
        if len(refs) != 1:
            return
        from core.message_pages import link_own_message, save_message_page
        from nexus.handlers.tasks import _last_task_set, last_record_set
        last_record_set(msg.from_user.id, "task", refs[0])
        _last_task_set(msg.from_user.id, refs[0])
        await save_message_page(chat_id=msg.chat.id, message_id=getattr(sent, "message_id", 0), page_id=refs[0],
                                page_type="task", bot="nexus")
        await link_own_message(msg.chat.id, msg.message_id, refs[0], "task", "nexus")
    except Exception as e:  # noqa: BLE001 — the record is made; only the reply to it would not find it
        logger.warning("agent reply link failed (%s)", type(e).__name__)


async def answer(msg, user_id: str, thought_id: int, choice: str) -> None:
    """Her answer to the one question, by a button or in words. A second press finds the question closed."""
    if memory_secrets.find(choice):                                     # the question stays open
        await msg.answer(memory_secrets.reply(memory_secrets.find(choice)))
        return
    if not await agent_repo.move(user_id, thought_id, "unsorted", frm=("asked",)):
        return
    thought = await agent_repo.get(user_id, thought_id)
    if await _chosen(msg, user_id, thought, choice):
        return
    asked = (thought.result or {}).get("question", "")
    sensitive = _sensitive(thought)
    site = thought.links[0].get("site") if _bare_link(thought) else None
    what = f"ссылки с {site}" if site else f"«{_short(thought.text)}»"
    if not sensitive:                              # a rule goes into later prompts, the backup's too
        await agent_repo.add_rule(user_id, f"{what} → {_short(choice, 40)}")
    if (thought.result or {}).get("closed_link") and choice in LINK_ANSWERS:
        if LINK_ANSWERS[choice]:
            await place(msg, user_id, thought_id, LINK_ANSWERS[choice], rule=False,
                        in_place=(thought.result or {}).get("question_message") or 0)
        else:
            await agent_repo.move(user_id, thought_id, "placed", frm=("unsorted",), result={"mode": "live"})
            await msg.answer("Оставил заметкой.", reply_markup=await _record_keyboard(user_id, thought_id))
        return
    if not enabled() or not await asyncio.to_thread(llm_budget.agent_may_run):
        await msg.answer(f"Разобрать сейчас не могу: агент выключен или на потолке расхода. Лежит в «Не разобрано»:\n"
                         f"{escape(thought.text)}\nответ: {escape(choice)}"[:REPLY_MAX],
                         reply_markup=await _record_keyboard(user_id, thought_id) or kept_keyboard(thought_id))
        return
    already = await agent_repo.written(user_id, thought_id)
    _read_as_meant(thought)
    ctx = await _context(msg, user_id, thought)
    ctx.heard = choice
    original = thought.text
    done = f"; уже записано, не повторяй: {', '.join(already)}" if already else ""
    thought.text = f"{original}\n(на вопрос «{asked}» ответ: {_short(choice, 200)}{done})"
    rules = [r["text"] for r in await agent_repo.list_rules(user_id)]
    with llm_fallback.allowed(home_only=sensitive):      # her question may quote what a client's card said
        result = await brain.plan(user_id, thought, tz_offset=ctx.tz_offset, rules=rules, asked=True)
    thought.text = original
    await _finish(msg, user_id, thought, ctx, result, [(msg, original, user_id)],
                  in_place=(thought.result or {}).get("question_message") or 0)


async def _changed(ctx: act.Ctx, lines: List[str], doing) -> "changes.Outcome":
    """One change → its line of the reply; a failure is said and nothing else stops for it."""
    try:
        got = await doing
    except Exception as e:  # noqa: BLE001 — only the class: the text of an error may carry her words
        logger.warning("agent change failed (%s)", type(e).__name__)
        got = changes.Outcome(escape(_short(ctx.text)), failed=True)
    if got.line:
        lines.append(f"{act.FAILED_MARK} {got.line}" if got.failed else got.line)
    return got


async def _chosen(msg, user_id: str, thought, choice: str) -> bool:
    """A button under «что именно?» or «удалить?»: done by code, without a model."""
    pending = (thought.result or {}).get("pending") or {}
    todo = pending[choice] if choice in pending else await asyncio.to_thread(act.named_card, user_id, pending, choice)
    if todo is None and choice not in pending:
        return False
    place_of = (thought.result or {}).get("question_message") or 0
    ctx = await _context(msg, user_id, thought)
    lines: List[str] = [] if todo else ["Ничего не менял."]
    result, question = {"mode": "live"}, None
    if todo and todo["what"] == "fact":
        lines += [await act.do(ctx, "remember", {**todo, "fact": f}) for f in todo["facts"]]
    elif todo and todo["what"] == "card":
        lines += await act.new_card(ctx, todo)
    elif todo and todo["what"] == "task_new":
        ctx.sole_task = bool(todo.get("sole"))
        lines.append(await act.do(ctx, "add_task", todo["args"]))
    elif todo and todo["what"] == "checklist":
        lines.append(await act.do(ctx, "add_to_list", {**todo, "list": "checklist",
                                                       "items": [{"name": i} for i in todo["items"]]}))
    elif todo and todo["what"] == "fact_note":
        lines.append(await act.do(ctx, "add_note", todo))
    elif todo:
        if todo["what"] == "money":
            doing = money.run(ctx, msg, todo)
        elif todo["what"] == "plan":
            doing = plan.run(ctx, msg, todo)
        elif todo["what"] == "ledger":
            doing = ledger.ledger_run(ctx, msg, todo, sure=bool(todo.get("sure")))
        else:
            doing = changes.run(ctx, todo, sure=bool(todo.get("sure")))
        got = await _changed(ctx, lines, doing)
        if got.question:
            question, result["pending"] = (got.question, list(got.choices)), got.choices
    await _send(msg, user_id, thought, lines, question=question, result=result, in_place=place_of)
    await _ask_about_facts(msg, ctx)
    return True


def not_all_back(done: List[str], stayed: List[str]) -> str:
    """What an undo took back and what it could not: both are said."""
    gone = [d for d in done if not any(s.startswith(f"{d}:") for s in stayed)]
    head = f"Убрал: {', '.join(gone)}\n" if gone else ""
    return escape(f"{head}Не всё вернулось:\n" + "\n".join(stayed))


async def place(msg, user_id: str, thought_id: int, code: str, *, rule: bool = True, in_place: int = 0) -> None:
    """«Не туда»: what was written is taken back and the words go where she said, by code, without a model."""
    label = PLACES[code][0]
    done, stayed = await act.undo(user_id, thought_id, msg.from_user.id if not msg.from_user.is_bot else msg.chat.id)
    await agent_repo.move(user_id, thought_id, "unsorted", frm=("new", "placed", "asked", "undone", "unsorted"))
    if stayed:
        await msg.answer(f"{not_all_back(done, stayed)}\nПоэтому не перекладываю, мысль в «Не разобрано».",
                         reply_markup=await _record_keyboard(user_id, thought_id))
        return
    thought = await agent_repo.get(user_id, thought_id)
    sensitive = _sensitive(thought)                # before the move below changes what the thought remembers
    _read_as_meant(thought)
    ctx = await _context(msg, user_id, thought)
    line = await _put(ctx, thought, code)
    if rule and not sensitive:
        await agent_repo.add_rule(user_id, f"«{_short(thought.text)}» → {label}")
    await _send(msg, user_id, thought, [line] if line else [], in_place=in_place)
    await _ask_about_facts(msg, ctx)


async def _put(ctx: act.Ctx, thought, code: str) -> str:
    """Her words written where a button says, by code: the line of the reply."""
    if code == "m":
        return await act.do(ctx, "remember", {"about": "я", "fact": thought.text})
    if code == "t":
        ctx.sole_task = True
        when = parse_when(thought.text, ctx.tz_offset)
        line = await act.do(ctx, "add_task", {"title": thought.text, "twin": "ok",
                                             "when_words": thought.text if when["date"] or when["time"] else ""})
    elif code == "b":
        said = thought.text
        if _bare_link(thought):
            said = f"по ссылке с {thought.links[0].get('site') or 'сайта'}"
        items = [{"name": x} for x in re.split(r"[\n,]+", said) if x.strip()]
        if not _bare_link(thought):
            await act.new_categories(ctx, [{"tool": "add_to_list", "input": {"list": "buy", "items": items}}])
        line = await act.do(ctx, "add_to_list", {"list": "buy", "items": items})
    else:
        line = await act.do(ctx, "add_note", {"text": thought.text,
                                             "to": {"a": "arcana", "w": "atelier"}.get(code, "notes")})
    return line


def kept_keyboard(thought_id: int) -> InlineKeyboardMarkup:
    row = [_button(label, "q", thought_id, code) for code, label in KEPT.items()]
    return InlineKeyboardMarkup(inline_keyboard=[row[:2], row[2:]])


async def _wait(msg, user_id: str, thought, result: Dict[str, Any], said: str) -> None:
    """The words stay in «Не разобрано», with the four places under them. The result keeps which messages they were."""
    await agent_repo.move(user_id, thought.id, "unsorted", frm=("unsorted",),
                          result={**result, "parts": [p.message_id for p in thought.parts]})
    await msg.answer(said[:REPLY_MAX], reply_markup=kept_keyboard(thought.id))


async def keep_words(msg, user_id: str, said: str) -> bool:
    """The old way could not sort a message: it goes to the pile and the four places are offered. False: the inbox has no
    words of it, the caller answers as before."""
    try:
        if not inbox.enabled() or not user_id:
            return False
        await inbox.drain()
        thought_id = await _thought_of(user_id, msg.chat.id, msg.message_id)
        if thought_id is None or not await agent_repo.move(user_id, thought_id, "unsorted",
                                                           frm=("new", "placed", "unsorted")):
            return False
        thought = await agent_repo.get(user_id, thought_id)
        mine = [p for p in thought.parts if p.message_id == msg.message_id]
        thought.parts = mine
        if not thought.text.strip() or thought.text == SECRET_MARK:
            return False
        await agent_repo.set_result(user_id, thought_id, {"status": "left", "parts": [msg.message_id]})
        await msg.answer(f"{said}\n{escape(thought.text)}"[:REPLY_MAX], reply_markup=kept_keyboard(thought_id))
        return True
    except Exception as e:  # noqa: BLE001 — the caller still answers
        logger.warning("agent keep failed (%s)", type(e).__name__)
        return False


async def sort_kept(msg, user_id: str, thought_id: int, code: str, *, in_place: int = 0) -> bool:
    """One of the four buttons. The claim is one statement, so a second press writes nothing."""
    if code not in KEPT or not await agent_repo.move(user_id, thought_id, "placed", frm=("unsorted",)):
        return False
    try:
        thought = await agent_repo.get(user_id, thought_id)
        only = (thought.result or {}).get("parts")
        if only:
            thought.parts = [p for p in thought.parts if p.message_id in only]
        _read_as_meant(thought)
        ctx = await _context(msg, user_id, thought)
        line = await _put(ctx, thought, code)
    except Exception:
        await agent_repo.move(user_id, thought_id, "unsorted", frm=("placed",))
        raise
    if act.FAILED_MARK in line:
        await agent_repo.move(user_id, thought_id, "unsorted", frm=("placed",))
        await msg.answer(line, reply_markup=kept_keyboard(thought_id))
        return True
    await agent_repo.set_result(user_id, thought_id, {"mode": "live", "status": "kept", "code": code})
    sent = await say_in_place(msg, line, await _record_keyboard(user_id, thought_id), in_place)
    await _link_reply(msg, user_id, thought_id, sent)
    await _ask_about_facts(msg, ctx)
    from nexus.handlers.utils import react
    await react(msg, "✍️")
    return True


async def sweep(bot) -> int:
    """Thoughts whose reply was lost to a restart: she is told, with her words. Never raises. Also with the agent switched
    off since: a rollback must not forget what it was holding."""
    try:
        if not inbox.enabled():
            return 0
        forgotten = await agent_repo.forgotten()
        for t in forgotten:
            await bot.send_message(t.chat_id, "Не успел разобрать перед перезапуском, лежит в «Не разобрано»:\n"
                                   + escape(t.text)[:REPLY_MAX], reply_markup=kept_keyboard(t.id))
        return len(forgotten)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent sweep failed (%s)", type(e).__name__)
        return 0
