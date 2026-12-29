"""core/follow_up.py — живое сообщение напоминания: повторы, общее сообщение, перенос на завтра, кнопки (#492).

Один код на оба бота. Правила — `core/follow_up_rules.py`; всё про конкретное дело (сделано, перенести, в архив) —
методы `ReminderAdapter`. Состояние лежит в SQLite на сервере (`data/follow_up.db`), а не в чате и не в памяти:
ответ в любом канале меняет запись в PG, и нитка гаснет на ближайшем тике (`core/reminder_scheduler.py:restore`).

Таблицы: `thread` — одно дело без ответа; `card` — одно сообщение (одно или несколько дел) и его копии в чатах;
`journal` — что было отправлено, перенесено и отменено (без названий дел).
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import sqlite3
import time
import uuid
import weakref
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, List, Optional

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from core import desk_push, follow_up_rules as rules
from core.config import config
from core.data_paths import data_db_path
from core.owner_chat import owner_chats
from core.user_manager import get_user_id

logger = logging.getLogger("core.follow_up")

DB_PATH = data_db_path("follow_up.db")
CLOSED = frozenset({"done", "archived"})
_STALE_DAYS = 7
_CARD_DAYS = 45      # карточка живёт дольше нитки: по ней снимают кнопки с прежнего сообщения


# ── хранилище ───────────────────────────────────────────────────────────────
def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS thread (bot TEXT, item_id TEXT, data TEXT, PRIMARY KEY (bot, item_id))")
    con.execute("CREATE TABLE IF NOT EXISTS card (card_id TEXT PRIMARY KEY, bot TEXT, data TEXT, ts REAL)")
    con.execute("CREATE TABLE IF NOT EXISTS journal (ts REAL, bot TEXT, item_id TEXT, event TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS stale (bot TEXT, chat_id INTEGER, message_id INTEGER, ts REAL, "
                "PRIMARY KEY (bot, chat_id, message_id))")
    return con


def _query(sql: str, args: tuple = ()) -> list:
    con = _db()
    try:
        with con:
            return con.execute(sql, args).fetchall()
    finally:
        con.close()


def get_thread(bot: str, item_id: str) -> Optional[dict]:
    rows = _query("SELECT data FROM thread WHERE bot=? AND item_id=?", (bot, str(item_id)))
    return json.loads(rows[0][0]) if rows else None


def threads(bot: str) -> List[dict]:
    return [json.loads(r[0]) for r in _query("SELECT data FROM thread WHERE bot=? ORDER BY rowid", (bot,))]


def put_thread(bot: str, thread: dict) -> None:
    _query("INSERT OR REPLACE INTO thread (bot, item_id, data) VALUES (?,?,?)",
           (bot, thread["id"], json.dumps(thread, ensure_ascii=False)))


def drop_thread(bot: str, item_id: str) -> None:
    _query("DELETE FROM thread WHERE bot=? AND item_id=?", (bot, str(item_id)))


def get_card(card_id: str) -> Optional[dict]:
    rows = _query("SELECT data FROM card WHERE card_id=?", (card_id,))
    return json.loads(rows[0][0]) if rows else None


def put_card(bot: str, card: dict) -> None:
    _query("INSERT OR REPLACE INTO card (card_id, bot, data, ts) VALUES (?,?,?,?)",
           (card["card_id"], bot, json.dumps(card, ensure_ascii=False), time.time()))
    _query("DELETE FROM card WHERE ts < ?", (time.time() - _CARD_DAYS * 86400,))


def log(bot: str, item_id: str, event: str) -> None:
    _query("INSERT INTO journal (ts, bot, item_id, event) VALUES (?,?,?,?)", (time.time(), bot, str(item_id), event))


def reset() -> None:
    for table in ("thread", "card", "journal", "stale"):
        _query(f"DELETE FROM {table}")


# ── вид сообщения ───────────────────────────────────────────────────────────
def _btn(text: str, act: str, item_id: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=f"fu:{act}:{item_id}")


def _short(title: str) -> str:
    return title if len(title) <= 22 else title[:21] + "…"


def _entry_rows(entry: dict, many: bool) -> list:
    i, state = entry["id"], entry["state"]
    if state == "open":
        if many:
            return [[_btn(f"✅ {_short(entry['title'])}", "done", i), _btn("❌ Не сделала", "no", i)]]
        return [[_btn("✅ Сделала", "done", i), _btn("❌ Не сделала", "no", i)], [_btn("⏳ В процессе", "wip", i)]]
    if state == "menu":
        quick = [_btn(label, f"at_{code}", i) for code, label in rules.QUICK]
        last = _btn("Пропустить раз" if entry.get("recurring") else "Не буду делать", "drop", i)
        return [quick[:2], quick[2:], [_btn("Другое время", "other", i), last]]
    if state == "asked":
        return [[_btn("✅ Состоялось", "done", i), _btn("⏰ Перенести", "no", i)], [_btn("Отменилось", "drop", i)]]
    if state == "question":
        return [[_btn("Завтра", "at_tomorrow", i), _btn("На выходных", "at_weekend", i)],
                [_btn("Не буду делать", "drop", i)]]
    if state == "moved":
        return [[_btn("↩️ Вернуть", "back", i)]]
    if state == "confirm":                               # одно нажатие другому человеку ничего не пишет
        return [[_btn("Отменить и сообщить", "tell", i)], [_btn("Оставить", "keep", i)]]
    if state == "dropped":
        return [[_btn(f"↩️ Вернуть: {_short(entry['title'])}" if many else "↩️ Вернуть", "back", i)]]
    return []


def render(card: dict) -> tuple:
    """Карточка → (HTML-текст, клавиатура или None)."""
    entries = card["entries"]
    many = len(entries) > 1
    rows: list = []
    if not many:
        entry = entries[0]
        title = html.escape(entry["title"], quote=False)
        if entry["state"] in ("done", "moved", "dropped"):
            text = entry["line"]
        else:
            text = f"{entry['head']} {title}"
            if entry.get("note"):                        # исходное время в поясе постановки
                text += f" · {entry['note']}"
            if entry.get("line"):
                text += f"\n{entry['line']}"
            ask = {"asked": "Состоялось?", "question": "", "menu": "Когда напомнить?",
                   "confirm": "Отменить запись и сообщить?"}.get(entry["state"], entry["ask"])
            if ask:
                text += f"\n\n{ask}"
    else:
        lines = ["🔔 <b>Ждут ответа:</b>"]
        for entry in entries:
            if entry["state"] in ("done", "moved", "dropped"):
                lines.append(entry["line"])
                continue
            tail = f" — {entry['line']}" if entry.get("line") else ""
            mark = {"asked": " — состоялось?", "confirm": " — отменить запись и сообщить?"}.get(entry["state"], "")
            lines.append(f"• {html.escape(entry['title'], quote=False)}{mark}{tail}")
        text = "\n".join(lines)
    for entry in entries:
        rows.extend(_entry_rows(entry, many))
    return text, (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


# ── отправка и правка ───────────────────────────────────────────────────────
async def _send(flow, targets: list, card: dict, silent: bool = False) -> Any:
    text, kb = render(card)
    card["chats"] = {}
    first = None
    for target in await owner_chats(targets):
        try:
            msg = await flow.bot.send_message(target, text, parse_mode="HTML", reply_markup=kb,
                                              **({"disable_notification": True} if silent else {}))
        except Exception as e:
            logger.warning("send to %s failed: %s", target, type(e).__name__)
            continue
        message_id = getattr(msg, "message_id", 0)
        card["chats"][str(target)] = message_id if isinstance(message_id, int) else 0
        first = first or msg
    return first


# ── сначала компьютер, потом Telegram (ADR-0082) ────────────────────────────
#: `ring` answers this when the reminder rang on the computer and Telegram has nothing yet
HELD: Any = object()
_LIVE = ("open", "asked", "question", "menu", "confirm")


def _desk_payload(card_id: str, entry: dict) -> dict:
    asked = entry["state"] == "asked"
    said = "Состоялось?" if asked else "Срок наступил" if "Дедлайн" in entry["head"] else "Напоминание"
    lines = [x for x in (said, entry.get("line"), entry.get("note")) if x]
    return {"card": card_id, "id": entry["id"], "title": entry["title"], "body": ". ".join(lines), "asked": asked}


async def _owner_of(flow, targets: list) -> Optional[str]:
    """The owner to ring on the computer, None when this bot or this recipient has no such channel."""
    if not flow.adapter.on_desk:
        return None
    try:
        for t in targets:
            user_id = await get_user_id(t) if t in config.allowed_ids else None
            if desk_push.is_on(user_id):
                return user_id
    except Exception as e:  # noqa: BLE001 — then Telegram
        logger.warning("desk: owner not read (%s)", type(e).__name__)
    return None


async def _deliver(flow, targets: list, card: dict, at: datetime) -> Any:
    """On the computer if the owner's browser takes it, else in Telegram. → the message, HELD or None."""
    user_id = await _owner_of(flow, targets)
    if not user_id:
        return await _send(flow, targets, card)
    name = flow.adapter.name
    card.update(chats={}, desk={"at": at.timestamp(), "shown": False, "seen": False})
    put_card(name, card)                                 # the browser may answer before we are back here
    taken = [await desk_push.send(user_id, _desk_payload(card["card_id"], e)) for e in card["entries"]]
    if not all(taken):
        card.pop("desk")
        put_card(name, card)
        return await _send(flow, targets, card)
    card.update(get_card(card["card_id"]) or {})
    for wait in (rules.DESK_SHOWN_SEC, rules.DESK_ANSWER_SEC):
        when = datetime.now(timezone.utc) + timedelta(seconds=wait + 1)
        try:                                             # lost on a restart: the 90 s sweep does the same
            flow.scheduler.add_job(partial(settle, flow), trigger="date", run_date=when,
                                   id=f"desk_{card['card_id']}_{wait}", replace_existing=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("desk: job not set (%s)", type(e).__name__)
    return HELD


def desk_mark(name: str, card_id: str, what: str) -> bool:
    """The browser tells: `shown` (it is on the screen) or `seen` (opened or closed by her, so Telegram stays silent)."""
    card = get_card(card_id)
    if not card or not card.get("desk"):
        return False
    card["desk"][what] = True
    put_card(name, card)
    return True


async def settle(flow, now: Optional[float] = None) -> None:
    """What the computer did not show or she did not answer goes to Telegram, once."""
    if not flow.ready:
        return
    name, now = flow.adapter.name, now or time.time()
    for card_id in dict.fromkeys(t.get("card_id") for t in threads(name)):
        card = get_card(card_id) if card_id else None
        desk = (card or {}).get("desk")
        if not desk or desk["seen"] or now - desk["at"] < (rules.DESK_ANSWER_SEC if desk["shown"] else rules.DESK_SHOWN_SEC):
            continue
        try:
            await _to_chat(flow, card)
        except Exception as e:  # noqa: BLE001 — the next sweep tries again
            logger.error("desk: to chat: %s", type(e).__name__, exc_info=True)


async def _to_chat(flow, card: dict, silent: bool = False) -> Any:
    """A card that lives only on the computer gets its Telegram message."""
    name, ad = flow.adapter.name, flow.adapter
    live = []
    for entry in card["entries"]:
        thread = get_thread(name, entry["id"])
        if not thread or thread.get("card_id") != card["card_id"]:
            continue
        raw = await ad.get(entry["id"])
        if entry["state"] == "moved" or (entry["state"] in _LIVE and raw is not None
                                         and ad.status_of(raw).strip().lower() not in CLOSED):
            live.append((entry["id"], thread))
    fresh = get_card(card["card_id"])                    # a press may have come while the records were read
    if not fresh or not fresh.get("desk"):
        return None
    desk = fresh.pop("desk")
    ids = {i for i, _ in live}
    fresh["entries"] = [e for e in fresh["entries"] if e["id"] in ids and e["state"] in (*_LIVE, "moved")]
    if not fresh["entries"]:
        return None                                      # answered: nothing to say, the sweep closes the thread
    put_card(name, fresh)                                # claimed: a second pass finds no `desk`
    first = await _send(flow, live[0][1]["targets"], fresh, silent)
    after = get_card(card["card_id"]) or fresh
    if first is None:
        after["desk"] = desk
        put_card(name, after)
        return None
    changed = after["entries"] != fresh["entries"]
    after["chats"] = fresh["chats"]
    put_card(name, after)
    if changed:
        await _edit(flow, after)
    for item_id in ids:
        log(name, item_id, "to_chat")
    if len(ids) == 1:
        try:
            await ad.after_sent(live[0][0], first, live[0][1]["title"])
        except Exception as e:  # noqa: BLE001
            logger.warning("after_sent failed: %s", type(e).__name__)
    return first


async def _edit(flow, card: dict) -> None:
    text, kb = render(card)
    for chat_id, message_id in card.get("chats", {}).items():
        try:
            await flow.bot.edit_message_text(text=text, chat_id=int(chat_id), message_id=message_id,
                                             parse_mode="HTML", reply_markup=kb)
        except Exception as e:
            logger.info("edit %s/%s failed: %s", chat_id, message_id, type(e).__name__)


async def _retire(flow, name: str, item_ids: set) -> None:
    """Убрать прежние сообщения этих дел: новое встанет внизу. Из общего сообщения уходят только эти строки."""
    seen: set = set()
    for item_id in item_ids:
        thread = get_thread(name, item_id)
        card = get_card(thread["card_id"]) if thread and thread.get("card_id") else None
        if not card or card["card_id"] in seen:
            continue
        seen.add(card["card_id"])
        card["entries"] = [e for e in card["entries"] if e["id"] not in item_ids]
        if card["entries"]:
            put_card(name, card)
            await _edit(flow, card)
            continue
        for chat_id, message_id in card.get("chats", {}).items():
            try:
                await flow.bot.delete_message(int(chat_id), message_id)
            except Exception as e:
                # Не удалилось (старше 48 часов, сеть): хотя бы снимаем кнопки, чтобы живым было одно сообщение.
                logger.info("delete %s/%s failed: %s", chat_id, message_id, type(e).__name__)
                await _disarm(flow, name, int(chat_id), message_id)


async def _disarm(flow, name: str, chat_id: int, message_id: int) -> None:
    """Снять кнопки с прежнего сообщения. Не вышло из-за сети — повторит ``tick``."""
    try:
        await flow.bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
    except TelegramBadRequest:                            # сообщения уже нет или кнопок на нём нет
        pass
    except Exception as e:
        logger.info("disarm %s/%s failed: %s", chat_id, message_id, type(e).__name__)
        _query("INSERT OR REPLACE INTO stale (bot, chat_id, message_id, ts) VALUES (?,?,?,?)",
               (name, chat_id, message_id, time.time()))
        return
    _query("DELETE FROM stale WHERE bot=? AND chat_id=? AND message_id=?", (name, chat_id, message_id))


def _rezone(thread: dict, tz_offset: int) -> None:
    """Пояс сменился: настенное время нитки переводится в новый (момент тот же)."""
    shift = tz_offset - thread["tz"]
    if not shift:
        return
    for key in ("anchor", "due"):
        if "T" in (thread.get(key) or "") and not thread["recurring"]:  # серия живёт по местным часам: её стена не двигается
            moved = datetime.fromisoformat(thread[key][:16]) + timedelta(hours=shift)
            thread[key] = moved.strftime("%Y-%m-%dT%H:%M")
    zone = timezone(timedelta(hours=tz_offset))
    for key in ("first", "last"):
        thread[key] = datetime.fromisoformat(thread[key]).astimezone(zone).isoformat()
    thread["day"] = thread["last"][:10]                  # счёт звонков — по календарному дню последнего
    thread["tz"] = tz_offset


def _now(tz_offset: int, now: Optional[datetime] = None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=tz_offset)))


