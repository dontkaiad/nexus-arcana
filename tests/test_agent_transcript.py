"""The agent as it behaves today, written down before the engine moves to `packages/` (docs/specs/AGENT_ENGINE.md, stage 0).

One scenario per path of the agent. Model replies are written by hand and served to the real SDK through a fake transport:
no network and no money. Kept in `tests/agent_transcript/`: every request body sent to the model, every row the scenario
added, changed or removed (all tables of Postgres and of the SQLite files, not a chosen list), every reply with its
buttons, every reaction and everything handed to the old path. All words are invented.

The files are not regenerated in a pull request that moves code. A deliberate change of behaviour rewrites them:

    AGENT_TRANSCRIPT_UPDATE=1 scripts/test.sh tests/test_agent_transcript.py -q

and the diff of the files is what the pull request changes in the behaviour of the agent.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import os
import re
import sqlite3
import zlib
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx
import pytest
from aiogram.types import CallbackQuery, Chat, Message, User
from sqlalchemy import text

from core import claude_client, deeds, llm_budget, llm_usage, manner
from core.db import get_engine
from core.repos import pg_people_repo
from nexus.agent import job, live
from nexus.handlers import agent_ui, inbox
from nexus.repos import pg_notes_repo
from tests.test_agent_brain import use

KEPT = Path(__file__).parent / "agent_transcript"
UPDATE = os.environ.get("AGENT_TRANSCRIPT_UPDATE") == "1"
U, TG, BOT = "agent-transcript-owner", 770001, 999

# ── what is in the database ──────────────────────────────────────────────────

_TIME = re.compile(r"\d{4}-\d\d-\d\d([T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d(:?\d\d)?)?)?")     # inside a longer string too
_SECONDS = re.compile(r"(\d{4}-\d\d-\d\d[T ]\d\d:\d\d):\d\d(\.\d+)?")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b[0-9a-f]{32}\b")


def _tables(c) -> list:
    return [r[0] for r in c.execute(text(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "AND table_name <> 'alembic_version' ORDER BY 1"))]


def _rows() -> dict:
    """{table: [row as json]} of everything there is."""
    out = {}
    with get_engine().connect() as c:
        c.execute(text("SET LOCAL TIME ZONE 'UTC'"))           # a timestamp reads the same whatever the server is set to
        for table in _tables(c):
            out[table] = [r[0] for r in c.execute(text(f'SELECT to_jsonb(t)::text FROM "{table}" t'))]
    for path in sorted(Path(os.environ["DATA_DIR"]).rglob("*.db")):
        with sqlite3.connect(path) as db:
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY 1").fetchall():
                cursor = db.execute(f'SELECT * FROM "{table}"')
                names = [d[0] for d in cursor.description]
                out[f"{path.name}:{table}"] = [json.dumps(dict(zip(names, row)), ensure_ascii=False, default=repr)
                                               for row in cursor.fetchall()]
    return out


def _difference(before: dict, after: dict) -> list:
    """What was added, removed and changed; a changed row keeps only the columns that differ."""
    out = []
    for table in sorted(set(before) | set(after)):
        was, now = Counter(before.get(table, [])), Counter(after.get(table, []))       # tables of other tests may be long
        gone, new = list((was - now).elements()), list((now - was).elements())
        gone, new = [json.loads(r) for r in gone], [json.loads(r) for r in new]
        by_id = {r["id"]: r for r in gone if "id" in r}
        if table == "llm_call_log":          # written from threads: neither the order nor the id it gets is behaviour
            gone, new = ([{**r, "id": "<id>"} for r in rows] for rows in (gone, new))
            out += [{"table": table, "added": row} for row in sorted(new, key=lambda r: _stable({**r, "created_at": ""}))]
            continue
        for row in sorted(new, key=_stable):
            old = by_id.pop(row.get("id"), None)
            if old is None:
                out.append({"table": table, "added": row})
            else:
                gone.remove(old)
                out.append({"table": table, "changed": row.get("id"),
                            "columns": {k: [old.get(k), v] for k, v in row.items() if old.get(k) != v}})
        out += [{"table": table, "removed": row} for row in sorted(gone, key=_stable)]
    return out


def _stable(row: dict) -> str:
    return _UUID.sub("?", json.dumps(row, ensure_ascii=False, sort_keys=True))


def _delete_own_rows() -> None:
    with get_engine().connect() as c:
        owned = [r[0] for r in c.execute(text(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'user_id'"))]
    for _ in range(4):                                      # a parent waits until its children are gone
        for table in owned:
            try:
                with get_engine().begin() as c:
                    c.execute(text(f'DELETE FROM "{table}" WHERE user_id::text = :u'), {"u": U})
            except Exception:  # noqa: BLE001
                continue
    for path in Path(os.environ["DATA_DIR"]).rglob("*.db"):          # her pending state of the chat lives in SQLite
        with sqlite3.connect(path) as db:
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                columns = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
                for column in columns & {"chat_id", "uid", "user_id"}:
                    db.execute(f'DELETE FROM "{table}" WHERE "{column}" IN (?, ?)', (TG, U))
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM inbox_thoughts"))        # the sweep and the planning pass read everybody's
        c.execute(text("DELETE FROM llm_call_log"))


def _fix_ids(number: int) -> None:
    """Every sequence starts from a place of its own, so ids are the same on every run."""
    with get_engine().begin() as c:
        # a small sequence numbers a reference table, which no scenario adds to
        for (name,) in c.execute(text("SELECT sequencename FROM pg_sequences WHERE schemaname = 'public' "
                                      "AND max_value > 1000000000")).fetchall():
            start = number * 1_000_000 + (zlib.crc32(name.encode()) % 997) * 1000 + 1
            c.execute(text("SELECT setval(CAST(:s AS regclass), :v, false)"), {"s": f'public."{name}"', "v": start})


# ── her tags ─────────────────────────────────────────────────────────────────

def _fresh_tag_cache(monkeypatch) -> None:
    for name, value in (("_lookups_loaded", False), ("_tag_id", {}), ("_tag_code", {})):
        monkeypatch.setattr(pg_notes_repo, name, value)


@pytest.fixture
def own_tags(monkeypatch):
    """The dictionary of tags is one for every test and goes into requests and under the buttons: a scenario has a
    dictionary of its own, and the one that was there comes back."""
    tables = ("note_tags", "note_tag_map")
    with get_engine().begin() as c:
        kept = {t: [r[0] for r in c.execute(text(f"SELECT to_jsonb(x)::text FROM {t} x"))] for t in tables}
        for table in reversed(tables):
            c.execute(text(f"DELETE FROM {table}"))
        for number, code in enumerate(NOTE_TAGS, 1):
            c.execute(text("INSERT INTO note_tags (id, code) VALUES (:i, :c)"), {"i": number, "c": code})
        c.execute(text("SELECT setval(pg_get_serial_sequence('note_tags', 'id'), 100)"))
    _fresh_tag_cache(monkeypatch)
    yield
    with get_engine().begin() as c:
        for table in reversed(tables):
            c.execute(text(f"DELETE FROM {table}"))
        for table in tables:
            for row in kept[table]:
                c.execute(text(f"INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table}, CAST(:r AS jsonb))"),
                          {"r": row})


# ── what differs from run to run and is not behaviour ────────────────────────

class _Same:
    def __init__(self):
        with get_engine().connect() as c:
            self.db_now = c.execute(text("SELECT now()")).scalar_one()
        self.uuids: dict = {}

    def _uuid(self, found: re.Match) -> str:
        return self.uuids.setdefault(found.group(0), f"<uuid {len(self.uuids) + 1}>")

    def _time(self, found: re.Match) -> str:
        value = found.group(0)
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        if len(value) == 10:                       # a date alone is counted in calendar days, whatever the hour
            days = (when.date() - self.db_now.astimezone(timezone.utc).date()).days
        else:
            days = (when - self.db_now).total_seconds() / 86400
        if abs(days) < 400 and (when.year, when.month) != (2026, 11):     # the clock of the database, not of the test
            return f"<database time{f' {round(days):+d} d' if round(days) else ''}>"
        if found.group(4):                          # written with an offset: the session's time zone is not behaviour
            return when.astimezone(timezone.utc).isoformat(timespec="minutes")
        return value

    def _text(self, value: str) -> str:
        return _UUID.sub(self._uuid, _SECONDS.sub(r"\1", _TIME.sub(self._time, value)))

    def __call__(self, value, key: str = ""):
        if key in ("latency_ms", "duration_ms") and value is not None:
            return "<ms>"
        if isinstance(value, dict):
            return {k: self(v, k) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v, key) for v in value]
        if isinstance(value, str):
            return self._text(value)
        if isinstance(value, float) and value > 1_000_000_000:
            return "<epoch>"
        return value


# ── the model, the chat and her ──────────────────────────────────────────────

class Model:
    """Replies strictly in order: a list is a turn with tools, a string a turn with words, a number an HTTP error."""

    def __init__(self, monkeypatch):
        self.requests, self.replies, self.unexpected = [], [], 0
        client = anthropic.AsyncAnthropic(api_key="fake", max_retries=0,
                                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handle)))
        monkeypatch.setattr(claude_client, "get_anthropic", lambda: client)

    def handle(self, request):
        self.requests.append(json.loads(request.content))
        if not self.replies:            # raising here would be swallowed by the retries of the client: the step looks at the count
            self.unexpected += 1
            return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "x"}})
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, json={"type": "error", "error": {"type": "x", "message": "x"}})
        words = isinstance(reply, str)
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "stop_reason": "end_turn" if words else "tool_use", "usage": {"input_tokens": 1000, "output_tokens": 50},
            "content": [{"type": "text", "text": reply}] if words else reply})


class FakeBot:
    id = BOT

    def __init__(self):
        self.sent, self.ids = [], count(5000)

    async def __call__(self, method, request_timeout=None):
        self.sent.append(method)
        got = _message(self, getattr(method, "text", None) or "")
        if getattr(method, "text", None):
            self.last_id = got.message_id
        return got


def _message(bot, words, *, message_id=None, from_bot=True, reply_to=None) -> Message:
    return Message(message_id=message_id or next(bot.ids), date=datetime.now(timezone.utc), chat=Chat(id=TG, type="private"),
                   from_user=User(id=BOT if from_bot else TG, is_bot=from_bot, first_name="x"), text=words,
                   reply_to_message=reply_to).as_(bot)


class World:
    def __init__(self, monkeypatch):
        self.bot, self.model = FakeBot(), Model(monkeypatch)
        self.same, self.steps = _Same(), []
        self.old, self.reactions, self.screens = [], [], []
        self.shared: dict = {}
        self.before = _rows()

    async def _quiet(self):
        await inbox.drain()
        await live.drain()
        # the usage log is written from threads; a finished task may still be in the set, and gathering only finished ones
        # never yields, so what is waited for is picked by hand
        loop = asyncio.get_running_loop()
        while pending := [t for t in llm_usage._tasks if t.get_loop() is loop and not t.done()]:
            await asyncio.wait(pending)

    async def _step(self, what: str, *replies):
        self.model.replies += replies

        async def done():
            await self._quiet()
            assert not self.model.unexpected, f"{what}: the model was called more times than the scenario answers"
            assert not self.model.replies, f"{what}: replies of the model left unasked"
            after = _rows()
            requests = [self._share(r) for r in self.model.requests]
            replies_sent = [self._reply(m) for m in self.bot.sent]
            step = {"step": what, "model": requests, "rows": _difference(self.before, after), "replies": replies_sent}
            for name, seen in (("old_path", self.old), ("reactions", self.reactions), ("screens", self.screens)):
                if seen:
                    step[name] = list(seen)
                    seen.clear()
            self.steps.append(self.same(step))
            self.before = after
            self.model.requests.clear()
            self.bot.sent.clear()

        return done

    def _share(self, request: dict) -> dict:
        """The prompt and the tools repeat in every request: each is kept once, under the hash of what it says."""
        out = dict(request)
        for key in ("system", "tools"):
            if key in out:
                body = json.dumps(out[key], ensure_ascii=False, indent=1) + "\n"
                name = f"{key}-{hashlib.sha256(body.encode()).hexdigest()[:10]}.json"
                self.shared[name] = body
                out[key] = f"shared/{name}"
        return out

    def _reply(self, method) -> dict:
        out = {"method": type(method).__name__}
        for key in ("text", "parse_mode", "message_id", "sticker", "emoji"):
            value = getattr(method, key, None)
            if isinstance(value, (str, int)):
                out[key] = value
        markup = getattr(method, "reply_markup", None)
        if markup is not None and hasattr(markup, "inline_keyboard"):
            out["buttons"] = [[[b.text, b.callback_data] for b in row] for row in markup.inline_keyboard]
            self.keyboard = markup
        return out

    async def say(self, words, *replies, reply_to=None):
        done = await self._step(f"say: {words}", *replies)
        msg = _message(self.bot, words, from_bot=False,
                       reply_to=_message(self.bot, "вопрос", message_id=reply_to) if reply_to else None)
        inbox.take(msg, U, "text", words)
        await live.take(msg, words, U)
        await done()

    async def press(self, label_or_data, *replies):
        labels = {b.text: b.callback_data for row in self.keyboard.inline_keyboard for b in row}
        assert label_or_data in labels, f"no button «{label_or_data}» under the last reply, there are: {', '.join(labels)}"
        data = labels[label_or_data]
        done = await self._step(f"press: {label_or_data}", *replies)
        shown = _message(self.bot, "под кнопкой").model_copy(update={"reply_markup": self.keyboard}).as_(self.bot)
        call = CallbackQuery(id="1", from_user=User(id=TG, is_bot=False, first_name="x"), chat_instance="c",
                             message=shown, data=data).as_(self.bot)
        await agent_ui.on_button(call, user_id=U)
        await done()

    async def run(self, what: str, coro_of, *replies):
        done = await self._step(what, *replies)
        await coro_of()
        await done()


# ── the paths ────────────────────────────────────────────────────────────────

def _category(*names):
    return json.dumps([{"name": n, "category": "💳 Прочее"} for n in names], ensure_ascii=False)


TASK_CATEGORY = "💳 Прочее"
TAGS = '{"selected": [], "new": []}'          # the small call for the tags of a note
NOTE_TAGS = ["💡 Идея", "🧠 Мысль", "аркана", "ателье"]


async def writes(w):
    """A task, a note, two purchases and a fact of one thought; then all of it taken back."""
    await w.say("завтра в 14 забрать посылку, купить свечи и спички, мысль про окно у Тучки, Тучка не ест курицу",
                [use("add_task", "t1", title="Забрать посылку", when_words="завтра в 14", remind_words=""),
                 use("add_to_list", "t2", list="buy", items=[{"name": "свечи"}, {"name": "спички"}]),
                 use("add_note", "t3", text="Окно у Тучки", to="notes"),
                 use("remember", "t4", about="я", fact="Тучка не ест курицу")],
                _category("свечи", "спички"), TASK_CATEGORY, TAGS)
    await w.press("↩️ Вернуть")


async def looks_then_answer(w):
    await w.say("корм уже в списке?", [use("look", place="purchases", query="корм")],
                [use("answer", text="В покупках корма нет.")])


async def question_answered_by_button(w):
    await w.say("окно у Тучки", [use("ask", question="Это дело или мысль?", options=["Дело", "Мысль"])])
    await w.press("Мысль", [use("add_note", text="Окно", to="notes")], TAGS)


async def question_answered_in_words(w):
    await w.say("окно", [use("ask", question="Что это?", options=["Дело", "Мысль"])])
    await w.say("просто запиши", [use("add_note", text="Окно", to="notes")], TAGS, reply_to=w.bot.last_id)


async def old_path_the_model_leaves_it(w):
    await w.say("передай привет соседке", [use("leave_to_old")])


async def old_path_by_code(w):
    """A kind that is not switched on: no call of the model."""
    w.monkeypatch.setenv("AGENT_KINDS", "tasks")
    await w.say("потратила на такси 450")


async def old_path_a_kind_is_off(w):
    w.monkeypatch.setenv("AGENT_KINDS", "tasks")
    await w.say("ночник для полки", [use("add_note", text="Ночник", to="notes")])


async def old_path_did_not_understand(w):
    w.monkeypatch.setenv("AGENT_KINDS", "tasks,lists,links")

    async def asks(msg, words, _user):
        w.old.append(words)
        w.screens.append(["instead_of_question", await live.instead_of_question(msg)])

    w.monkeypatch.setattr(live, "_old_path", asks)
    await w.say("ночник приложение для полки у Тучки", [use("add_note", text="Ночник для полки", to="notes")], TAGS)


async def small_talk(w):
    await w.say("спасибо, ты молодец")
    await w.say("ок")


async def no_model_then_sorted(w):
    """The words wait; the next thought finds the model back and «Разобрать» is offered and pressed."""
    await w.say("окно у Тучки", 529, 529, 529)          # the client tries three times
    await w.say("полка у Пончика", [use("add_note", text="Полка", to="notes")], TAGS)
    await w.press("Разобрать 1 мысль", [use("add_note", text="Окно", to="notes")], TAGS)


async def a_write_fails_after_a_write(w):
    def refuses(*_):
        raise RuntimeError("x")

    w.monkeypatch.setattr("nexus.agent.act.mcp_lists.add_shopping", refuses)
    await w.say("мысль про окно и купить свечи",
                [use("add_note", text="Окно", to="notes"), use("add_to_list", "t2", list="buy", items=[{"name": "свечи"}])],
                _category("свечи"), TAGS)


async def left_to_old_after_a_write(w):
    await w.say("купить свечи и решить с Рыжиком",
                [use("add_to_list", list="buy", items=[{"name": "свечи"}]),
                 use("ask", "t2", question="Что с Рыжиком?", options=["Дело", "Деньги"])], _category("свечи"))
    await w.press("Деньги", [use("leave_to_old")])


async def not_there(w):
    await w.say("свечи", [use("add_note", text="свечи", to="notes")], TAGS)
    await w.press("✏️ Изменить")
    await w.press("📂 Переложить")
    await w.press("Купить", _category("свечи"))


async def a_closed_page(w):
    async def closed(url):
        from core.link_preview import Preview, link_key
        return Preview(url=url, key=link_key(url), site="shop.example", reason="closed")

    w.monkeypatch.setattr("core.link_preview.preview", closed)
    await w.say("https://shop.example/thing", TAGS)
    await w.press("Купить")
    await w.say("https://shop.example/thing")


async def a_change_of_a_task(w):
    await deeds.create(user_id=U, title="Полить фикус", deadline="2026-11-19T12:00", tz_offset=3)
    w.before = _rows()
    await w.say("полила фикус", [use("change", what="task", op="done", which="полить фикус")])
    await w.press("↩️ Вернуть")


async def a_change_of_memory(w):
    await w.say("Тучка любит сидеть на окне", [use("remember", about="я", fact="Тучка любит сидеть на окне")])
    await w.say("забудь что Тучка любит сидеть на окне",
                [use("memory_change", op="forget", which="Тучка любит сидеть на окне")])
    await w.press("Да")


async def an_expense(w):
    await w.say("такси 450", [use("money", type="expense", what="такси", category="🚕 Транспорт")])
    await w.press("↩️ Вернуть")


async def a_debt(w):
    await w.say("долг Вымыславу 500", [use("ledger", action="debt_new", name="Вымыслав", deadline_words="")])
    await w.press("↩️ Вернуть")


async def a_limit(w):
    await w.say("лимит на кафе 5000", [use("plan", action="limit", name="кафе", category="🍱 Кафе/Доставка")])
    await w.press("↩️ Вернуть")


async def a_restart_in_the_middle(w):
    from nexus.repos import pg_agent_repo
    msg = _message(w.bot, "мысль", from_bot=False)
    inbox.take(msg, U, "text", "мысль")
    await inbox.drain()
    held = pg_agent_repo.hold(U, TG, msg.message_id)
    pg_agent_repo.move(U, held, "unsorted", frm=("new",))
    with get_engine().begin() as c:
        c.execute(text("UPDATE inbox_thoughts SET last_part_at = now() - interval '10 years' WHERE id = :i"), {"i": held})
    w.before = _rows()

    async def send_message(chat_id, said, **_):
        w.screens.append(["send_message", chat_id, said])

    await w.run("sweep", lambda: live.sweep(SimpleNamespace(send_message=send_message)))


async def plan_only_pass(w):
    w.monkeypatch.setenv("AGENT_KINDS", "")
    w.monkeypatch.setenv("AGENT_PLAN", "1")
    msg = _message(w.bot, "купить свечи", from_bot=False)
    inbox.take(msg, U, "text", "купить свечи")
    await inbox.drain()
    with get_engine().begin() as c:
        c.execute(text("UPDATE inbox_thoughts SET last_part_at = :t WHERE user_id = :u"),       # long enough ago to be planned
                  {"u": U, "t": datetime.now(timezone.utc) - timedelta(minutes=2)})
    w.before = _rows()
    await w.run("job.run_once", job.run_once, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])


# A new path goes to the end: the number of a scenario is where its ids start.
SCENARIOS = (writes, looks_then_answer, question_answered_by_button, question_answered_in_words,
             old_path_the_model_leaves_it, old_path_by_code, old_path_a_kind_is_off, old_path_did_not_understand,
             small_talk, no_model_then_sorted, a_write_fails_after_a_write, left_to_old_after_a_write, not_there,
             a_closed_page, a_change_of_a_task, a_change_of_memory, an_expense, a_debt, a_limit,
             a_restart_in_the_middle, plan_only_pass)


@pytest.fixture
def world(monkeypatch, request, own_tags):
    number = SCENARIOS.index(request.node.callspec.params["scenario"]) + 1
    _delete_own_rows()
    _fix_ids(number)
    pg_people_repo.get_or_create_self(U, "Кай", [])          # without the owner's card a fact goes to a note
    for name, value in (("NEXUS_INBOX", "1"), ("AGENT_KINDS", ",".join(live.KINDS)), ("AGENT_PLAN", ""),
                        ("LLM_USAGE_LOG", "1"), ("LLM_PROVIDER", "claude")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(live, "WAIT", 0.05)
    monkeypatch.setattr(live, "ASKED_WAIT", 0.05)
    monkeypatch.setattr(live, "_spare", {})
    monkeypatch.setattr(manner, "_records", {"nexus": 0, "arcana": 0})
    monkeypatch.setattr(manner, "_last", {})
    monkeypatch.setattr(manner, "random", SimpleNamespace(choice=lambda options: options[0]))
    monkeypatch.setattr(llm_budget, "agent_may_run", lambda: True)
    monkeypatch.setattr(deeds.ports, "jobs", None)
    monkeypatch.setattr("core.list_manager.search_memory_categories", AsyncMock(return_value={}))
    w = World(monkeypatch)
    w.monkeypatch = monkeypatch

    async def old(msg, words, user_id):
        w.old.append(words)

    async def react(msg, emoji):
        w.reactions.append(emoji)

    async def budget(msg, user_id):
        w.screens.append(["budget"])

    monkeypatch.setattr(live, "_old_path", old)
    monkeypatch.setattr("nexus.handlers.utils.react", react)
    monkeypatch.setattr("nexus.handlers.finance.start_budget_analysis", budget)
    yield w
    _delete_own_rows()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.__name__)
async def test_the_agent_does_what_is_written_down(world, scenario):
    await scenario(world)
    got = json.dumps({"steps": world.steps}, ensure_ascii=False, indent=1) + "\n"
    file = KEPT / f"{scenario.__name__}.json"
    if UPDATE:
        (KEPT / "shared").mkdir(parents=True, exist_ok=True)
        file.write_text(got, encoding="utf-8")
        for name, body in world.shared.items():
            (KEPT / "shared" / name).write_text(body, encoding="utf-8")
        return
    assert file.exists(), f"no transcript of {scenario.__name__}"
    kept = file.read_text(encoding="utf-8")
    if got != kept:           # not `assert got == kept`: the diff pytest builds of two long texts takes minutes
        difference = difflib.unified_diff(kept.splitlines(), got.splitlines(), "kept", "now", lineterm="", n=3)
        pytest.fail(f"the agent behaves differently: {scenario.__name__}\n" + "\n".join(list(difference)[:80]))
    for name, body in world.shared.items():
        assert (KEPT / "shared" / name).read_text(encoding="utf-8") == body
