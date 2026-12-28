"""Симулятор напоминаний (#492): настоящие диспетчеры, движок, репозитории и Postgres; поддельные Telegram, часы и планировщик.

Один сценарий — один бот, несколько дел и несколько недель подставного времени. Действия случайные, зерно сохраняется:
``run_scenario(world, seed)`` повторяет сценарий ровно. Проверки (инварианты) идут после каждого шага; нарушение — это
``Violation(rule, seed, detail)``, сценарий продолжается.

Отказы Telegram: удалить сообщение старше 48 часов нельзя; правка и удаление иногда падают; сеть пропадает до отправки;
отправка доходит, а ответ нет; процесс умирает сразу после отправки.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import count
from typing import Any, Optional

from aiogram import Bot, Router
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageReplyMarkup, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, InlineKeyboardMarkup, Message, Update, User
from sqlalchemy import event, text

OWNERS = (700000001, 700000002)
STRANGER = 999999999
OWNER_ID = "sim-owner"
UTC = timezone.utc
START = datetime(2026, 11, 16, 6, 0, tzinfo=UTC)


class SimCrash(BaseException):
    """Процесс умер посреди отправки: не ловится ``except Exception``."""


@dataclass
class Violation:
    rule: str
    seed: int
    detail: str


@dataclass
class Msg:
    chat: int
    mid: int
    text: str
    kb: Optional[InlineKeyboardMarkup]
    at: datetime
    deleted: bool = False

    def item_ids(self) -> set:
        if self.deleted or not self.kb:
            return set()
        out = set()
        for row in self.kb.inline_keyboard:
            for b in row:
                m = re.match(r"fu:\w+:(\d+)$", b.callback_data or "")
                if m:
                    out.add(m.group(1))
        return out


@dataclass
class Send:
    chat: int
    text: str
    at: datetime
    origin: str          # 'job' | 'restore' | 'tick' | 'reply'
    ring: bool           # новое сообщение с кнопками напоминания
    local: datetime = None   # настенное время пользователя в момент отправки
    acked: bool = True       # бот узнал, что дошло (False: ответ потерялся или процесс умер)


class Telegram:
    """Сообщения всех чатов и отказы."""

    def __init__(self):
        self.reset(random.Random(0))

    def reset(self, rng: random.Random) -> None:
        self.rng = rng
        self.messages: dict = {}
        self.sends: list = []
        self.answers: list = []
        self._mid = count(1000)
        self.faults = 0.0           # вероятность отказа на вызов
        self.tz = 3
        self.fault_log: list = []   # (kind, at, item ids)
        self.origin = "reply"
        self.delete_blocked: set = set()

    def now(self) -> datetime:
        return datetime.now(UTC)

    def add(self, chat: int, text_: str, kb) -> Msg:
        m = Msg(chat, next(self._mid), text_, kb, self.now())
        self.messages[(chat, m.mid)] = m
        return m

    def fault(self, kind: str) -> bool:
        return self.faults > 0 and self.rng.random() < self.faults

    def note(self, kind: str, ids) -> None:
        self.fault_log.append((kind, self.now(), set(ids)))


def _ids_of(kb) -> set:
    return Msg(0, 0, "", kb, START).item_ids()


class FakeSession(BaseSession):
    def __init__(self, tg: Telegram):
        super().__init__()
        self.tg = tg

    async def close(self) -> None:
        pass

    async def stream_content(self, *a, **kw):  # pragma: no cover
        yield b""

    async def make_request(self, bot, method, timeout=None):
        tg = self.tg
        await asyncio.sleep(0)
        if isinstance(method, SendMessage):
            ids = _ids_of(method.reply_markup) if isinstance(method.reply_markup, InlineKeyboardMarkup) else set()
            if tg.fault("net"):
                tg.note("net_send", ids)
                raise TelegramNetworkError(method=method, message="network is down")
            kb = method.reply_markup if isinstance(method.reply_markup, InlineKeyboardMarkup) else None
            m = tg.add(int(method.chat_id), method.text, kb)
            tg.sends.append(Send(m.chat, m.text, m.at, tg.origin, bool(ids),
                                 m.at.astimezone(timezone(timedelta(hours=tg.tz)))))
            if tg.fault("lost"):
                tg.note("lost_response", ids)
                tg.sends[-1].acked = False
                raise TelegramNetworkError(method=method, message="response lost")
            if tg.fault("crash") and tg.origin != "reply" and tg.rng.random() < 0.5:
                tg.note("crash", ids)
                for sent in tg.sends:                       # ни один чат этой отправки бот не записал
                    if m.at - sent.at < timedelta(seconds=2) and sent.text == m.text:
                        sent.acked = False
                raise SimCrash()
            return self._message(bot, m)
        if isinstance(method, (EditMessageText, EditMessageReplyMarkup)):
            m = tg.messages.get((int(method.chat_id), method.message_id))
            ids = m.item_ids() if m else set()
            if tg.fault("edit"):
                tg.note("edit_failed", ids)
                raise TelegramNetworkError(method=method, message="edit failed")
            if not m or m.deleted:
                raise TelegramBadRequest(method=method, message="message to edit not found")
            kb = method.reply_markup
            new_text = getattr(method, "text", None) or m.text
            if new_text == m.text and kb == m.kb:
                raise TelegramBadRequest(method=method, message="message is not modified")
            m.text, m.kb = new_text, kb
            return self._message(bot, m)
        if isinstance(method, DeleteMessage):
            m = tg.messages.get((int(method.chat_id), method.message_id))
            if tg.fault("delete"):
                tg.note("delete_failed", m.item_ids() if m else set())
                raise TelegramNetworkError(method=method, message="delete failed")
            if not m or m.deleted:
                raise TelegramBadRequest(method=method, message="message to delete not found")
            if tg.now() - m.at > timedelta(hours=48):
                raise TelegramBadRequest(method=method, message="message can't be deleted for everyone")
            m.deleted = True
            return True
        if isinstance(method, AnswerCallbackQuery):
            tg.answers.append(method.text or "")
            return True
        return True

    def _message(self, bot, m: Msg) -> Message:
        return Message(message_id=m.mid, date=m.at, chat=Chat(id=m.chat, type="private"), text=m.text,
                       reply_markup=m.kb, from_user=User(id=1, is_bot=True, first_name="bot")).as_(bot)


class Jobs:
    """Планировщик вместо APScheduler: задания в памяти, стреляет симулятор."""

    def __init__(self):
        self.jobs: dict = {}

    def add_job(self, func, trigger=None, run_date=None, id=None, replace_existing=False, **kw):
        self.jobs[id] = (run_date, func)

    def remove_job(self, job_id):
        del self.jobs[job_id]


# ── мир: база, боты, диспетчеры ─────────────────────────────────────────────
class World:
    def __init__(self, clock):
        self.clock = clock                 # freezegun factory
        self.tg = Telegram()
        self.errors: list = []
        self._update = count(1)
        self._prepare_db()
        self._prepare_bots()

    def _prepare_db(self) -> None:
        from core.db import get_engine
        self.engine = get_engine()
        with self.engine.begin() as c:
            c.execute(text("CREATE SCHEMA IF NOT EXISTS sim"))
            c.execute(text("CREATE TABLE IF NOT EXISTS sim.clock (t timestamptz)"))
            c.execute(text("DELETE FROM sim.clock"))
            c.execute(text("INSERT INTO sim.clock VALUES (:t)"), {"t": START})
            c.execute(text("CREATE OR REPLACE FUNCTION sim.now() RETURNS timestamptz LANGUAGE sql STABLE "
                           "AS 'SELECT t FROM sim.clock'"))
            for n, tg_id in enumerate(OWNERS):
                c.execute(text("DELETE FROM core_identity WHERE tg_id=:t"), {"t": tg_id})
                c.execute(text("INSERT INTO core_identity (notion_id,user_id,tg_id,name,role,perm_nexus,perm_arcana,"
                               "perm_finance) VALUES (:n,:u,:t,'Кай','owner',true,true,true)"),
                          {"n": f"sim-{n}", "u": OWNER_ID, "t": tg_id})

        def _path(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("SET search_path = sim, pg_catalog, public")
            cur.close()
            dbapi_conn.commit()

        self._listener = _path
        event.listen(self.engine, "connect", _path)
        self.engine.dispose()

    def close(self) -> None:
        from core import follow_up
        from core.config import config
        from core.booking import owner_cancel
        follow_up.tick = self._tick
        owner_cancel.notify_friend, self.tasks._notify_friend_via_zarya = self._notify
        config.allowed_ids[:] = self._allowed
        event.remove(self.engine, "connect", self._listener)
        self.engine.dispose()
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM core_identity WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM owner_settings WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM booking WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM tasks WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM works WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DROP SCHEMA sim CASCADE"))

    def _prepare_bots(self) -> None:
        from core import user_manager
        from core.config import config
        self._allowed = list(config.allowed_ids)
        config.allowed_ids[:] = list(OWNERS)
        user_manager._user_cache.clear()
        import arcana.bot as arcana_bot
        import nexus.handlers.tasks as tasks
        import nexus.nexus_bot as nexus_bot
        self.tasks = tasks
        self.arcana_bot = arcana_bot
        self.jobs = {"nexus": Jobs(), "arcana": Jobs()}
        nexus = Bot("123456789:ABCdefGHIjklMNOpqrsTUVwxyz012345678", session=FakeSession(self.tg))
        for router in vars(arcana_bot).values():   # модульный роутер подключается к одному диспетчеру: другой тест мог занять
            if isinstance(router, Router):
                router._parent_router = None
        dp_a, arcana = arcana_bot.create_dp_and_bot()
        arcana.session = FakeSession(self.tg)
        self.bots = {"nexus": nexus, "arcana": arcana}
        self.dps = {"nexus": nexus_bot.dp, "arcana": dp_a}
        tasks._bot, tasks._scheduler = nexus, self.jobs["nexus"]
        arcana_bot.arcana_reminder_flow.init(arcana, self.jobs["arcana"])
        self.flows = {"nexus": tasks._flow, "arcana": arcana_bot.arcana_reminder_flow}
        from core import follow_up
        self._tick = real = follow_up.tick

        async def tick(flow, now=None):
            outer, self.tg.origin = self.tg.origin, "repeat"
            try:
                await real(flow, now)
            finally:
                self.tg.origin = outer

        follow_up.tick = tick

        from core.booking import owner_cancel
        self.told: list = []                   # что ушло другу от имени Зари
        self._notify = (owner_cancel.notify_friend, tasks._notify_friend_via_zarya)

        async def notify(b, message, **kw):
            self.told.append((b.id, message))
            return True

        owner_cancel.notify_friend = tasks._notify_friend_via_zarya = notify

    # ── часы ────────────────────────────────────────────────────────────────
    def set_time(self, moment: datetime) -> None:
        self.clock.move_to(moment)
        with self.engine.begin() as c:
            c.execute(text("UPDATE sim.clock SET t = :t"), {"t": moment})


# ── дело глазами симулятора ─────────────────────────────────────────────────
@dataclass
class Item:
    id: str
    title: str
    kind: str                     # one | daily | meeting | both | deadline
    created: datetime
    touched: bool = False         # пользователь хоть раз что-то сделал с этим делом
    closed_at: Optional[datetime] = None
    epoch: int = 0                # растёт на каждом действии пользователя


@dataclass
class Row:
    reminder: Optional[datetime]
    deadline: Optional[datetime]
    status: str


TITLES = ("полить фикус", "разобрать почту", "оплатить интернет", "принять витамины", "вынести коробки",
          "позвонить мастеру", "написать Тучке", "забрать заказ")
MEETINGS = ("встреча с Пончиком", "созвон с Рыжиком", "приём у ветеринара", "собеседование")


class Scenario:
    def __init__(self, world: World, seed: int):
        self.w = world
        self.seed = seed
        self.rng = random.Random(seed)
        self.bot_name = "nexus" if self.rng.random() < 0.65 else "arcana"
        self.items: dict = {}
        self.violations: list = []
        self.trace: list = []
        self.tz = 3
        self.now = START + timedelta(days=self.rng.randrange(14), minutes=self.rng.randrange(24 * 60))
        self.faulty = self.rng.random() < 0.45
        self.stats = {"steps": 0, "rings": 0, "presses": 0, "restarts": 0}
        self._n = count(1)

    # ── низкий уровень ──────────────────────────────────────────────────────
    def bad(self, rule: str, detail: str) -> None:
        if not any(v.rule == rule for v in self.violations):
            self.violations.append(Violation(rule, self.seed, detail + " | " + " ; ".join(self.trace[-8:])))

    def log(self, what: str) -> None:
        local = self.now.astimezone(timezone(timedelta(hours=self.tz)))
        self.trace.append(f"{local:%d.%m %H:%M} {what}")

    def wall(self, moment: datetime) -> str:
        return moment.astimezone(timezone(timedelta(hours=self.tz))).strftime("%Y-%m-%dT%H:%M")

    @property
    def flow(self):
        return self.w.flows[self.bot_name]

    @property
    def jobs(self) -> Jobs:
        return self.w.jobs[self.bot_name]

    def rows(self) -> dict:
        if self.bot_name == "nexus":
            q = ("SELECT t.id, t.reminder, t.deadline, s.code AS status FROM tasks t "
                 "JOIN task_status s ON s.id=t.status_id WHERE t.user_id=:u")
        else:
            q = ("SELECT w.id, w.reminder, w.deadline, s.code AS status FROM works w "
                 "JOIN work_status s ON s.id=w.status_id WHERE w.user_id=:u")
        with self.w.engine.connect() as c:
            return {str(r.id): Row(r.reminder, r.deadline, r.status.lower())
                    for r in c.execute(text(q), {"u": OWNER_ID})}

    def closed(self, row: Row) -> bool:
        return row.status in ("done", "archived")

    async def guarded(self, origin: str, coro_fn) -> None:
        """Выполнить системный шаг; смерть процесса посреди отправки — перезапуск."""
        self.w.tg.origin = origin
        try:
            await coro_fn()
        except SimCrash:
            self.log("процесс умер после отправки")
            await self.restart()
        finally:
            self.w.tg.origin = "reply"

    async def restart(self) -> None:
        self.stats["restarts"] += 1
        self.jobs.jobs.clear()
        from core import location, user_manager
        user_manager._user_cache.clear()
        location._tz_offsets.clear()
        location._tz_cached_at.clear()
        self.log("перезапуск")
        await self.guarded("restore", lambda: self.flow.restore(periodic=False))

    async def step_system(self, moment: datetime) -> None:
        """Время дошло до ``moment``: созревшие задания, затем периодический проход."""
        self.now = moment
        self.w.set_time(moment)
        before = self.rows()
        sent = len(self.w.tg.sends)
        for job_id, (run_date, func) in sorted(self.jobs.jobs.items(), key=lambda kv: kv[1][0]):
            if run_date <= moment and self.jobs.jobs.get(job_id, (None, None))[1] is func:
                del self.jobs.jobs[job_id]
                await self.guarded("job", func)
        await self.guarded("tick", lambda: self.flow.restore(periodic=True))
        self.stats["steps"] += 1
        self.check_after_system(before, self.w.tg.sends[sent:])

    def candidates(self) -> list:
        """Ближайшие моменты, когда системе есть что решать."""
        from core import follow_up
        out = [run for run, _ in self.jobs.jobs.values() if run]
        threads = follow_up.threads(self.flow.adapter.name)
        if threads:
            local = self.now.astimezone(timezone(timedelta(hours=self.tz)))
            for hour, minute in ((9, 1), (19, 1), (22, 1)):
                at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
                out.append(at if at > local else at + timedelta(days=1))
            for t in threads:
                last = datetime.fromisoformat(t["last"])
                out += [last + timedelta(minutes=31), last + timedelta(minutes=61)]
        return [c for c in out if c > self.now]

    async def advance(self, until: datetime) -> None:
        while self.now < until:
            nxt = min(self.candidates() + [until, self.now + timedelta(hours=12)])
            if nxt <= self.now:
                nxt = self.now + timedelta(seconds=90)
            await self.step_system(min(nxt + timedelta(seconds=1), until) if nxt < until else until)

    # ── проверки ────────────────────────────────────────────────────────────
    def check_after_system(self, before: dict, sends: list) -> None:
        tg = self.w.tg
        rows = self.rows()
        local_tz = timezone(timedelta(hours=self.tz))
        for s in sends:
            if not s.ring:
                continue
            self.stats["rings"] += 1
            local = s.local
            # 'repeat' — повтор или общее сообщение от самого бота; звонки по времени пользователя идут из job и restore
            if s.origin == "repeat" and (local.hour >= 22 or local.hour < 9):
                self.bad("night", f"повтор в {local:%H:%M} местного: {s.text[:60]!r}")
        for item in self.items.values():
            row = rows.get(item.id)
            if row is None:
                self.bad("lost", f"дело {item.title} пропало из базы")
                continue
            old = before.get(item.id)
            if old and not self.closed(old) and self.closed(row):
                self.bad("closed_itself", f"{item.title}: статус {row.status} без действия пользователя")
            if item.closed_at:
                if any(item.title in s.text and s.ring for s in sends):
                    self.bad("closed_rings", f"{item.title} закрыто, а звонит")
            if item.kind == "meeting" and old and not self.closed(row):
                for name in ("reminder", "deadline"):
                    a, b = getattr(old, name), getattr(row, name)
                    if a and b and a != b:
                        self.bad("meeting_moved", f"{item.title}: {name} {a} → {b}")
        self.check_one_live()
        self.check_ring_cap()
        self.check_followed_up(sends)

    def check_one_live(self) -> None:
        tg = self.w.tg
        live: dict = {}
        for m in tg.messages.values():
            for item_id in m.item_ids():
                live.setdefault((m.chat, item_id), []).append(m)
        for (chat, item_id), msgs in live.items():
            if len(msgs) < 2 or item_id not in self.items:
                continue
            # сообщение, про которое бот не знает (ответ не дошёл, процесс умер, правка/удаление упали), — вне его власти
            first = min(m.at for m in msgs)
            if any(item_id in ids and at >= first - timedelta(seconds=5) for _, at, ids in tg.fault_log):
                continue
            self.bad("two_live", f"{self.items[item_id].title}: {len(msgs)} живых сообщения в чате {chat}: "
                                 + " / ".join(m.text[:40].replace(chr(10), ' ') for m in msgs))

    def check_followed_up(self, sends: list) -> None:
        """Без брони обычное дело не уходит в «Состоялось?», а только что пришедший звонок не теряет кнопки."""
        from core import follow_up
        threads = follow_up.threads(self.flow.adapter.name)
        for t in (threads.values() if isinstance(threads, dict) else threads):
            if t["phase"] == "asked" and not t["meeting"]:
                self.bad("not_moved", f"{t['title']}: вместо переноса спросили «Состоялось?»")
        if len(self.w.tg.fault_log) != getattr(self, "_faults_seen", 0):
            self._faults_seen = len(self.w.tg.fault_log)
            return
        for s_ in sends:
            if not s_.ring:
                continue
            for item in self.items.values():
                if item.title in s_.text and not item.closed_at and not self.closed(self.rows()[item.id]) \
                        and not any(item.title in m.text for m, _ in self.buttons()):
                    self.bad("mute_ring", f"{item.title}: звонок пришёл и сразу остался без кнопок")

    def check_ring_cap(self) -> None:
        local_tz = timezone(timedelta(hours=self.tz))
        per: dict = {}
        for s in self.w.tg.sends:
            if not s.ring:
                continue
            for item in self.items.values():
                if item.title in s.text:
                    day = s.local.date()
                    per.setdefault((item.id, item.epoch_at(s.at), s.chat, day), []).append(s)
        for (item_id, _, chat, day), sends in per.items():
            if len(sends) <= 3:
                continue
            if sum(x.acked for x in sends) <= 3:          # лишние бот не мог сосчитать: ответа он не получил
                self.stats["extra_after_lost_reply"] = self.stats.get("extra_after_lost_reply", 0) + 1
                continue
            if any(item_id in ids and at.astimezone(local_tz).date() == day for _, at, ids in self.w.tg.fault_log):
                continue
            self.bad("ring_cap", f"{self.items[item_id].title}: {len(sends)} звонков за {day}: "
                     + ", ".join(f"{s.local:%H:%M}/{s.origin}" for s in sends))

    # ── действия пользователя ───────────────────────────────────────────────
    def touch(self, item_id: str) -> None:
        item = self.items.get(item_id)
        if item:
            item.touched = True
            item.epochs.append(self.now + timedelta(seconds=5))     # звонок того же прохода был ДО действия

    async def create(self) -> None:
        kind = self.rng.choice(("one", "one", "daily", "meeting", "both", "deadline"))
        base = self.rng.choice(MEETINGS if kind == "meeting" else TITLES)
        title = f"{base} q{next(self._n)}"
        local_tz = timezone(timedelta(hours=self.tz))
        when = self.now + timedelta(minutes=self.rng.choice((5, 40, 90, 300, 700, 1500, 4000)))
        if self.rng.random() < 0.2:          # вокруг полуночи и тихих часов
            local = when.astimezone(local_tz)
            when = local.replace(hour=self.rng.choice((21, 23, 0, 8)), minute=self.rng.choice((0, 30, 55, 59)))
            if when <= self.now:
                when += timedelta(days=1)
        when = when.replace(second=0, microsecond=0)
        deadline = None
        if kind == "both":
            deadline = when + timedelta(minutes=self.rng.choice((60, 180, 400, 1440)))
        if kind == "deadline":
            deadline, when = when, None
        repeat = "Ежедневно" if kind == "daily" else "Нет"
        rtime = when.astimezone(local_tz).strftime("%H:%M") if kind == "daily" else None
        if self.bot_name == "nexus":
            from core.repos.pg_tasks_repo import PgTasksRepo
            props: dict = {"Задача": {"title": [{"text": {"content": title}}]},
                           "Статус": {"status": {"name": "Not started"}},
                           "🪪 Пользователи": {"relation": [{"id": OWNER_ID}]}}
            if when:
                props["Напоминание"] = {"date": {"start": when.astimezone(local_tz).isoformat()}}
            if deadline:
                props["Дедлайн"] = {"date": {"start": deadline.astimezone(local_tz).isoformat()}}
            repo = PgTasksRepo()
            item_id = await repo.create("", props)
            if kind == "daily":
                await repo.set_props(item_id, {"Повтор": {"select": {"name": repeat}},
                                               "Время повтора": {"rich_text": [{"text": {"content": rtime}}]}})
        else:
            from arcana.repos.pg_works_repo import PgWorksRepo
            repo = PgWorksRepo()
            item_id = await repo.create(title, deadline=deadline, user_id=OWNER_ID, repeat=repeat, repeat_time=rtime,
                                        tz_offset=self.tz)
            if when:
                await repo.set_reminder(item_id, when, OWNER_ID)
        self.items[item_id] = Item(item_id, title, kind, self.now)
        if kind == "meeting" and self.rng.random() < 0.6:       # встреча с другом по записи
            from core.booking import repo as bookings
            start = when + timedelta(hours=self.rng.choice((0, 3, 26, 80)))
            b = await bookings.create_booking(user_id=OWNER_ID, context="friends", start_at=start,
                                              end_at=start + timedelta(hours=1), status="confirmed",
                                              requester_tg_id=STRANGER)
            key = "nexus_task_id" if self.bot_name == "nexus" else "arcana_work_id"
            await bookings.set_booking_link(b.id, user_id=b.user_id, **{key: str(item_id)})
            self.booked[str(item_id)] = (b.id, start)
            self.stats["bookings"] = self.stats.get("bookings", 0) + 1
        self.log(f"создано {kind} {title} напоминание={when and self.wall(when)} срок={deadline and self.wall(deadline)}")
        await self.flow.arm(item_id, title, chat_id=OWNERS[0], tz_offset=self.tz,
                            reminder_wall=self.wall(when) if when else None,
                            deadline_wall=self.wall(deadline) if deadline else None, recipients=list(OWNERS))

    def buttons(self) -> list:
        out = []
        for m in self.w.tg.messages.values():
            if m.deleted or not m.kb:
                continue
            for row in m.kb.inline_keyboard:
                for b in row:
                    if (b.callback_data or "").startswith("fu:"):
                        out.append((m, b.callback_data))
        return out

    async def feed(self, update: Update) -> None:
        try:
            await self.w.dps[self.bot_name].feed_update(self.w.bots[self.bot_name], update)
        except TelegramNetworkError:           # не ушёл сам ответ об ошибке: aiogram в проде только пишет это в журнал
            pass

    async def feed_press(self, m: Msg, data: str, user: int) -> None:
        call = CallbackQuery(
            id=str(next(self.w._update)), chat_instance="1", data=data,
            from_user=User(id=user, is_bot=False, first_name="Кай"),
            message=Message(message_id=m.mid, date=m.at, chat=Chat(id=m.chat, type="private"), text=m.text,
                            reply_markup=m.kb))
        await self.feed(Update(update_id=next(self.w._update), callback_query=call))

    def snapshot(self) -> tuple:
        from core import follow_up
        return (json.dumps({k: str(v) for k, v in self.rows().items()}, sort_keys=True),
                json.dumps(follow_up.threads(self.flow.adapter.name), sort_keys=True),
                tuple((m.chat, m.mid, m.text, m.deleted) for m in self.w.tg.messages.values()))

    async def press(self) -> None:
        buttons = self.buttons()
        if not buttons:
            return
        newest = max(m.at for m, _ in buttons)
        fresh = [x for x in buttons if x[0].at == newest]
        m, data = self.rng.choice(fresh if self.rng.random() < 0.75 else buttons)     # иногда старая кнопка
        _, act, item_id = data.split(":", 2)
        item = self.items.get(item_id)
        if not item:
            return
        roll = self.rng.random()
        if roll < 0.08:                                       # чужой
            before = self.snapshot()
            self.log(f"чужой жмёт {act} {item.title}")
            await self.feed_press(m, data, STRANGER)
            if self.snapshot() != before:
                self.bad("stranger", f"чужое нажатие {act} что-то изменило")
            return
        user = m.chat
        self.stats["presses"] += 1
        before_rows = self.rows()
        answers = len(self.w.tg.answers)
        moved_from = None
        if act == "back":
            from core import follow_up
            thread = follow_up.get_thread(self.flow.adapter.name, item_id)
            moved_from = thread and thread["phase"] != "dropped" and thread.get("before")   # у убранного «Вернуть» — про удаление
        double = roll < 0.25
        from core import follow_up
        thread = follow_up.get_thread(self.flow.adapter.name, item_id)
        told = len(self.w.told)
        dropped_from = self.dropped.get(item_id)
        self.log(f"нажатие{' дважды' if double else ''} {act} {item.title}")
        self.touch(item_id)
        if double:
            await asyncio.gather(self.feed_press(m, data, user), self.feed_press(m, data, user))
        else:
            await self.feed_press(m, data, user)
        rows = self.rows()
        row = rows.get(item_id)
        got = self.w.tg.answers[answers:]
        if any("Не получилось" in a for a in got):
            self.bad("press_error", f"{act}: {got}")
        if row is None:
            self.bad("lost", f"после {act} дело пропало")
            return
        if act != "tell" and len(self.w.told) != told:
            self.bad("friend_told", f"«{act}» написало другу: {self.w.told[told:]}")
        self.stats["told"] = self.stats.get("told", 0) + len(self.w.told) - told
        if len(self.w.told) - told > 1:
            self.bad("friend_told_twice", f"{item.title}: {len(self.w.told) - told} сообщения за нажатие")
        booked = self.booked.get(item_id)
        if act == "drop" and booked and booked[1] > self.now and not self.closed(before_rows[item_id]) \
                and self.closed(row) and self.booking_status(booked[0]) == "confirmed":
            self.bad("silent_drop", f"{item.title}: убрано одним нажатием, а запись впереди")
        if act in ("drop", "tell") and not self.closed(before_rows[item_id]) and row.status.lower() == "archived":
            old = before_rows[item_id]
            self.dropped[item_id] = (old.status, old.reminder, old.deadline)
            self.stats["drops"] = self.stats.get("drops", 0) + 1
        if act == "back" and thread and thread["phase"] == "dropped" and row.status.lower() != "archived":
            now_ = (row.status, row.reminder, row.deadline)
            if dropped_from and now_ != dropped_from:
                self.bad("undrop", f"{item.title}: было {dropped_from}, вернулось {now_}")
            item.closed_at = None
            self.stats["undrops"] = self.stats.get("undrops", 0) + 1
        if self.closed(row) and not item.closed_at:
            item.closed_at = self.now
        if act == "done" and item.kind == "daily" and "✅" in got and before_rows[item_id].reminder:
            # «Сделала» уводит просроченное или сегодняшнее на «после сегодня» (#375): дальше завтра — сдвинули дважды
            local = timezone(timedelta(hours=self.tz))
            old, new = before_rows[item_id].reminder, row.reminder or before_rows[item_id].reminder
            limit = max(old.astimezone(local).date(), self.now.astimezone(local).date()) + timedelta(days=1)
            if new.astimezone(local).date() > limit:
                self.bad("series_skipped", f"«Сделала»{' дважды' if double else ''} увело серию с {old} на {new}")
        if act == "back" and moved_from and any(a.startswith("Вернул") for a in got):
            from core.date_extract import dt_to_local_wall
            for name, col in (("reminder", row.reminder), ("deadline", row.deadline)):
                want = moved_from.get(name) or ""
                have = dt_to_local_wall(col, self.tz) if col else ""
                if want[:16] != have[:len(want[:16])] or (not want and have):
                    self.bad("undo", f"«Вернуть»: {name} было {want!r}, стало {have!r}")
        if act == "other" and self.rng.random() < 0.8:
            await self.reply_text(item, user)
        self.check_one_live()

    async def reply_text(self, item: Item, user: int) -> None:
        phrase = self.rng.choice(("в пятницу в 12:00", "завтра в 10:00", "через 3 часа", "сегодня в 23:30"))
        self.log(f"ответ текстом «{phrase}»")
        message = Message(message_id=next(self.w._update), date=self.now, chat=Chat(id=user, type="private"),
                          text=phrase, from_user=User(id=user, is_bot=False, first_name="Кай"))
        await self.feed(Update(update_id=next(self.w._update), message=message))

    async def app_edit(self) -> None:
        """То же дело правят из приложения: запись в базе и (как у приложения в процессе Nexus) перепланирование."""
        open_items = [i for i in self.items.values() if not i.closed_at]
        if not open_items:
            return
        item = self.rng.choice(open_items)
        op = self.rng.choice(("reschedule", "done", "archive", "clear", "rename"))
        row = self.rows()[item.id]
        if op == "rename" or (op == "clear" and item.kind == "daily"):
            return
        self.log(f"из приложения: {op} {item.title}")
        self.touch(item.id)
        new = (self.now + timedelta(hours=self.rng.choice((2, 26, 80)))).replace(second=0, microsecond=0)
        if self.bot_name == "nexus":
            from core.repos.pg_tasks_repo import PgTasksRepo
            repo = PgTasksRepo()
            if op == "done":
                await repo.set_status(item.id, "Done", (await repo.retrieve_for_job(item.id)).user_id)
            elif op == "archive":
                await repo.set_archived(item.id, (await repo.retrieve_for_job(item.id)).user_id)
            elif op == "clear":
                await repo.set_props(item.id, {"Дедлайн": {"date": None}, "Напоминание": {"date": None}})
            else:
                key = "Напоминание" if row.reminder or not row.deadline else "Дедлайн"
                await repo.set_props(item.id, {key: {"date": {"start": new.isoformat()}}})
        else:
            from arcana.repos.pg_works_repo import PgWorksRepo
            repo = PgWorksRepo()
            if op in ("done", "archive"):
                await repo.set_status(item.id, "done" if op == "done" else "archived", OWNER_ID)
            elif op == "clear":
                await repo.clear_dates(item.id, OWNER_ID)
            elif row.reminder or not row.deadline:
                await repo.reschedule_cycle(item.id, OWNER_ID, reminder=new)
            else:
                await repo.reschedule_cycle(item.id, OWNER_ID, deadline=new)
        if op in ("done", "archive"):
            item.closed_at = self.now
        if op == "clear":
            item.kind = "cleared"
        if self.bot_name == "nexus":                       # приложение живёт в процессе Nexus и снимает задания само
            self.flow.remove_jobs(item.id)
        await self.advance(self.now + timedelta(seconds=91))   # периодический проход в проде идёт раз в 90 секунд

    async def change_tz(self) -> None:
        from core.location import set_user_location
        self.tz = self.rng.choice((-4, 0, 2, 3, 5, 7, 9))
        self.w.tg.tz = self.tz
        for item_id in self.items:               # «сегодня» сменилось: счёт звонков за день начинается заново
            self.items[item_id].epochs.append(self.now + timedelta(seconds=5))   # звонок того же прохода — ещё старый пояс
        self.log(f"пояс {self.tz:+d}")
        await set_user_location(OWNERS[0], offset=self.tz, user_id=OWNER_ID)

    async def restart_twice(self) -> None:
        await self.restart()
        sent = len(self.w.tg.sends)
        faults, self.w.tg.faults = self.w.tg.faults, 0.0
        before_faults = len(self.w.tg.fault_log)
        await self.restart()
        self.w.tg.faults = faults
        again = [s for s in self.w.tg.sends[sent:] if s.ring]
        if again and len(self.w.tg.fault_log) == before_faults and not self.recent_fault():
            self.bad("restart_rings", f"повторный запуск позвонил ещё раз: {again[0].text[:60]!r}")

    def recent_fault(self) -> bool:
        return any(self.now - at < timedelta(hours=1) for _, at, _ in self.w.tg.fault_log)

    # ── сценарий целиком ────────────────────────────────────────────────────
    async def run(self) -> None:
        await self.reset()
        horizon = self.now + timedelta(days=self.rng.choice((2, 3, 5, 8, 12, 30)))
        await self.create()
        actions = 0
        while self.now < horizon and actions < 28:
            actions += 1
            gap = self.rng.choice((2, 10, 30, 70, 200, 600, 1500, 3000))
            await self.advance(min(horizon, self.now + timedelta(minutes=gap)))
            self.w.tg.faults = 0.25 if self.faulty and self.rng.random() < 0.3 else 0.0
            roll = self.rng.random()
            if roll < 0.46:
                await self.press()
            elif roll < 0.60 and len(self.items) < 4:
                await self.create()
            elif roll < 0.70:
                await self.app_edit()
            elif roll < 0.76:
                await self.change_tz()
            elif roll < 0.83:
                await self.restart_twice()
            elif roll < 0.87:                                   # бот лежал
                down = timedelta(hours=self.rng.choice((3, 14, 30, 70)))
                self.log(f"бот лежал {down}")
                self.now += down
                self.w.set_time(self.now)
                await self.restart()
        await self.settle()

    async def settle(self) -> None:
        """Отказы кончились, пользователь молчит неделю: ничего не должно потеряться."""
        self.w.tg.faults = 0.0
        await self.advance(self.now + timedelta(days=7))
        rows = self.rows()
        for item in self.items.values():
            row = rows.get(item.id)
            if row is None or self.closed(row) or item.kind == "cleared":
                continue
            delivered = any(item.title in s.text for s in self.w.tg.sends if s.ring)
            due = [d for d in (row.reminder, row.deadline) if d and d < self.now - timedelta(days=1)]
            if not delivered and not item.touched and (due or item.kind != "cleared"):
                if item.kind != "deadline" and (row.reminder or row.deadline or item.kind in ("one", "meeting")) and \
                        not any(d and d > self.now for d in (row.reminder, row.deadline)):
                    self.bad("lost", f"{item.title} ({item.kind}) ни разу не прозвонило")
            if item.kind == "daily":
                future = row.reminder and row.reminder > self.now - timedelta(days=1)
                if not future:
                    self.bad("series_stopped", f"{item.title}: следующего напоминания нет ({row.reminder})")

    def booking_status(self, booking_id: int) -> str:
        with self.w.engine.connect() as c:
            return c.execute(text("SELECT status FROM booking WHERE id=:i"), {"i": booking_id}).scalar()

    async def reset(self) -> None:
        self.booked: dict = {}
        self.dropped: dict = {}
        self.w.told.clear()
        from core import follow_up, location, user_manager
        from core.location import set_user_location
        self.w.tg.reset(random.Random(self.seed ^ 0x5EED))
        for jobs in self.w.jobs.values():
            jobs.jobs.clear()
        follow_up.reset()
        user_manager._user_cache.clear()
        location._tz_offsets.clear()
        location._tz_cached_at.clear()
        with self.w.engine.begin() as c:
            c.execute(text("DELETE FROM booking WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM tasks WHERE user_id=:u"), {"u": OWNER_ID})
            c.execute(text("DELETE FROM works WHERE user_id=:u"), {"u": OWNER_ID})
        self.w.set_time(self.now)
        await set_user_location(OWNERS[0], offset=3, user_id=OWNER_ID)


def _epoch_at(self: Item, at: datetime) -> int:
    return sum(1 for moment in self.epochs if moment < at)


Item.epochs = None
_init = Item.__init__


def _item_init(self, *a: Any, **kw: Any) -> None:
    _init(self, *a, **kw)
    self.epochs = []


Item.__init__ = _item_init
Item.epoch_at = _epoch_at


class Errors(logging.Handler):
    def __init__(self, faults_seen=lambda: False):
        super().__init__(logging.ERROR)
        self.faults_seen = faults_seen
        self.records: list = []

    def emit(self, record):
        msg = record.getMessage()
        # ожидаемое при отказах сети: все чаты не приняли сообщение
        if self.faults_seen() and "processing_error" in msg:       # ответ на сообщение не ушёл по сети
            return
        if "all targets failed" in msg or any(x in msg for x in ("network is down", "response lost", "status=401")):
            return
        self.records.append(f"{record.name}: {msg}"[:200])


async def run_scenario(world: World, seed: int) -> Scenario:
    handler = Errors(lambda: bool(world.tg.fault_log))
    logging.getLogger().addHandler(handler)
    scenario = Scenario(world, seed)
    try:
        await scenario.run()
    except Exception as e:  # noqa: BLE001 — упавший сценарий тоже находка
        import traceback
        frames = [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_tb(e.__traceback__)
                  if "site-packages" not in f.filename]
        scenario.bad("exception", f"{type(e).__name__}: {e} {' < '.join(reversed(frames))}")
    finally:
        logging.getLogger().removeHandler(handler)
    if os.environ.get("SIM_DEBUG"):
        for line in scenario.trace:
            print("TRACE", line)
        zone = timezone(timedelta(hours=scenario.tz))
        for send in world.tg.sends:
            print("SEND", f"{send.at.astimezone(zone):%d.%m %H:%M}", send.chat % 10, send.origin, send.text.replace(chr(10), " ")[:110])
        print("ROWS", scenario.rows(), "bot", scenario.bot_name, "tz", scenario.tz)
        for item in scenario.items.values():
            print("ITEM", item.id, item.kind, item.title)
    if handler.records:
        scenario.bad("error_log", "; ".join(handler.records[:3]))
    return scenario