async def _due_now(ad, item_id: str, tz_offset: int) -> Optional[str]:
    """The deadline a thing has when it rings: a reminder is wiped once sent, so a later move shows only here."""
    try:
        raw = await ad.get(str(item_id))
        return ad.to_item(raw, tz_offset).deadline_wall if raw is not None else None
    except Exception as e:  # noqa: BLE001 — the ring itself matters more
        logger.warning("due not read: %s", type(e).__name__)
        return None


def _goes_on(item, at: datetime) -> bool:
    """She is at it: the thing has begun and its length is not over. It is asked about at its end."""
    start, now_wall = item.deadline_wall, at.strftime("%Y-%m-%dT%H:%M")
    return bool(item.duration_min) and "T" in start and start[:16] <= now_wall < _ping_wall(item)


async def ring(flow, *, item_id: str, title: str, anchor: str, deadline: bool, targets: list, tz_offset: int,
               recurring: bool, note: str = "", missed: bool = False, now: Optional[datetime] = None) -> Any:
    """Звонок по расписанию пользователя (напоминание или дедлайн). → отправленное сообщение или None."""
    name, ad = flow.adapter.name, flow.adapter
    at = _now(tz_offset, now)
    old = get_thread(name, item_id)
    today = at.strftime("%Y-%m-%d")
    same_day = bool(old) and old.get("day") == today
    # после конца дня (22:00) новый звонок начинает день дела заново, иначе проход сразу подведёт итог
    fresh = not same_day or at >= rules.day_end(datetime.fromisoformat(old["first"]))
    head = "⏰ <b>Дедлайн:</b>" if deadline else "🔔 <b>Напоминание:</b>"
    line = f"Срок был: {rules.when_words(anchor, at.date())}" if missed else ""
    entry = {"id": str(item_id), "title": title, "state": "open", "head": head, "line": line, "note": note,
             "ask": ad.ask_deadline if deadline else ad.ask_reminder, "recurring": recurring}
    await _retire(flow, name, {str(item_id)})
    card = {"card_id": uuid.uuid4().hex[:12], "entries": [entry]}
    first = await _deliver(flow, targets, card, at)
    if first is None:
        return None
    put_card(name, card)
    if first is HELD and deadline:
        await ad.forget_fired(str(item_id))
    put_thread(name, {
        "due": await _due_now(ad, item_id, tz_offset),
        "id": str(item_id), "title": title, "targets": list(targets), "tz": tz_offset, "card_id": card["card_id"],
        "anchor": anchor, "deadline": deadline, "recurring": recurring, "meeting": rules.is_meeting(title),
        "phase": "open", "day": today, "rings": (old["rings"] + 1) if same_day else 1,
        "first": at.isoformat() if fresh else old["first"], "last": at.isoformat(),
        # счётчик «сколько раз переехало» живёт, пока срок тот, на который переехало само
        "moved": old["moved"] if old and old.get("anchor") == anchor else 0,
    })
    log(name, item_id, "sent")
    return first


