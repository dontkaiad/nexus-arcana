"""#492: «Не буду делать» и «Отменилось» — «Вернуть» под тем же сообщением и вопрос про запись. Оба бота, настоящая база."""
from __future__ import annotations

import asyncio

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from arcana.reminder_adapter import ArcanaReminderAdapter
from arcana.repos.pg_works_repo import PgWorksRepo
from core import follow_up
from core.booking import repo as bookings
from core.reminder_scheduler import ReminderScheduler
from nexus.handlers import tasks as nexus_tasks
from core.repos.pg_tasks_repo import PgTasksRepo
from reminder_sim import OWNER_ID

CHAT = 111
TZ = timezone(timedelta(hours=3))


class Chat:
    def __init__(self):
        self.messages: dict = {}
        self.sent = 0

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.sent += 1
        self.messages[self.sent] = (text, reply_markup)
        return SimpleNamespace(message_id=self.sent, chat=SimpleNamespace(id=chat_id), text=text)

    async def edit_message_text(self, text, chat_id, message_id, parse_mode=None, reply_markup=None):
        self.messages[message_id] = (text, reply_markup)

    async def delete_message(self, chat_id, message_id):
        self.messages.pop(message_id, None)

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.messages[message_id] = (self.messages[message_id][0], reply_markup)

    @property
    def last(self) -> str:
        return self.messages[max(self.messages)][0]

    def acts(self) -> list:
        kb = self.messages[max(self.messages)][1]
        return [b.callback_data.split(":")[1] for row in (kb.inline_keyboard if kb else []) for b in row]


class Jobs:
    def __init__(self):
        self.ids: set = set()

    def add_job(self, func, id=None, **kw):
        self.ids.add(id)

    def remove_job(self, job_id):
        self.ids.remove(job_id)


def wall(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


@pytest.fixture(params=["nexus", "arcana"])
async def bot(request):
    """Дело с дедлайном через два часа; звонок только что пришёл."""
    follow_up.reset()
    now = datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)
    due = now + timedelta(hours=2)
    if request.param == "nexus":
        adapter, repo = nexus_tasks._NexusReminderAdapter(), PgTasksRepo()
        item_id = await repo.create("", {"Задача": {"title": [{"text": {"content": "встреча с Пончиком"}}]},
                                         "Статус": {"status": {"name": "In progress"}},
                                         "Дедлайн": {"date": {"start": f"{wall(due)}:00+03:00"}},
                                         "🪪 Пользователи": {"relation": [{"id": OWNER_ID}]}})
        read, link = (lambda i: repo.retrieve_page(i, OWNER_ID)), "nexus_task_id"
    else:
        adapter, repo = ArcanaReminderAdapter(), PgWorksRepo()
        item_id = await repo.create("встреча с Пончиком", deadline=due, user_id=OWNER_ID, tz_offset=3)
        read, link = (lambda i: PgWorksRepo().find_by_id(i, OWNER_ID)), "arcana_work_id"
    flow = ReminderScheduler(adapter=adapter)
    chat, jobs = Chat(), Jobs()
    flow.init(chat, jobs)
    await follow_up.ring(flow, item_id=str(item_id), title="встреча с Пончиком", anchor=wall(due), deadline=True,
                         targets=[CHAT], tz_offset=3, recurring=False, now=now)
    made: list = []

    async def book(ahead: bool = True):
        start = datetime.now(timezone.utc) + timedelta(hours=26 if ahead else -26)
        b = await bookings.create_booking(user_id=OWNER_ID, context="friends", start_at=start,
                                          end_at=start + timedelta(hours=1), status="confirmed", requester_tg_id=555001)
        await bookings.set_booking_link(b.id, user_id=b.user_id, **{link: str(item_id)})
        made.append(b.id)
        return b.id

    async def press(act: str, at: datetime = now):
        return await follow_up.press(flow, act=act, item_id=str(item_id), tg_id=CHAT, chat_id=CHAT, tz_offset=3, now=at)

    async def record():
        row = await read(str(item_id))
        return SimpleNamespace(status=adapter.status_of(row).lower(), item=adapter.to_item(row, 3))

    async def status_of_booking(booking_id):
        return (await bookings.get_booking(booking_id=booking_id, user_id=OWNER_ID)).status

    friend = AsyncMock(return_value=True)
    with patch.object(nexus_tasks, "_notify_friend_via_zarya", friend), \
         patch("core.booking.owner_cancel.notify_friend", friend), \
         patch.object(nexus_tasks, "delete_task_reminder", AsyncMock()), \
         patch.object(nexus_tasks, "get_user_id", AsyncMock(return_value=OWNER_ID)):
        yield SimpleNamespace(flow=flow, chat=chat, jobs=jobs, id=str(item_id), now=now, book=book, press=press,
                              record=record, booking=status_of_booking, friend=friend)
    for booking_id in made:
        await bookings.set_booking_status(booking_id, "declined", user_id=OWNER_ID)


async def test_drop_can_be_taken_back_the_same_day(bot):
    before = await bot.record()
    await bot.press("drop")
    assert (await bot.record()).status == "archived" and bot.chat.acts() == ["back"]
    await bot.press("back")
    after = await bot.record()
    assert after.status == before.status
    assert (after.item.deadline_wall, after.item.reminder_wall) == (before.item.deadline_wall, before.item.reminder_wall)
    assert f"deadline_{bot.id}" in bot.jobs.ids and "done" in bot.chat.acts()


