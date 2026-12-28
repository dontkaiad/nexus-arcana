"""Тесты core/bot_notify + что действие из Mini App не пишет в чат: результат виден на экране.

notify_user всюду
заглушён autouse-фикстурой `_mute_bot_notify`; здесь местами снимаем её,
чтобы проверить, что роут реально вызвал notify_user.
"""
from __future__ import annotations

from deeds_stub import cancel_stub

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from deeds_stub import stubbed
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from core.repos.pg_tasks_repo import Task as PgTask

FAKE_TG_ID = 700000001
FAKE_USER_ID = "user-notion-id-42"


@pytest.fixture(autouse=True)
def _record_is_own():
    """The repos here are fakes: whose record it is is checked in tests/test_miniapp_record_owner.py."""
    with patch("miniapp.backend.routes._owned.owns", AsyncMock(return_value=True)):
        yield


@pytest.fixture
def client():
    app.dependency_overrides[current_user_id] = lambda: FAKE_TG_ID
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _task_page(pid: str, title: str = "разобрать гардероб") -> dict:
    return {
        "id": pid,
        "properties": {
            "🪪 Пользователи": {"relation": [{"id": FAKE_USER_ID}]},
            "Статус": {"status": {"name": "Not started"}},
            "Задача": {"title": [{"plain_text": title}]},
        },
    }


# ── notify_user (unit) ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_notify_user_posts_to_telegram():
    from core import bot_notify
    captured = {}

    class _Resp:
        status_code = 200
        text = "ok"

    class _Client:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, json=None):
            captured["url"] = url
            captured["json"] = json
            return _Resp()

    with patch.object(bot_notify.httpx, "AsyncClient", _Client):
        ok = await bot_notify.notify_user(123, "<b>привет</b>", bot="nexus")
    assert ok is True
    assert "/sendMessage" in captured["url"]
    assert captured["json"]["chat_id"] == 123
    assert captured["json"]["text"] == "<b>привет</b>"
    assert captured["json"]["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_notify_user_swallows_errors():
    from core import bot_notify

    class _Boom:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            raise RuntimeError("network down")
        async def __aexit__(self, *a):
            return False

    with patch.object(bot_notify.httpx, "AsyncClient", _Boom):
        ok = await bot_notify.notify_user(123, "x", bot="nexus")
    assert ok is False


@pytest.mark.asyncio
async def test_notify_user_no_token_for_arcana():
    from core import bot_notify
    with patch.object(bot_notify.config.arcana, "tg_token", ""):
        ok = await bot_notify.notify_user(123, "x", bot="arcana")
    assert ok is False


@pytest.mark.parametrize("bot", ["booking", "zarya"])
def test_token_for_booking_uses_zarya_bot_token(bot):
    # #23: Zarya sends her own DMs (booking confirmations/reminders) via her own
    # bot token, not the nexus/arcana bots — Telegram identity must match @heylark_booking_bot.
    from core import bot_notify
    with patch.object(bot_notify.config, "booking_bot_token", "zarya-token-abc"):
        assert bot_notify._token_for(bot) == "zarya-token-abc"


# ── an action made in the app is seen on the screen: nothing goes to the chat ──

def test_task_done_is_silent(client):
    task = PgTask(id="task-1", title="разобрать гардероб", user_id=FAKE_USER_ID)
    notify = AsyncMock(return_value=True)
    with stubbed(task), \
         patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/tasks/task-1/done")
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_task_create_is_silent(client):
    notify = AsyncMock(return_value=True)
    with patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("miniapp.backend.routes.writes._tasks_pg_repo.create",
               AsyncMock(return_value="new-id")), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/tasks", json={"title": "купить молоко"})
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_task_cancel_is_silent(client):
    task = PgTask(id="task-9", title="старая задача", user_id=FAKE_USER_ID)
    notify = AsyncMock(return_value=True)
    with patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("miniapp.backend.routes.writes._tasks_pg_repo.retrieve_page",
               AsyncMock(return_value=task)), \
         cancel_stub(), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/tasks/task-9/cancel")
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_session_verify_is_silent(client):
    from decimal import Decimal
    from arcana.repos.sessions_repo import TripletEntry
    triplet = TripletEntry(
        id="s-1", question="деньги в марте", cards="", interpretation="",
        deck="Уэйт", session_name="", client_id=None,
        date="2026-05-01", outcome="unverified",
        amount=Decimal("0"), paid=Decimal("0"),
        category_display="", area="", barter_what="", bottom_card="", photo_url=None,
    )
    mock_repo = MagicMock()
    mock_repo.find_by_id = AsyncMock(return_value=triplet)
    mock_repo.set_outcome = AsyncMock(return_value=True)
    notify = AsyncMock(return_value=True)
    with patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("miniapp.backend.routes.writes._sessions_pg_repo", mock_repo), \
         patch("arcana.deeds.sessions._repo", mock_repo), \
         patch("arcana.deeds.sessions.journal.snapshot", AsyncMock(return_value=None)), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/arcana/sessions/s-1/verify", json={"status": "✅ Да"})
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_ritual_result_is_silent(client):
    from arcana.repos.rituals_repo import Ritual
    ritual = Ritual(id="r-1", name="ритуал на защиту")
    mock_repo = MagicMock()
    mock_repo.find_by_id = AsyncMock(return_value=ritual)
    mock_repo.set_result = AsyncMock(return_value=True)
    notify = AsyncMock(return_value=True)
    with patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("miniapp.backend.routes.writes._rituals_pg_repo", mock_repo), \
         patch("arcana.deeds.rituals._repo", mock_repo), \
         patch("arcana.deeds.rituals.journal.snapshot", AsyncMock(return_value=None)), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/arcana/rituals/r-1/result", json={"status": "✅ Сработало"})
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_arcana_work_done_is_silent(client):
    from arcana.repos.works_repo import Work
    pg_work = Work(
        id="42", title="расклад на неделю", priority="Важно",
        deadline_str="", category_str="", has_client=False, status="open", user_id=FAKE_USER_ID,
    )
    mock_repo = MagicMock()
    mock_repo.find_by_id = AsyncMock(return_value=pg_work)
    notify = AsyncMock(return_value=True)
    with patch("miniapp.backend.routes.writes.notify_user", notify), \
         patch("arcana.work_cycle.finish_work", AsyncMock(return_value=True)), \
         patch("miniapp.backend.routes.writes._works_pg_repo", mock_repo), \
         patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes._owned.owns", AsyncMock(return_value=True)), \
         patch("arcana.repos.pg_works_repo.PgWorksRepo", return_value=mock_repo):
        r = client.post("/api/arcana/works/42/done")
    assert r.status_code == 200
    notify.assert_not_awaited()


def test_arcana_accuracy_verify_is_silent(client):
    mock_sess_repo = MagicMock()
    mock_sess_repo.set_outcome = AsyncMock(return_value=True)
    mock_sess_repo.list_all = AsyncMock(return_value=[])
    notify = AsyncMock(return_value=True)
    with patch("core.bot_notify.notify_user", notify), \
         patch("miniapp.backend.routes.arcana_today._pg_sessions_repo", mock_sess_repo), \
         patch("arcana.deeds.sessions._repo", mock_sess_repo), \
         patch("arcana.deeds.sessions.journal.snapshot", AsyncMock(return_value=None)), \
         patch("miniapp.backend.routes.arcana_today._pg_rituals_repo.list_all",
               AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.arcana_today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/arcana/accuracy/verify",
                        json={"id": "s-1", "type": "session", "verdict": "yes"})
    assert r.status_code == 200
    notify.assert_not_awaited()