async def _again(flow, group: List[dict], at: datetime, asked: set) -> None:
    """Повтор: несколько дел без ответа — одним сообщением со своими кнопками у каждого."""
    name, ad = flow.adapter.name, flow.adapter
    entries = []
    for t in group:
        old = get_card(t["card_id"]) or {"entries": []}
        entry = next((e for e in old["entries"] if e["id"] == t["id"]), None)
        entry = dict(entry) if entry else {"id": t["id"], "title": t["title"], "head": "🔔 <b>Напоминание:</b>",
                                           "line": "", "ask": ad.ask_reminder, "recurring": t["recurring"]}
        entry["state"] = "asked" if t["id"] in asked else "open"
        if t["id"] in asked:
            entry["head"], entry["ask"] = "📅", "Состоялось?"
        entries.append(entry)
    await _retire(flow, name, {t["id"] for t in group})
    card = {"card_id": uuid.uuid4().hex[:12], "entries": entries}
    first = await _deliver(flow, group[0]["targets"], card, at)
    if first is None:
        return
    put_card(name, card)
    for t in group:
        today = at.strftime("%Y-%m-%d")                     # не больше трёх в КАЛЕНДАРНЫЙ день
        t.update(card_id=card["card_id"], rings=t["rings"] + 1 if t["day"] == today else 1, day=today,
                 last=at.isoformat(),
                 phase="asked" if t["id"] in asked else "open")
        put_thread(name, t)
        log(name, t["id"], "repeated" if len(group) == 1 else "merged")
    if len(group) == 1 and first is not HELD:
        try:
            await ad.after_sent(group[0]["id"], first, group[0]["title"])
        except Exception as e:
            logger.warning("after_sent failed: %s", type(e).__name__)


