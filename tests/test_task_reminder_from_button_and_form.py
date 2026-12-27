"""#373 — напоминание больше не теряется при создании задачи.

1. Кнопка «Задача» (`unk_task`, `arcana_choice_no`): дата и время из `parse_when` без LLM,
   «напомни …» = напоминание, остальное = дедлайн, из названия уходит только распознанный хвост.
2. Mini App: `POST /api/tasks` принимает `reminder_min`, пишет напоминание в PG и сразу
   ставит job; без даты и времени срока — 400, а не тихая потеря.

Время замораживается freezegun, репозиторий — фейк. Тексты задач вымышленные.
"""
from __future__ import annotations

import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time

from core import deeds
from tests.deeds_stub import jobs_into
from core.date_extract import apply_daypart, strip_when_text
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from nexus.handlers import tasks_done

TG = 700000373        # человек, нажавший кнопку
BOT_ID = 999000111    # у query.message.from_user это бот
USER = "user-373"
NOW = "2026-12-17 06:00:00"      # 09:00 МСК, четверг


# ── чистые функции ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,title", [
    ("отправить посылку курьером напомни во вторник в 10 утра", "отправить посылку курьером"),
    ("позвонить завтра маме", "позвонить маме"),
    ("напомни купить хлеб", "купить хлеб"),
    ("сдать отчёт 27 ноября в 15:00", "сдать отчёт"),
    ("полить фикус", "полить фикус"),
])
def test_strip_when_text_removes_only_the_recognized_tail(text, title):
    assert strip_when_text(text) == title


@pytest.mark.parametrize("text,time,out", [
    ("в 8 вечера", "08:00", "20:00"), ("в 10 утра", "10:00", "10:00"),
    ("в 3 дня", "03:00", "15:00"), ("в 12 ночи", "12:00", "00:00"),
    ("в 20:00", "20:00", "20:00"), ("без части суток", None, None),
])
def test_apply_daypart(text, time, out):
    assert apply_daypart(text, time) == out


# ── кнопка «Задача» ──────────────────────────────────────────────────────────

