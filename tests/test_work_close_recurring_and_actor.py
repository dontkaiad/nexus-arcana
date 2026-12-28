"""#378 — запись практики не убивает повторяющуюся Работу; кнопка работает от имени нажавшего, а не бота.

Данные вымышленные.
"""
from __future__ import annotations

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

from test_arcana_work_done_entries import FakeWorks, MSK, NOW, TG, _call, _work, Env, miniapp
from nexus.handlers import finance_budget_setup

BOT_ID = 7770001


@pytest.fixture(autouse=True)
def _record_is_own():
    """The repos here are fakes: whose record it is is checked in tests/test_miniapp_record_owner.py."""
    with patch("miniapp.backend.routes._owned.owns", AsyncMock(return_value=True)):
        yield


class Works(FakeWorks):
    """Добавляет то, что трогает link_practice_record."""

    def __init__(self, work, fail_cycle=False, fail_find=False):
        super().__init__(work)
        self.fail_cycle, self.fail_find = fail_cycle, fail_find
        self.created: list = []

    async def find_by_id(self, _id):
        if self.fail_find:
            raise RuntimeError("db down")
        return self.work

    async def find_active_for_client(self, client_id, category, user_id=""):
        return self.work if self.work.status == "open" else None

    async def create(self, **kw):
        self.created.append(kw)
        return "99"

    async def reschedule_cycle(self, *a, **k):
        if self.fail_cycle:
            raise RuntimeError("shift failed")
        return await super().reschedule_cycle(*a, **k)


class LinkEnv(Env):
    def __init__(self, work, **kw):
        super().__init__(work)
        self.fake = Works(work, **kw)
        self.linked: list = []

    def __enter__(self):
        super().__enter__()

        async def _set(entity, rid, wid, user_id=""):
            self.linked.append((entity, rid, wid))
            return True

        p = patch("core.work_relation.set_event_work_id", AsyncMock(side_effect=_set))
        p.start()
        self._cm.append(p)
        return self


async def _record(kind="ritual"):
    from core.work_relation import link_practice_record
    cat = "✨ Ритуал" if kind == "ritual" else "🃏 Расклад"
    return await link_practice_record(kind, "r-1", "5", cat, "Работа с Тучкой", "u1")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["ritual", "session"])
async def test_record_shifts_a_recurring_work_and_keeps_the_link(kind):
    with freeze_time(NOW), LinkEnv(_work()) as env:
        w_id, created = await _record(kind)
    assert (w_id, created) == ("42", False)
    st = env.fake.state()
    assert st["status"] == "open" and not st["closed"] and st["cycles"] == 1
    assert env.linked == [(kind, "r-1", "42")]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["ritual", "session"])
async def test_record_closes_a_one_shot_work_as_before(kind):
    with freeze_time(NOW), LinkEnv(_work(repeat="Нет", repeat_time="")) as env:
        await _record(kind)
    assert env.fake.statuses == ["done"] and env.fake.cycles == 0
    assert env.linked == [(kind, "r-1", "42")]


@pytest.mark.asyncio
async def test_record_without_an_open_work_still_creates_and_closes_one():
    one_shot = _work(repeat="Нет", repeat_time="", status="done")
    with freeze_time(NOW), LinkEnv(one_shot) as env:
        w_id, created = await _record()
    assert (w_id, created) == ("99", True) and env.fake.created


@pytest.mark.asyncio
async def test_shift_error_neither_fails_the_record_nor_closes_the_work():
    with freeze_time(NOW), LinkEnv(_work(), fail_cycle=True) as env:
        w_id, _ = await _record()
    assert w_id == "42"                              # запись сохранилась, привязка на месте
    assert env.linked == [("ritual", "r-1", "42")]
    assert "done" not in env.fake.statuses and env.fake.work.status == "open"


@pytest.mark.asyncio
async def test_unreadable_work_is_left_alone():
    from core.work_relation import close_work_as_done
    with freeze_time(NOW), LinkEnv(_work(), fail_find=True) as env:
        assert await close_work_as_done("42", "u1") is False   # путь отчёта: Работу не прочитали
    assert env.fake.statuses == [] and env.fake.cycles == 0


@pytest.mark.asyncio
async def test_record_after_done_the_same_day_does_not_shift_twice():
    with freeze_time(NOW), LinkEnv(_work()) as env:
        await miniapp(env)                           # «Готово» в Mini App
        assert env.fake.cycles == 1
        await _record()                              # потом запись ритуала
    assert env.fake.cycles == 1 and "done" not in env.fake.statuses