async def _set_entry(flow, thread: dict, state: str, line: str = "") -> None:
    card = get_card(thread.get("card_id", ""))
    if not card:
        return
    for entry in card["entries"]:
        if entry["id"] == thread["id"]:
            entry["state"] = state
            if line or state == "open":
                entry["line"] = line or entry.get("line", "")
    put_card(flow.adapter.name, card)
    await _edit(flow, card)


async def _end_day(flow, thread: dict, item, at: datetime) -> None:
    """День прошёл без ответа. Без звонка: правится уже висящее сообщение."""
    name, ad = flow.adapter.name, flow.adapter
    title = html.escape(thread["title"], quote=False)
    # серию двигает движок, а дело с дедлайном впереди позвонит в срок само: строка и кнопки остаются
    ahead = not thread["deadline"] and _ping_wall(item) > at.strftime("%Y-%m-%dT%H:%M")
    if thread["recurring"] or (ahead and not thread["meeting"]):
        thread["phase"] = "rest"
    elif thread["meeting"] or await ad.keeps_its_time(item.raw):
        thread["phase"] = "asked"
        await _set_entry(flow, thread, "asked")
    elif thread["moved"] >= rules.MOVES_BEFORE_QUESTION:
        thread["phase"] = "question"
        await _set_entry(flow, thread, "question", f"Уже {thread['moved']} раза переезжало. Ещё нужно?")
    else:
        wall = rules.next_day_wall(thread["anchor"], at)
        before = {"reminder": item.reminder_wall, "deadline": item.deadline_wall}
        wrote = {"deadline": wall} if thread["deadline"] else {"reminder": wall}
        if thread["deadline"]:
            await ad.move(item, None, wall, thread["tz"])
            await flow.schedule_deadline_check(thread["targets"][0], thread["title"], wall, thread["id"],
                                               thread["tz"], recipients=thread["targets"],
                                               duration_min=item.duration_min)
        else:
            later = bool(item.deadline_wall) and wall[:10] > item.deadline_wall[:10]
            if later:
                wrote["deadline"] = wall
            await ad.move(item, wall, wall if later else None, thread["tz"])
            await flow.schedule_reminder(thread["targets"][0], thread["title"], wall, thread["id"], thread["tz"],
                                         recipients=thread["targets"])
        thread.update(phase="moved", moved=thread["moved"] + 1, anchor=wall, before=before, wrote=wrote)
        await _set_entry(flow, thread, "moved", f"➡️ {title} — {ad.said('перенёс', 'перенесла')} на {rules.when_words(wall, at.date())}")
        log(name, thread["id"], "moved")
    put_thread(name, thread)
    if thread["phase"] in ("asked", "question"):
        log(name, thread["id"], thread["phase"])
    card = get_card(thread.get("card_id", ""))
    if thread["phase"] != "rest" and card and card.get("desk"):      # she saw it only on the computer: the question of the
        await _to_chat(flow, card, silent=True)                       # evening and «Вернуть» need a message to live in