class Env:
    """Фейк репозитория и Telegram вокруг create_task_from_text."""

    def __init__(self, tz: int = 3):
        self.tz = tz
        self.created: list = []
        self.scheduled: list = []
        self.pending: list = []
        self.llm = AsyncMock(side_effect=RuntimeError("LLM недоступна"))
        self.message = MagicMock()
        self.message.message_id = 77
        self.message.chat.id = TG
        self.message.from_user = SimpleNamespace(id=BOT_ID, is_bot=True)
        self.message.edit_text = AsyncMock()
        self.message.answer = AsyncMock()
        self.message.bot.edit_message_text = AsyncMock(return_value=SimpleNamespace(message_id=77))

    def __enter__(self):
        from nexus.handlers import tasks as tm

        async def create(_db, props):
            self.created.append(props)
            return "task-373"

        async def sched(chat_id, title, reminder_dt, task_id, tz_offset=3, recipients=None):
            self.scheduled.append((chat_id, title, reminder_dt, tz_offset))

        self._ps = [
            patch.object(deeds._repo, "create", AsyncMock(side_effect=create)),
            patch.object(tm, "_schedule_reminder", AsyncMock(side_effect=sched)),
            patch.object(tm, "_schedule_deadline_check", AsyncMock()),
            patch.object(tm, "_get_effective_tz", AsyncMock(return_value=(self.tz, "tz"))),
            patch.object(tm, "_get_user_tz", AsyncMock(return_value=self.tz)),
            patch.object(tm, "_pending_set", MagicMock(side_effect=lambda uid, d: self.pending.append((uid, dict(d))))),
            patch.object(tm, "ask_claude", self.llm),
            patch.object(tasks_done, "react", AsyncMock()), patch.object(tm, "react", AsyncMock()),
            patch.object(tm, "_check_procrastination_nudge", AsyncMock(return_value="")),
            patch.object(tm, "last_record_set", MagicMock()),
            patch.object(tm, "_last_task_set", MagicMock()),
            patch("core.message_pages.save_message_page", AsyncMock()),
        ]
        for p in self._ps:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self._ps:
            p.stop()

    async def press(self, text: str):
        from nexus.handlers.tasks_done import create_task_from_text
        await create_task_from_text(self.message, text, uid=TG, user_id=USER)

    # что записали
    @property
    def props(self) -> dict:
        return self.created[-1]

    def title(self) -> str:
        return self.props["Задача"]["title"][0]["text"]["content"]

    def when(self, key: str) -> str:
        return self.props[key]["date"]["start"]


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_remind_on_tuesday_at_10_without_llm():
    with Env() as env:
        await env.press("отправить посылку курьером напомни во вторник в 10 утра")
    assert env.title() == "отправить посылку курьером"
    assert env.when("Напоминание") == "2026-12-22T10:00+03:00"
    assert "Дедлайн" not in env.props                        # «напомни» = только напоминание
    env.llm.assert_not_awaited()
    assert env.scheduled and env.scheduled[0][2] == "2026-12-22T10:00"   # job поставлен сразу
    shown = env.message.bot.edit_message_text.await_args.kwargs["text"]
    assert "Напоминание: 22 декабря в 10:00" in shown          # в ответе видно, на когда


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_phrase_without_a_date_is_saved_as_it_is():
    with Env() as env:
        await env.press("полить фикус")
    assert env.title() == "полить фикус"
    assert "Дедлайн" not in env.props and "Напоминание" not in env.props
    assert not env.scheduled


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_remind_with_a_date_but_no_time_asks_the_time_and_saves_nothing():
    with Env() as env:
        await env.press("напомни оплатить интернет в пятницу")
    assert not env.created
    uid, pend = env.pending[-1]
    assert uid == TG and pend["_awaiting_reminder_time"] is True     # uid человека, не бота
    assert pend["reminder_time"] == "2026-12-18" and pend["title"] == "оплатить интернет"
    assert "время" in env.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_remind_with_no_understood_date_asks_when_and_saves_nothing():
    with Env() as env:
        await env.press("напомни про заправку машины")
    assert not env.created
    uid, pend = env.pending[-1]
    assert uid == TG and pend["_awaiting_combined"] is True
    assert pend["title"] == "про заправку машины"
    assert "Когда напомнить" in env.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_remind_for_a_time_that_has_already_passed_asks_instead_of_losing_it():
    with Env() as env:
        await env.press("напомни выпить воду сегодня в 8")
    assert not env.created and not env.scheduled
    assert env.pending[-1][1]["_awaiting_combined"] is True


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_deadline_without_time_is_saved_all_day_and_not_as_reminder():
    with Env() as env:
        await env.press("сдать отчёт в пятницу")
    assert env.title() == "сдать отчёт"
    assert env.when("Дедлайн") == "2026-12-18"
    assert env.when("Напоминание") == "2026-12-18T10:00+03:00"      # дефолтное «в 10:00» для «весь день»


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_deadline_with_time_gets_the_default_reminder_before_it():
    with Env() as env:
        await env.press("сдать отчёт завтра в 15:00")
    assert env.when("Дедлайн") == "2026-12-18T15:00+03:00"
    assert env.when("Напоминание") == "2026-12-18T14:00+03:00"


@pytest.mark.asyncio
@freeze_time(NOW)
async def test_evening_time_is_understood():
    with Env() as env:
        await env.press("напомни позвонить маме завтра в 8 вечера")
    assert env.when("Напоминание") == "2026-12-18T20:00+03:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("tz,expected", [(3, "2026-12-18T10:00+03:00"), (9, "2026-12-19T10:00+09:00")])
@freeze_time("2026-12-17 20:00:00")       # у неё 23:00 17-го (+3) или 05:00 18-го (+9)
async def test_user_timezone_decides_what_tomorrow_is(tz, expected):
    with Env(tz=tz) as env:
        await env.press("напомни проверить почту завтра в 10")
    assert env.when("Напоминание") == expected


# ── подключение обеих кнопок ─────────────────────────────────────────────────

def _query(data: str) -> MagicMock:
    q = MagicMock()
    q.data = data
    q.from_user = SimpleNamespace(id=TG)
    q.message.from_user = SimpleNamespace(id=BOT_ID, is_bot=True)
    q.message.edit_text = AsyncMock()
    q.answer = AsyncMock()
    return q


@pytest.mark.asyncio
async def test_unk_task_button_uses_the_shared_path_and_the_clickers_uid():
    import nexus.nexus_bot as nb
    q = _query("unk_task_1")
    with patch.object(nb._pkv, "pop", return_value={"text": "напомни про зарядку завтра в 9", "user_id": USER}), \
         patch("nexus.handlers.tasks_done.create_task_from_text", AsyncMock()), patch("nexus.handlers.tasks.create_task_from_text", AsyncMock()) as create:
        await nb.on_unknown_clarify(q, user_id=USER)
    create.assert_awaited_once()
    assert create.await_args.args[1] == "напомни про зарядку завтра в 9"
    assert create.await_args.kwargs == {"uid": TG, "user_id": USER}   # не id бота из query.message