async def test_the_way_back_closes_with_the_day(bot):
    await bot.press("drop")
    await follow_up.tick(bot.flow, now=bot.now.replace(hour=23, minute=50))
    assert bot.chat.acts() == ["back"]
    await follow_up.tick(bot.flow, now=bot.now + timedelta(days=1))
    assert bot.chat.acts() == [] and "не буду делать" in bot.chat.last
    assert await bot.press("back", bot.now + timedelta(days=1)) != "Вернула"
    assert (await bot.record()).status == "archived"


async def test_one_press_writes_nothing_to_the_friend(bot):
    booking_id = await bot.book()
    before = await bot.record()
    await bot.press("drop")
    assert "Отменить запись и сообщить?" in bot.chat.last and bot.chat.acts() == ["tell", "keep"]
    assert (await bot.record()).status == before.status and await bot.booking(booking_id) == "confirmed"
    bot.friend.assert_not_awaited()


async def test_keep_changes_nothing(bot):
    booking_id = await bot.book()
    before = await bot.record()
    await bot.press("drop")
    await bot.press("keep")
    assert (await bot.record()).status == before.status and await bot.booking(booking_id) == "confirmed"
    assert "done" in bot.chat.acts()
    bot.friend.assert_not_awaited()


async def test_cancel_and_tell_writes_once_and_the_record_can_still_return(bot):
    booking_id = await bot.book()
    await bot.press("drop")
    await bot.press("tell")
    await bot.press("tell")                                                        # двойное нажатие
    assert (await bot.record()).status == "archived"
    assert await bot.booking(booking_id) == "cancelled_by_owner"
    bot.friend.assert_awaited_once()
    await bot.press("back")
    assert (await bot.record()).status != "archived" and "сообщение уже ушло" in bot.chat.last
    assert await bot.booking(booking_id) == "cancelled_by_owner"


async def test_a_past_meeting_is_dropped_without_a_question(bot):
    booking_id = await bot.book(ahead=False)
    await bot.press("drop")
    assert (await bot.record()).status == "archived" and await bot.booking(booking_id) == "confirmed"
    bot.friend.assert_not_awaited()


async def test_the_old_arcana_button_asks_too():
    from arcana.bot import arcana_reminder_flow
    from arcana.handlers import work_reminder_kb as kb

    follow_up.reset()
    item_id = str(await PgWorksRepo().create("встреча с Пончиком", user_id=OWNER_ID, tz_offset=3))
    start = datetime.now(timezone.utc) + timedelta(hours=26)
    b = await bookings.create_booking(user_id=OWNER_ID, context="arcana", start_at=start,
                                      end_at=start + timedelta(hours=1), status="confirmed", requester_tg_id=555001)
    await bookings.set_booking_link(b.id, user_id=b.user_id, arcana_work_id=item_id)
    chat = Chat()
    chat.messages[1] = ("старое сообщение", None)
    call = SimpleNamespace(data=f"work_delete_{item_id}", from_user=SimpleNamespace(id=CHAT), answer=AsyncMock(),
                           message=SimpleNamespace(text="🔔 Напоминание: встреча", message_id=1,
                                                   chat=SimpleNamespace(id=CHAT)))
    with patch.object(arcana_reminder_flow, "_bot_getter", lambda: chat), \
         patch("core.shared_handlers.get_user_tz", AsyncMock(return_value=3)):
        await kb.work_delete(call)
    assert chat.acts() == ["tell", "keep"]
    assert (await PgWorksRepo().find_by_id(item_id, OWNER_ID)).status != "archived"
    await bookings.set_booking_status(b.id, "declined", user_id=OWNER_ID)


async def test_a_failed_cancel_keeps_the_record_and_the_buttons(bot):
    booking_id = await bot.book()
    before = await bot.record()
    await bot.press("drop")
    with patch("core.booking.repo.set_booking_status", AsyncMock(side_effect=RuntimeError("db is away"))):
        answer = await bot.press("tell")
    assert "Не получилось отменить запись" in answer and "Не получилось отменить запись" in bot.chat.last
    assert bot.chat.acts() == ["tell", "keep"]
    assert (await bot.record()).status == before.status and await bot.booking(booking_id) == "confirmed"
    bot.friend.assert_not_awaited()
    await bot.press("tell")                                                        # база вернулась: всё как обычно
    assert (await bot.record()).status == "archived" and await bot.booking(booking_id) == "cancelled_by_owner"
    bot.friend.assert_awaited_once()


async def test_two_presses_at_once_write_once_and_the_way_back_survives(bot):
    await bot.book()
    before = await bot.record()
    await bot.press("drop")
    await asyncio.gather(bot.press("tell"), bot.press("tell"))
    bot.friend.assert_awaited_once()
    await bot.press("back")
    assert (await bot.record()).status == before.status


async def test_dropping_what_is_already_cancelled_says_so(bot):
    repo = PgTasksRepo() if isinstance(bot.flow.adapter, type(nexus_tasks._NexusReminderAdapter())) else PgWorksRepo()
    if isinstance(repo, PgTasksRepo):
        await repo.set_status(bot.id, "Archived", (await repo.retrieve_for_job(bot.id)).user_id)
    else:
        await repo.set_status(bot.id, "archived", OWNER_ID)
    assert await bot.press("drop") == "Уже отменено"
    assert "уже отменено" in bot.chat.last and "back" not in bot.chat.acts()