async def tick(flow, now: Optional[datetime] = None) -> None:
    """Один проход по делам без ответа. Зовётся из periodic re-arm движка."""
    if not flow.ready:
        return
    name, ad = flow.adapter.name, flow.adapter
    for chat_id, message_id in _query("SELECT chat_id, message_id FROM stale WHERE bot=?", (name,)):
        await _disarm(flow, name, chat_id, message_id)
    due: dict = {}                                       # чаты владельца → [(нитка, действие)]
    idle: dict = {}
    for t in threads(name):
        try:
            zone = await ad.current_tz(t["targets"][0])
            if zone is not None and zone != t["tz"]:
                _rezone(t, zone)
                put_thread(name, t)
            at = _now(t["tz"], now)
            raw = await ad.get(t["id"])
            shown = html.escape(t["title"], quote=False)
            if t["phase"] == "dropped":                  # «Вернуть» живёт до конца дня
                if at.strftime("%Y-%m-%d") != t["dropped"] or raw is None or ad.status_of(raw).strip().lower() != "archived":
                    await _close(flow, t, t["line"], "kept_dropped")
                continue
            if raw is None or ad.status_of(raw).strip().lower() in CLOSED:
                await _close(flow, t, f"✅ {shown} — уже закрыто", "elsewhere")
                continue
            item = ad.to_item(raw, t["tz"])
            current = item.deadline_wall if t["deadline"] else item.reminder_wall
            # Разовое напоминание движок сам обнуляет после отправки: пустая колонка значит «убрали» только у дедлайна
            # и у ещё не прозвеневшего переноса
            if not current and not t["recurring"] and (t["deadline"] or t["phase"] == "moved"):
                await _close(flow, t, f"🚫 {shown} — время убрано, осталось в списке", "elsewhere")
                continue
            if current and not _same_wall(current, t["anchor"]) and current[:16] > at.strftime("%Y-%m-%dT%H:%M"):
                # перенесли в другом месте — это и есть ответ
                await _close(flow, t, f"⏰ {shown} — перенесено на {rules.when_words(current, at.date())}", "elsewhere")
                continue
            due_wall = item.deadline_wall
            if (not current and not t["deadline"] and t.get("due") and due_wall and not _same_wall(due_wall, t["due"])
                    and due_wall[:16] > at.strftime("%Y-%m-%dT%H:%M")):
                await _close(flow, t, f"⏰ {shown} — перенесено на {rules.when_words(due_wall, at.date())}", "elsewhere")
                continue
            if at - datetime.fromisoformat(t["last"]) > timedelta(days=_STALE_DAYS):
                # забываем — и кнопки снимаем, иначе они потом врут «уже закрыто»
                await _close(flow, t, f"🕸 {shown} — без ответа неделю, осталось в списке", "stale")
                continue
            if await ad.is_muted(raw, t["tz"]):
                continue
            # звонок по расписанию сегодня ещё впереди (дедлайн или следующий раз серии) — под него место оставляем
            now_wall, end_wall = at.strftime("%Y-%m-%dT%H:%M"), at.strftime("%Y-%m-%dT23:59")
            ahead = any("T" in w and now_wall < w[:16] <= end_wall for w in (item.reminder_wall, _ping_wall(item)))
            if t["recurring"] and not ahead and "T" in item.reminder_wall:
                # следующий раз серии в базе появится только когда придёт: считаем, выпадает ли он на сегодня
                from core.reminder_scheduler import next_cycle_due
                ahead = next_cycle_due(item.repeat, item.repeat_time, item.reminder_wall, t["tz"],
                                       datetime.fromisoformat(f"{end_wall}:00{at.isoformat()[-6:]}"), series=item.series)
            limit = rules.MAX_RINGS - 1 if ahead else rules.MAX_RINGS
            rung = t["rings"] if t["day"] == at.strftime("%Y-%m-%d") else min(t["rings"], 1)   # вчерашние не в счёт
            action = rules.decide(limit=limit, phase=t["phase"], meeting=t["meeting"], rings=rung,
                                  first_ring=datetime.fromisoformat(t["first"]),
                                  last_ring=datetime.fromisoformat(t["last"]), now=at)
            # встреча с временем впереди ещё не состоялась: ни «Состоялось?», ни итога дня
            if t["meeting"] and not t["deadline"] and item.deadline_wall[:16] > at.strftime("%Y-%m-%dT%H:%M"):
                action = "wait" if action in ("ask_happened", "end_day") else action
            if not t["deadline"] and not t["meeting"] and _goes_on(item, at):
                continue
            key = tuple(t["targets"])
            if action == "end_day":
                await _end_day(flow, t, item, at)
            elif action in ("ring", "ask_happened"):
                due.setdefault(key, []).append((t, action))
            elif (t["phase"] == "open" and not t["meeting"] and rung < limit
                  and not rules.is_quiet(at) and at - datetime.fromisoformat(t["last"]) >= timedelta(minutes=30)):
                idle.setdefault(key, []).append(t)
        except Exception as e:
            logger.error("tick %s: %s", t.get("id"), type(e).__name__, exc_info=True)
    await settle(flow, now.timestamp() if now else None)
    for key, pairs in due.items():
        group = [t for t, _ in pairs] + idle.get(key, [])
        asked = {t["id"] for t, action in pairs if action == "ask_happened"}
        await _again(flow, group, _now(group[0]["tz"], now), asked)