@pytest.mark.asyncio
async def test_arcana_choice_no_button_uses_the_shared_path_and_the_clickers_uid():
    import nexus.nexus_bot as nb
    q = _query("arcana_choice_no")
    with patch.object(nb._pkv, "pop", return_value={"text": "позвонить завтра маме"}), \
         patch("nexus.handlers.tasks_done.create_task_from_text", AsyncMock()), patch("nexus.handlers.tasks.create_task_from_text", AsyncMock()) as create:
        await nb.on_arcana_choice(q, user_id=USER)
    assert create.await_args.kwargs == {"uid": TG, "user_id": USER}


# ── Mini App ─────────────────────────────────────────────────────────────────

class AppEnv:
    def __init__(self, tz: int = 3):
        self.tz = tz
        self.created: list = []
        self.rescheduled: list = []

    def __enter__(self):
        from miniapp.backend.routes import writes as w

        async def create(_db, props):
            self.created.append(props)
            return "task-373"

        async def resched(task_id, tg_id, title, local_dt, tz_offset):
            self.rescheduled.append((task_id, tg_id, title, local_dt, tz_offset))

        self._ps = [
            patch.object(deeds._repo, "create", AsyncMock(side_effect=create)),
            patch.object(w, "get_user_id", AsyncMock(return_value=USER)),
            patch.object(w, "today_user_tz", AsyncMock(return_value=(date(2026, 12, 17), self.tz))),
            patch.object(w, "notify_user", AsyncMock()),
            jobs_into(resched),
        ]
        for p in self._ps:
            p.start()
        app.dependency_overrides[current_user_id] = lambda: TG
        return self

    def __exit__(self, *a):
        for p in self._ps:
            p.stop()
        app.dependency_overrides.clear()

    def post(self, **body):
        return TestClient(app).post("/api/tasks", json={"title": "полить фикус", **body})


@freeze_time(NOW)
def test_miniapp_task_with_reminder_is_saved_and_scheduled_at_once():
    with AppEnv() as env:
        r = env.post(date="2026-12-20T15:00:00", reminder_min=30)
    assert r.status_code == 200
    props = env.created[0]
    assert props["Дедлайн"]["date"]["start"] == "2026-12-20T15:00:00+03:00"
    assert props["Напоминание"]["date"]["start"] == "2026-12-20T14:30+03:00"
    assert env.rescheduled == [("task-373", TG, "полить фикус", "2026-12-20T14:30", 3)]


@freeze_time(NOW)
def test_miniapp_reminder_at_the_moment_of_the_task():
    with AppEnv() as env:
        env.post(date="2026-12-20T15:00:00", reminder_min=0)
    assert env.created[0]["Напоминание"]["date"]["start"] == "2026-12-20T15:00+03:00"


@freeze_time(NOW)
@pytest.mark.parametrize("date_value", [None, "2026-12-20"])
def test_miniapp_reminder_without_date_and_time_is_an_error_not_a_silent_loss(date_value):
    with AppEnv() as env:
        r = env.post(date=date_value, reminder_min=30)
    assert r.status_code == 400 and "дату и время" in r.json()["detail"]
    assert not env.created and not env.rescheduled


@freeze_time(NOW)
def test_miniapp_reminder_in_the_past_is_an_error():
    with AppEnv() as env:
        r = env.post(date="2026-12-17T09:30:00", reminder_min=60)     # 08:30, сейчас 09:00
    assert r.status_code == 400 and "прошло" in r.json()["detail"]
    assert not env.created


@freeze_time("2026-12-17 20:00:00")
def test_miniapp_uses_the_users_timezone():
    with AppEnv(tz=9) as env:                                          # у неё 05:00 18 декабря
        r = env.post(date="2026-12-18T08:00:00", reminder_min=60)
    assert r.status_code == 200
    assert env.created[0]["Напоминание"]["date"]["start"] == "2026-12-18T07:00+09:00"
    assert env.rescheduled[0][4] == 9


@freeze_time(NOW)
def test_miniapp_task_without_reminder_is_unchanged():
    with AppEnv() as env:
        r = env.post(date="2026-12-20T15:00:00")
    assert r.status_code == 200
    assert "Напоминание" not in env.created[0] and not env.rescheduled