@pytest.mark.asyncio
async def test_done_after_record_the_same_day_does_not_shift_twice():
    with freeze_time(NOW), LinkEnv(_work()) as env:
        await _record()
        await miniapp(env)
    assert env.fake.cycles == 1


@pytest.mark.asyncio
async def test_work_report_close_goes_through_the_same_function():
    from core.work_relation import close_work_as_done
    with freeze_time(NOW), LinkEnv(_work()) as env:
        assert await close_work_as_done("42", "u1") is True
    assert env.fake.cycles == 1 and not env.fake.state()["closed"]
    with freeze_time(NOW), LinkEnv(_work(repeat="Нет", repeat_time="")) as env:
        await close_work_as_done("42", "u1")
    assert env.fake.statuses == ["done"]


# ── кнопка: владелец — нажавший, не бот ───────────────────────────────────────

@pytest.mark.asyncio
async def test_button_passes_the_presser_not_the_bot():
    from arcana.handlers import work_reminder_kb as wk
    with freeze_time(NOW), Env(_work()) as env:
        import arcana.bot as bot_mod
        import core.user_manager as um
        call = _call("work_complete_42")
        call.message.from_user = SimpleNamespace(id=BOT_ID, is_bot=True)   # так у сообщения под кнопкой
        with patch.object(wk, "_get_tz", AsyncMock(return_value=3)):
            await wk.work_complete(call)
        um.get_user_id.assert_awaited_with(TG)
        assert all(c.args[0] != BOT_ID for c in um.get_user_id.await_args_list)
        sched = bot_mod.arcana_reminder_flow.schedule_reminder
        assert sched.await_args.kwargs["recipients"] == [TG]
    assert env.fake.cycles == 1


@pytest.mark.asyncio
async def test_helper_takes_the_id_explicitly_and_ignores_message_author():
    from arcana.handlers import work_reminder_kb as wk
    msg = MagicMock()
    msg.chat.id = 5
    msg.from_user = SimpleNamespace(id=BOT_ID)
    with patch.object(wk, "complete_recurring_work", AsyncMock(return_value=("shifted", "2026-12-18"))) as m:
        await wk._handle_recurring_work_done(msg, "42", _work(), "t", 3, tg_id=TG)
    assert m.await_args.kwargs["tg_id"] == TG
    with pytest.raises(TypeError):                   # tg_id обязателен: молчаливого отката на message нет
        await wk._handle_recurring_work_done(msg, "42", _work(), "t", 3)


def test_message_as_actor_replaces_the_bot_with_the_presser():
    from core.utils import message_as_actor
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=TG),
        message=SimpleNamespace(from_user=SimpleNamespace(id=BOT_ID)),
    )
    assert message_as_actor(call).from_user.id == TG


@pytest.mark.asyncio
async def test_work_report_callback_saves_pending_under_the_presser():
    from arcana.handlers import work_report as wr
    pending = {"type": "work_report", "slug": "s", "step": 0, "answers": {}, "title": "t"}
    call = _call("wrep_skip:s:0")
    call.message.from_user = SimpleNamespace(id=BOT_ID)
    saved = AsyncMock()
    with patch.object(wr, "get_pending", AsyncMock(return_value=pending)), \
         patch.object(wr, "save_pending", saved), patch.object(wr, "_send_step", AsyncMock()):
        await wr.cb_work_report_skip(call)
    assert saved.await_args.args[0] == TG


@pytest.mark.asyncio
async def test_budget_payday_setup_state_belongs_to_the_presser():
    from nexus.handlers import finance as fin
    call = _call("budget_payday_setup")
    call.message.from_user = SimpleNamespace(id=BOT_ID)
    call.message.answer = AsyncMock(return_value=MagicMock(chat=MagicMock(id=TG), message_id=1))
    stored = {}
    with patch.object(finance_budget_setup, "_budget_get", lambda uid: None), patch.object(fin, "_budget_get", lambda uid: None), \
         patch.object(finance_budget_setup, "_budget_set", lambda uid, st: stored.setdefault(uid, st)), patch.object(fin, "_budget_set", lambda uid, st: stored.setdefault(uid, st)):
        await finance_budget_setup.on_budget_payday_setup(call)
    assert list(stored) == [TG]
