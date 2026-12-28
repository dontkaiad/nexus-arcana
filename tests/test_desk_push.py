"""ADR-0082: the computer rings first, Telegram says what stayed unanswered. The real database, a made-up browser."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from core import desk_push, follow_up
from core import follow_up_rules as rules
from core.reminder_scheduler import ReminderScheduler
from core.repos.pg_tasks_repo import PgTasksRepo
from miniapp.backend.routes import push as routes
from nexus.handlers import tasks as nexus_tasks
from reminder_sim import OWNER_ID
from test_follow_up_drop import CHAT, TZ, Chat, Jobs, wall

BROWSER = ("https://fcm.googleapis.com/fcm/send/made-up", "p" * 87, "a" * 22)


class QuietChat(Chat):
    """Also takes the silent flag of the evening message."""
    silent = None

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, disable_notification=False):
        self.silent = disable_notification
        return await super().send_message(chat_id, text, parse_mode, reply_markup)


@pytest.fixture
async def ring():
    """A task of the owner whose reminder rings at noon; the browser is subscribed."""
    follow_up.reset()
    desk_push.reset()
    desk_push.add(OWNER_ID, *BROWSER)
    now = datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)
    repo, flow = PgTasksRepo(), ReminderScheduler(adapter=nexus_tasks._NexusReminderAdapter())
    chat, jobs = QuietChat(), Jobs()
    flow.init(chat, jobs)
    sent: list = []

    async def send(user_id, payload):
        sent.append((user_id, payload))
        return box.taken

    async def make(title="полить цветы", deadline=False):
        task_id = str(await repo.create("", {
            "Задача": {"title": [{"text": {"content": title}}]}, "Статус": {"status": {"name": "In progress"}},
            "🪪 Пользователи": {"relation": [{"id": OWNER_ID}]}}))
        first = await follow_up.ring(flow, item_id=task_id, title=title, anchor=wall(now), deadline=deadline, targets=[CHAT],
                                     tz_offset=3, recurring=False, now=now)
        return task_id, first

    def later(seconds):
        return (now + timedelta(seconds=seconds)).timestamp()

    def card(task_id):
        return follow_up.get_card(follow_up.get_thread("task", task_id)["card_id"])

    box = SimpleNamespace(taken=True, flow=flow, chat=chat, jobs=jobs, sent=sent, make=make, now=now, later=later, card=card, repo=repo)
    with patch.object(desk_push, "send", send), patch.object(follow_up, "get_user_id", AsyncMock(return_value=OWNER_ID)), \
         patch.object(follow_up, "config", SimpleNamespace(allowed_ids=[CHAT])), \
         patch.object(nexus_tasks, "get_user_id", AsyncMock(return_value=OWNER_ID)), \
         patch.object(nexus_tasks, "_get_user_tz", AsyncMock(return_value=3)), \
         patch.object(nexus_tasks, "save_task_reminder", AsyncMock()) as saved, \
         patch.object(nexus_tasks, "delete_task_reminder", AsyncMock()), \
         patch.object(routes, "_flow", lambda: flow):
        box.saved = saved
        yield box
    desk_push.reset()
    follow_up.reset()


async def test_shown_on_the_computer_telegram_waits_then_says_it_once(ring):
    task_id, first = await ring.make()
    assert first is follow_up.HELD and ring.chat.sent == 0
    assert ring.sent[0][0] == OWNER_ID and ring.sent[0][1]["title"] == "полить цветы"
    assert follow_up.desk_mark("task", ring.card(task_id)["card_id"], "shown")
    await follow_up.settle(ring.flow, ring.later(rules.DESK_SHOWN_SEC + 5))
    assert ring.chat.sent == 0
    await follow_up.settle(ring.flow, ring.later(rules.DESK_ANSWER_SEC + 5))
    await follow_up.settle(ring.flow, ring.later(rules.DESK_ANSWER_SEC + 95))
    assert ring.chat.sent == 1 and "полить цветы" in ring.chat.last and "done" in ring.chat.acts()
    ring.saved.assert_awaited_once()                      # a reply to that message still finds the task


async def test_a_sleeping_computer_does_not_hold_the_reminder(ring):
    await ring.make()
    await follow_up.settle(ring.flow, ring.later(rules.DESK_SHOWN_SEC + 1))
    assert ring.chat.sent == 1


async def test_the_browser_refused_telegram_rings_at_once(ring):
    ring.taken = False
    _, first = await ring.make()
    assert first is not follow_up.HELD and ring.chat.sent == 1


async def test_no_subscription_everything_as_before(ring):
    desk_push.reset()
    _, first = await ring.make()
    assert ring.chat.sent == 1 and ring.sent == [] and first.message_id == 1


async def test_done_on_the_computer_closes_the_task_and_telegram_is_silent(ring):
    task_id, _ = await ring.make()
    got = await routes.act(routes.Press(id=task_id, act="done"), who=(CHAT, OWNER_ID))
    assert got["ok"] and (await ring.repo.retrieve_for_job(task_id)).status == "Done"
    await follow_up.settle(ring.flow, ring.later(rules.DESK_ANSWER_SEC + 5))
    assert ring.chat.sent == 0
    # a second press, from a notification that stayed on the screen
    assert (await routes.act(routes.Press(id=task_id, act="done"), who=(CHAT, OWNER_ID)))["ok"]


async def test_in_an_hour_from_the_computer(ring):
    task_id, _ = await ring.make()
    with patch.object(nexus_tasks, "_postpone_reminder", AsyncMock(return_value=(SimpleNamespace(ok=True), ""))) as moved:
        assert (await routes.act(routes.Press(id=task_id, act="hour"), who=(CHAT, OWNER_ID)))["ok"]
    moved.assert_awaited_once()
    with pytest.raises(HTTPException) as e:               # already answered: the worker shows that it was not taken
        await routes.act(routes.Press(id=task_id, act="hour"), who=(CHAT, OWNER_ID))
    assert e.value.status_code == 409


async def test_closed_in_the_app_meanwhile_nothing_is_sent(ring):
    task_id, _ = await ring.make()
    await ring.repo.set_props(task_id, {"Статус": {"status": {"name": "Done"}}})
    await follow_up.settle(ring.flow, ring.later(rules.DESK_ANSWER_SEC + 5))
    assert ring.chat.sent == 0


async def test_opened_by_her_telegram_does_not_repeat_and_the_hour_rings_again(ring):
    task_id, _ = await ring.make()
    mark = routes.Mark(id=task_id, card=ring.card(task_id)["card_id"])
    assert (await routes.seen(mark, who=(CHAT, OWNER_ID)))["ok"]
    await follow_up.settle(ring.flow, ring.later(rules.DESK_ANSWER_SEC + 5))
    assert ring.chat.sent == 0
    await follow_up.tick(ring.flow, now=(ring.now + timedelta(minutes=61)).astimezone(timezone.utc))
    assert len(ring.sent) == 2 and ring.chat.sent == 0


async def test_the_evening_question_gets_a_silent_message(ring):
    task_id, _ = await ring.make()
    follow_up.desk_mark("task", ring.card(task_id)["card_id"], "seen")
    await follow_up.tick(ring.flow, now=ring.now.replace(hour=22, minute=5).astimezone(timezone.utc))
    assert ring.chat.sent == 1 and ring.chat.silent is True and ring.chat.acts() == ["back"]


async def test_telegram_did_not_take_it_the_next_pass_tries_again(ring):
    await ring.make()
    with patch.object(ring.chat, "send_message", AsyncMock(side_effect=RuntimeError("net"))):
        await follow_up.settle(ring.flow, ring.later(400))
    await follow_up.settle(ring.flow, ring.later(490))
    assert ring.chat.sent == 1


async def test_a_task_of_another_owner_is_not_touched(ring):
    task_id, _ = await ring.make()
    mark = routes.Mark(id=task_id, card=ring.card(task_id)["card_id"])
    for call in (routes.act(routes.Press(id=task_id, act="done"), who=(5, "someone-else")),
                 routes.seen(mark, who=(5, "someone-else")), routes.shown(mark, who=(5, "someone-else"))):
        with pytest.raises(HTTPException) as e:
            await call
        assert e.value.status_code == 404
    assert (await ring.repo.retrieve_for_job(task_id)).status != "Done"


# ── the browsers and the key ─────────────────────────────────────────────────
@pytest.mark.parametrize("url,ok", [
    ("https://fcm.googleapis.com/fcm/send/x", True), ("https://web.push.apple.com/x", True),
    ("http://fcm.googleapis.com/x", False), ("https://fcm.googleapis.com.example.org/x", False),
    ("https://fcm.googleapis.com:8443/x", False), ("https://a@fcm.googleapis.com/x", False),
    ("https://127.0.0.1/x", False), ("https://push.apple.com.example.org/x", False), ("https://[bad", False), ("", False)])
def test_only_push_services_of_browsers(url, ok):
    assert desk_push.allowed(url) is ok


def test_the_key_stays_the_same_and_is_a_point():
    key = desk_push.public_key()
    assert key == desk_push.public_key() and "=" not in key
    raw = base64.urlsafe_b64decode(key + "=")
    assert len(raw) == 65 and raw[0] == 4


async def test_a_browser_that_is_gone_is_forgotten():
    desk_push.reset()
    desk_push.add(OWNER_ID, *BROWSER)
    with patch.object(desk_push, "_post", lambda sub, data: 410):
        assert await desk_push.send(OWNER_ID, {"id": "1"}) is False
    assert not desk_push.is_on(OWNER_ID)


async def test_no_answer_of_the_push_service_is_not_taken():
    desk_push.reset()
    desk_push.add(OWNER_ID, *BROWSER)
    for code in (0, 429, 500):
        with patch.object(desk_push, "_post", lambda sub, data, c=code: c):
            assert await desk_push.send(OWNER_ID, {"id": "1"}) is False
    assert desk_push.is_on(OWNER_ID)
    desk_push.reset()


def test_the_payload_is_closed_to_the_push_service_and_opens_in_the_browser():
    import http_ece
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    mine, secret = ec.generate_private_key(ec.SECP256R1()), b"0123456789abcdef"
    b64 = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")  # noqa: E731
    sub = {"endpoint": BROWSER[0], "keys": {"auth": b64(secret), "p256dh": b64(mine.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint))}}
    data = json.dumps({"title": "полить цветы"}, ensure_ascii=False)
    with patch("requests.sessions.Session.post", return_value=SimpleNamespace(status_code=201, text="", headers={})) as plain, \
         patch("requests.post", plain):
        assert desk_push._post(sub, data) == 201
    sent = plain.call_args.kwargs
    assert "полить".encode() not in sent["data"]
    headers = {k.lower(): str(v) for k, v in sent["headers"].items()}
    assert headers["ttl"] == str(desk_push.TTL_SEC) and desk_push.public_key() in headers["authorization"]
    assert http_ece.decrypt(sent["data"], private_key=mine, auth_secret=secret).decode() == data


def test_every_route_wants_the_owner():
    from fastapi.testclient import TestClient
    from miniapp.backend.app import app
    client = TestClient(app)
    assert client.get("/api/push/key").status_code == 401
    for path in ("subscribe", "unsubscribe", "shown", "seen", "act"):
        assert client.post(f"/api/push/{path}", json={}).status_code == 401