# ── кнопки ──────────────────────────────────────────────────────────────────
#: замок на дело: двойное нажатие идёт двумя задачами сразу. Живёт, пока его держат или ждут.
_locks: "weakref.WeakValueDictionary[tuple, asyncio.Lock]" = weakref.WeakValueDictionary()


async def press(flow, *, act: str, item_id: str, tg_id: int, chat_id: int, tz_offset: int,
                now: Optional[datetime] = None) -> str:
    """Нажатие кнопки под напоминанием. → короткий ответ на callback. Модель не вызывается."""
    lock = _locks.setdefault((flow.adapter.name, str(item_id)), asyncio.Lock())
    async with lock:                                     # второе нажатие видит уже сделанное первым
        return await _press(flow, act=act, item_id=item_id, tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset, now=now)


async def _press(flow, *, act: str, item_id: str, tg_id: int, chat_id: int, tz_offset: int,
                 now: Optional[datetime]) -> str:
    name, ad = flow.adapter.name, flow.adapter
    at = _now(tz_offset, now)
    thread = get_thread(name, item_id)
    if not thread:                                       # нитки нет (старое сообщение): смотрим на само дело
        raw = await ad.get(item_id)
        if raw is None or ad.status_of(raw).strip().lower() in CLOSED:
            return "Это уже закрыто"
        if act != "done":
            return "Это старое сообщение — напиши, что сделать с делом"
        item = ad.to_item(raw, tz_offset)
        await ad.complete(item_id, item.title, tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset)
        log(name, item_id, "done")
        return ad.said("✅ Отметил", "✅ Отметила")
    title = html.escape(thread["title"], quote=False)
    if thread["phase"] == "dropped":
        if act != "back":
            return "Уже убрано"
        return await _undrop(flow, thread, at, tg_id)
    if act in ("no", "wip"):                             # «в процессе» — статус уже стоит, вопрос тот же: когда
        await _set_entry(flow, thread, "menu")
        return "Когда напомнить?"
    if act == "done":
        line = await ad.complete(item_id, thread["title"], tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset)
        await _close(flow, thread, line, "done")
        return "✅"
    if act == "drop":
        if thread["recurring"]:
            await _close(flow, thread, f"⏭ {title} — пропускаем этот раз", "skipped")
            return "Пропускаем"
        if await ad.booking_ahead(item_id):
            await _set_entry(flow, thread, "confirm")
            return "Сначала вопрос"
        return await _drop(flow, thread, at, tg_id)
    if act == "tell":
        return await _drop(flow, thread, at, tg_id, tell=True)
    if act == "keep":                                    # ничего не меняем: ни дело, ни запись
        await _set_entry(flow, thread, thread["phase"] if thread["phase"] in ("asked", "question") else "open",
                         "Запись оставлена.")
        return ad.said("Оставил", "Оставила")
    if act == "other":
        ad.ask_time(tg_id, item_id, thread["title"])
        thread.update(phase="open", rings=rules.MAX_RINGS, first=at.isoformat(), last=at.isoformat(),
                      day=at.strftime("%Y-%m-%d"))               # больше не звоним, итог дня остаётся
        put_thread(name, thread)
        await _set_entry(flow, thread, "open", "Напиши, когда напомнить: «в пятницу в 12», «через 3 часа».")
        return "Жду время"
    if act == "back":
        before = thread.get("before") or {}
        raw = await ad.get(item_id)
        if raw is None or not before:
            return "Вернуть уже нечего"
        item = ad.to_item(raw, thread["tz"])
        wrote = thread.get("wrote") or {}
        now_walls = {"reminder": item.reminder_wall, "deadline": item.deadline_wall}
        if any(not _same_wall(now_walls[k], v) for k, v in wrote.items()):  # после переноса дело правили: та правка новее
            await _close(flow, thread, f"✏️ {title} — время уже поменяли, оставляю как есть", "elsewhere")
            return "Время уже поменяли"
        flow.remove_jobs(item_id)
        await ad.move(ad.to_item(raw, tz_offset), (before.get("reminder") or None) if "reminder" in wrote else None,
                      (before.get("deadline") or None) if "deadline" in wrote else None, tz_offset)
        if "reminder" in wrote and not before.get("reminder"):
            await ad.clear_reminder(item_id)
        was = before.get("deadline") if thread["deadline"] else before.get("reminder")
        thread.update(phase="open", anchor=was or thread["anchor"], moved=max(thread["moved"] - 1, 0),
                      rings=rules.MAX_RINGS, day=at.strftime("%Y-%m-%d"), first=at.isoformat(), last=at.isoformat(),
                      before=None)
        thread["phase"] = "returned"                    # само больше не переносится и не звонит
        put_thread(name, thread)
        await _set_entry(flow, thread, "open", ad.said("Вернул как было.", "Вернула как было."))
        log(name, item_id, "undone")
        return ad.said("Вернул", "Вернула")
    if act.startswith("at_"):
        choice = act[3:]
        clock = thread["anchor"][11:16]
        if choice == "weekend":
            day = at.date() + timedelta(days=(5 - at.weekday()) % 7 or 7)
            wall = f"{day.isoformat()}T{clock or '12:00'}"
        else:
            wall = rules.quick_wall(choice, at, clock)
        flow.remove_jobs(item_id)
        extra = await ad.snooze(item_id, thread["title"], wall, tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset)
        line = f"⏰ {title} — напомню {rules.when_words(wall, at.date())}"
        await _close(flow, thread, f"{line}\n{extra}" if extra else line, "snoozed")
        return ad.said("Перенёс", "Перенесла")
    return ""


async def _drop(flow, thread: dict, at: datetime, tg_id: int, tell: bool = False) -> str:
    """Убрать дело, оставив под тем же сообщением «Вернуть» до конца дня."""
    name, ad = flow.adapter.name, flow.adapter
    title = html.escape(thread["title"], quote=False)
    note = await ad.cancel_booking(thread["id"]) if tell else ""     # сначала запись: не вышло — дело остаётся
    if note is None:
        await _set_entry(flow, thread, "confirm", "Не получилось отменить запись.")
        return "Не получилось отменить запись"
    flow.remove_jobs(thread["id"])
    raw = await ad.get(thread["id"])
    if raw is not None and ad.status_of(raw).strip().lower() == "archived":     # cancelled elsewhere meanwhile
        await _close(flow, thread, f"🗑 {title} — уже отменено" + (f"\n{note}" if note else ""), "kept_dropped")
        return "Уже отменено"
    undo = await ad.archive(thread["id"], tg_id=tg_id)
    line = f"🗑 {title} — не буду делать" + (f"\n{note}" if note else "")
    prev = {k: v for k, v in thread.items() if k not in ("prev", "undo", "line", "dropped", "told")}
    thread.update(phase="dropped", prev=prev, undo=undo, line=line, dropped=at.strftime("%Y-%m-%d"), told=bool(note))
    put_thread(name, thread)
    await _set_entry(flow, thread, "dropped", line)
    log(name, thread["id"], "dropped")
    return ad.said("Убрал", "Убрала")


async def _undrop(flow, thread: dict, at: datetime, tg_id: int) -> str:
    """Вернуть убранное: статус и сроки — как были, задания — заново."""
    name, ad = flow.adapter.name, flow.adapter
    item_id = thread["id"]
    raw = await ad.get(item_id)
    if at.strftime("%Y-%m-%d") != thread["dropped"] or raw is None or ad.status_of(raw).strip().lower() != "archived":
        await _close(flow, thread, thread["line"], "kept_dropped")
        return "Вернуть уже нечего"
    await ad.unarchive(item_id, thread["undo"], tg_id=tg_id)
    back = dict(thread["prev"])
    item = ad.to_item(await ad.get(item_id), back["tz"])
    first = datetime.fromisoformat(back["first"])
    back.update(rings=rules.MAX_RINGS, day=at.strftime("%Y-%m-%d"), last=at.isoformat(),   # сегодня больше не звоним
                first=at.isoformat() if at >= rules.day_end(first) else back["first"])
    put_thread(name, back)
    targets = back["targets"]
    if "T" in item.reminder_wall:                        # прошедшее время движок сам не поставит
        await flow.schedule_reminder(targets[0], back["title"], item.reminder_wall, item_id, back["tz"],
                                     recipients=targets)
    if item.deadline_wall:
        await flow.schedule_deadline_check(targets[0], back["title"], item.deadline_wall, item_id, back["tz"],
                                           recipients=targets, duration_min=item.duration_min)
    state = back["phase"] if back["phase"] in ("asked", "question") else "open"
    line = ad.said("Вернул как было.", "Вернула как было.")
    if thread.get("told"):
        line += " Запись остаётся отменённой: сообщение уже ушло."
    await _set_entry(flow, back, state, line)
    log(name, item_id, "undone")
    return ad.said("Вернул", "Вернула")


async def drop_old(flow, *, item_id: str, title: str, tg_id: int, chat_id: int, message_id: int, tz_offset: int,
                   now: Optional[datetime] = None) -> str:
    """«Не буду делать» под сообщением, отправленным до живых напоминаний: тот же путь с тем же вопросом и «Вернуть»."""
    name, ad = flow.adapter.name, flow.adapter
    if not get_thread(name, item_id):
        at = _now(tz_offset, now)
        card = {"card_id": uuid.uuid4().hex[:12], "chats": {str(chat_id): message_id}, "entries": [
            {"id": str(item_id), "title": title, "state": "open", "head": "🔔 <b>Напоминание:</b>", "line": "",
             "note": "", "ask": ad.ask_reminder, "recurring": False}]}
        put_card(name, card)
        put_thread(name, {"id": str(item_id), "title": title, "targets": [chat_id], "tz": tz_offset,
                          "card_id": card["card_id"], "anchor": "", "deadline": False, "recurring": False,
                          "meeting": rules.is_meeting(title), "phase": "open", "day": at.strftime("%Y-%m-%d"),
                          "rings": rules.MAX_RINGS, "first": at.isoformat(), "last": at.isoformat(), "moved": 0})
    return await press(flow, act="drop", item_id=item_id, tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset, now=now)


def _ping_wall(item) -> str:
    """Когда позвонит дедлайн: с заданной длительностью — в конце дела (как ставит движок)."""
    wall = item.deadline_wall
    if "T" not in wall or not item.duration_min:
        return wall[:16]
    end = datetime.fromisoformat(wall[:16]) + timedelta(minutes=item.duration_min)
    return end.strftime("%Y-%m-%dT%H:%M")


def _same_wall(a: str, b: str) -> bool:
    """Одно и то же настенное время; дата без часа сравнивается по дате."""
    n = min(len(a), len(b), 16)
    return bool(n) and a[:n] == b[:n]


async def _close(flow, thread: dict, line: str, event: str) -> None:
    drop_thread(flow.adapter.name, thread["id"])
    await _set_entry(flow, thread, "done", line)
    log(flow.adapter.name, thread["id"], event)


def make_follow_up_router(flow, tz_of) -> Router:
    """Роутер кнопок `fu:` — фабрика, потому что один Router нельзя подключить двум ботам."""
    router = Router()

    @router.callback_query(F.data.startswith("fu:"))
    async def on_press(call: CallbackQuery) -> None:
        _, act, item_id = call.data.split(":", 2)
        try:
            tz = int(await tz_of(call.from_user.id))
            answer = await press(flow, act=act, item_id=item_id, tg_id=call.from_user.id,
                                 chat_id=call.message.chat.id, tz_offset=tz)
        except Exception as e:
            logger.error("press %s %s: %s", act, item_id, type(e).__name__, exc_info=True)
            await call.answer("⚠️ Не получилось, попробуй ещё раз", show_alert=True)
            return
        await call.answer(answer)

    return router
