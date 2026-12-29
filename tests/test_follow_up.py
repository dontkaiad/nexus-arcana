"""#492, пункты 3, 4 и 6: живое напоминание. Настоящий движок и правила, придуманные дела, без модели и без PG."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core import follow_up
from core import follow_up_rules as rules
from core.reminder_scheduler import ReminderAdapter, ReminderItem, ReminderScheduler

TZ = timezone(timedelta(hours=3))
CHAT = 111


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, day, hh, mm, tzinfo=TZ)


def wall(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


class Store(ReminderAdapter):
    name = "fake"
    ask_reminder = "Сделано?"
    ask_deadline = "Сделала?"
    feminine = True

    def __init__(self):
        super().__init__()
        self.items: dict = {}
        self.asked_time: list = []
        self.booked: set = set()

    def add(self, item_id, title, reminder="", deadline="", repeat="Нет", duration=None):
        self.items[item_id] = dict(id=item_id, title=title, reminder=reminder, deadline=deadline, repeat=repeat,
                                   status="open", duration=duration)

    async def get(self, item_id):
        row = self.items.get(item_id)
        return SimpleNamespace(**row) if row else None

    def deadline_removed(self, raw):
        return not raw.deadline

    def to_item(self, raw, tz_offset):
        return ReminderItem(id=raw.id, title=raw.title, repeat=raw.repeat, reminder_wall=raw.reminder,
                            deadline_wall=raw.deadline, duration_min=raw.duration, raw=raw)

    async def complete(self, item_id, title, **kw):
        self.items[item_id]["status"] = "done"
        return f"✅ {title} — сделано. 💅"

    async def snooze(self, item_id, title, when, **kw):
        self.items[item_id]["reminder"] = when
        return ""

    async def move(self, item, reminder_wall, deadline_wall, tz_offset):
        if reminder_wall:
            self.items[item.id]["reminder"] = reminder_wall
        if deadline_wall:
            self.items[item.id]["deadline"] = deadline_wall

    async def clear_reminder(self, item_id):
        self.items[item_id]["reminder"] = ""

    async def archive(self, item_id, *, tg_id=0):
        self.items[item_id]["status"] = "archived"

    def ask_time(self, tg_id, item_id, title):
        self.asked_time.append(item_id)

    async def keeps_its_time(self, raw):
        return raw.id in self.booked


class Chat:
    """Что видит пользователь: живые сообщения по порядку."""

    def __init__(self):
        self.messages: dict = {}
        self.rings = 0

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, **kw):
        self.rings += 1
        self.messages[self.rings] = (text, reply_markup)
        return SimpleNamespace(message_id=self.rings)

    async def delete_message(self, chat_id, message_id):
        del self.messages[message_id]

    async def edit_message_text(self, text, chat_id, message_id, parse_mode=None, reply_markup=None):
        self.messages[message_id] = (text, reply_markup)

    def texts(self):
        return [t for t, _ in self.messages.values()]

    def buttons(self):
        return [[b.text for b in row] for _, kb in self.messages.values() if kb for row in kb.inline_keyboard]


class Jobs:
    def add_job(self, func, **kw):
        pass

    def remove_job(self, job_id):
        raise KeyError(job_id)


@pytest.fixture
def world():
    follow_up.reset()
    store, chat = Store(), Chat()
    flow = ReminderScheduler(adapter=store)
    flow.init(chat, Jobs())

    async def ring(item_id, when, deadline=False, **kw):
        row = store.items[item_id]
        return await follow_up.ring(flow, item_id=item_id, title=row["title"],
                                    anchor=row["deadline"] if deadline else row["reminder"], deadline=deadline,
                                    targets=[CHAT], tz_offset=3, recurring=row["repeat"] != "Нет", now=when, **kw)

    async def tick(when):
        await follow_up.tick(flow, now=when)

    async def press(act, item_id, when):
        return await follow_up.press(flow, act=act, item_id=item_id, tg_id=CHAT, chat_id=CHAT, tz_offset=3, now=when)

    return SimpleNamespace(store=store, chat=chat, flow=flow, ring=ring, tick=tick, press=press)


async def test_one_task_is_one_live_message_and_three_rings_a_day(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    await world.tick(at(19, 12, 59))
    assert world.chat.rings == 1
    for moment in (at(19, 13), at(19, 14, 30), at(19, 19), at(19, 20, 30), at(19, 21, 50)):
        await world.tick(moment)
    assert world.chat.rings == 3 and len(world.chat.messages) == 1


async def test_deadline_replaces_the_reminder_message(world):
    world.store.add("1", "отправить отчёт", reminder=wall(at(19, 12)), deadline=wall(at(19, 15)))
    await world.ring("1", at(19, 12))
    await world.ring("1", at(19, 15), deadline=True)
    assert world.chat.texts() == ["⏰ <b>Дедлайн:</b> отправить отчёт\n\nСделала?"]


async def test_several_unanswered_become_one_message_with_own_buttons(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    world.store.add("2", "оплатить интернет", reminder=wall(at(19, 12, 20)))
    await world.ring("1", at(19, 12))
    await world.ring("2", at(19, 12, 20))
    await world.tick(at(19, 13, 30))
    assert world.chat.texts() == ["🔔 <b>Ждут ответа:</b>\n• полить цветы\n• оплатить интернет"]
    assert world.chat.buttons() == [["✅ полить цветы", "❌ Не сделала"], ["✅ оплатить интернет", "❌ Не сделала"]]
    await world.press("done", "1", at(19, 13, 31))
    assert "✅ полить цветы — сделано" in world.chat.texts()[0] and "• оплатить интернет" in world.chat.texts()[0]
    assert world.chat.buttons() == [["✅ оплатить интернет", "❌ Не сделала"]]


async def test_a_task_moved_after_its_ring_is_not_asked_about_at_the_old_hour(world):
    """The reminder is wiped once it is sent, so only the new deadline tells that she has moved the thing."""
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)), deadline=wall(at(19, 14)))
    await world.ring("1", at(19, 12))
    world.store.items["1"].update(reminder="", deadline=wall(at(19, 18, 30)))
    await world.tick(at(19, 13, 5))
    assert world.chat.rings == 1 and follow_up.threads("fake") == []
    assert world.chat.texts() == ["⏰ полить цветы — перенесено на сегодня в 18:30"]


async def test_a_task_that_was_not_moved_is_asked_again(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)), deadline=wall(at(19, 14)))
    await world.ring("1", at(19, 12))
    world.store.items["1"]["reminder"] = ""
    await world.tick(at(19, 13, 5))
    assert world.chat.rings == 2


async def test_a_long_task_is_asked_about_when_it_is_over(world):
    world.store.add("1", "разобрать полку", reminder=wall(at(19, 12)), deadline=wall(at(19, 12)), duration=240)
    await world.ring("1", at(19, 12))
    world.store.items["1"]["reminder"] = ""
    for hour in (13, 14, 15):
        await world.tick(at(19, hour, 30))
    assert world.chat.rings == 1
    await world.tick(at(19, 16, 1))
    assert world.chat.rings == 2


async def test_quiet_at_night(world):
    world.store.add("1", "принять витамины", reminder=wall(at(19, 21, 30)))
    await world.ring("1", at(19, 21, 30))
    await world.tick(at(19, 22, 40))
    assert world.chat.rings == 1


async def test_a_day_without_answer_moves_to_tomorrow_and_can_be_undone(world):
    world.store.add("1", "разобрать полку", reminder=wall(at(19, 14)), deadline=wall(at(19, 18)))
    await world.ring("1", at(19, 14))
    await world.tick(at(19, 22))
    assert world.chat.rings == 1 and world.chat.texts() == ["➡️ разобрать полку — перенесла на завтра в 14:00"]
    assert world.store.items["1"]["reminder"] == wall(at(20, 14))
    assert world.chat.buttons() == [["↩️ Вернуть"]]
    assert await world.press("back", "1", at(19, 22, 5)) == "Вернула"
    assert world.store.items["1"]["reminder"] == wall(at(19, 14))
    assert world.store.items["1"]["deadline"] == wall(at(19, 18))


async def test_moved_three_times_asks_once(world):
    world.store.add("1", "записаться к мастеру", reminder=wall(at(19, 14)))
    for day in (19, 20, 21):
        await world.ring("1", at(day, 14))
        await world.tick(at(day, 22))
    await world.ring("1", at(22, 14))
    await world.tick(at(22, 22))
    assert "Уже 3 раза переезжало. Ещё нужно?" in world.chat.texts()[0]
    assert world.chat.buttons() == [["Завтра", "На выходных"], ["Не буду делать"]]
    rings = world.chat.rings
    await world.tick(at(23, 14))
    assert world.chat.rings == rings and world.store.items["1"]["reminder"] == wall(at(22, 14))


async def test_a_meeting_does_not_move_by_itself(world):
    world.store.add("1", "созвон с подрядчиком", reminder=wall(at(19, 11)))
    await world.ring("1", at(19, 11))
    await world.tick(at(19, 12))
    assert world.chat.buttons() == [["✅ Состоялось", "⏰ Перенести"], ["Отменилось"]]
    await world.tick(at(19, 22))
    assert world.store.items["1"]["reminder"] == wall(at(19, 11))


async def test_a_record_with_a_booking_does_not_move_either(world):
    world.store.add("1", "стрижка", reminder=wall(at(19, 11)))
    world.store.booked.add("1")
    await world.ring("1", at(19, 11))
    await world.tick(at(19, 22))
    assert world.store.items["1"]["reminder"] == wall(at(19, 11))


async def test_recurring_is_one_line_without_missed_and_never_moved_by_us(world):
    world.store.add("1", "покормить Тучку", reminder=wall(at(19, 9)), repeat="Ежедневно")
    await world.ring("1", at(19, 9))
    await world.ring("1", at(20, 9))
    assert world.chat.texts() == ["🔔 <b>Напоминание:</b> покормить Тучку\n\nСделано?"]
    await world.tick(at(20, 22))
    assert world.store.items["1"]["reminder"] == wall(at(19, 9))
    assert await world.press("done", "1", at(20, 23)) == "✅"      # вечером кнопки ещё работают


async def test_not_done_offers_ready_buttons_in_the_same_message(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    assert world.chat.buttons() == [["✅ Сделала", "❌ Не сделала"], ["⏳ В процессе"]]
    await world.press("no", "1", at(19, 12, 1))
    assert world.chat.buttons() == [["Через час", "Вечером"], ["Завтра", "На неделе"], ["Другое время", "Не буду делать"]]
    await world.press("at_tomorrow", "1", at(19, 12, 2))
    assert world.chat.texts() == ["⏰ полить цветы — напомню завтра в 12:00"] and world.chat.rings == 1
    assert world.store.items["1"]["reminder"] == wall(at(20, 12))


async def test_other_time_stops_the_rings_and_waits(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    await world.press("other", "1", at(19, 12, 1))
    await world.tick(at(19, 14))
    assert world.store.asked_time == ["1"] and world.chat.rings == 1


async def test_answer_elsewhere_silences_the_chat(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    world.store.add("2", "оплатить интернет", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    await world.ring("2", at(19, 12))
    world.store.items["1"]["status"] = "done"                  # закрыли в приложении
    world.store.items["2"]["reminder"] = wall(at(21, 10))      # перенесли через агента
    for moment in (at(19, 13), at(19, 19), at(19, 22)):
        await world.tick(moment)
    assert world.chat.rings == 2 and follow_up.threads("fake") == []
    assert world.chat.texts() == ["✅ полить цветы — уже закрыто",
                                  "⏰ оплатить интернет — перенесено на 21 декабря в 10:00"]
    assert await world.press("done", "1", at(19, 23)) == "Это уже закрыто"


async def test_dropping_a_task_archives_it(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    await world.press("drop", "1", at(19, 12, 1))
    assert world.store.items["1"]["status"] == "archived"
    assert world.chat.texts() == ["🗑 полить цветы — не буду делать"]


@pytest.mark.parametrize("title,meeting", [("Созвон по проекту", True), ("встреча с Пончиком", True),
                                           ("позвонить в банк", False), ("полить цветы", False)])
def test_what_counts_as_a_meeting(title, meeting):
    assert rules.is_meeting(title) is meeting


@pytest.mark.parametrize("text,want", [
    ("завтра в 10", "2026-12-20T10:00"),
    ("напомни через 2 часа", "2026-12-19T14:00"),
    ("20 декабря в 18:30", "2026-12-20T18:30"),
    ("в понедельник", "2026-12-21T12:00"),
    ("давай в 19", "2026-12-19T19:00"),
    ("завтра после работы", None),
    ("когда-нибудь", None),
])
def test_ordinary_times_are_read_by_code(text, want):
    assert rules.wall_from_reply(text, 3, "2026-12-19T12:00", now=at(19, 12)) == want


@pytest.mark.parametrize("now,choice,want", [
    (at(19, 12), "hour", "2026-12-19T13:00"),
    (at(19, 12), "evening", "2026-12-19T19:00"),
    (at(19, 20), "evening", "2026-12-19T22:00"),
    (at(19, 12), "tomorrow", "2026-12-20T14:00"),
    (at(16, 12), "week", "2026-12-21T14:00"),          # +3 дня — суббота → понедельник
])
def test_ready_buttons_are_counted_by_code(now, choice, want):
    assert rules.quick_wall(choice, now, "14:00") == want


def test_each_bot_implements_every_answer():
    """Паритет: у Задачи и у Работы есть свой ответ на каждую кнопку."""
    from arcana.reminder_adapter import ArcanaReminderAdapter
    from nexus.handlers import tasks
    for cls in (ArcanaReminderAdapter, type(tasks._flow.adapter)):
        for name in ("complete", "snooze", "move", "archive", "ask_time"):
            assert getattr(cls, name) is not getattr(ReminderAdapter, name), (cls.__name__, name)


# ── находки симулятора (tests/reminder_sim.py) ───────────────────────────────
async def test_a_timezone_change_keeps_the_night_quiet(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 20)))
    await world.ring("1", at(19, 20))

    async def east(tg_id):
        return 9

    world.store.current_tz = east                    # в новом поясе уже 03:30 ночи
    await world.tick(at(19, 21, 30))
    assert world.chat.rings == 1
    assert follow_up.get_thread("fake", "1")["tz"] == 9


async def test_an_undeletable_old_message_loses_its_buttons(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))

    async def too_old(chat_id, message_id):
        raise TimeoutError("message can't be deleted")

    async def strip(chat_id, message_id, reply_markup=None):
        world.chat.messages[message_id] = (world.chat.messages[message_id][0], reply_markup)

    world.chat.delete_message, world.chat.edit_message_reply_markup = too_old, strip
    await world.ring("1", at(22, 12))
    assert [kb is not None for _, kb in world.chat.messages.values()] == [False, True]


async def test_a_deadline_later_today_counts_into_the_three_rings(world):
    world.store.add("1", "позвонить мастеру", reminder=wall(at(19, 12)), deadline=wall(at(19, 19, 30)))
    await world.ring("1", at(19, 12))
    for moment in (at(19, 13), at(19, 14, 30), at(19, 19, 1)):
        await world.tick(moment)
    await world.ring("1", at(19, 19, 30), deadline=True)
    for moment in (at(19, 20, 31), at(19, 21, 50)):
        await world.tick(moment)
    assert world.chat.rings == 3


async def test_a_forgotten_thread_leaves_no_live_buttons(world):
    world.store.add("1", "разобрать полку", reminder=wall(at(1, 12)))
    await world.ring("1", at(1, 12))
    await world.tick(at(12, 12))
    assert world.chat.buttons() == [] and "осталось в списке" in world.chat.texts()[0]


async def test_done_on_an_old_message_still_closes_the_open_task(world):
    world.store.add("1", "разобрать полку", reminder=wall(at(1, 12)))
    assert await world.press("done", "1", at(12, 12)) == "✅ Отметила"
    assert world.store.items["1"]["status"] == "done"
    assert await world.press("done", "1", at(12, 13)) == "Это уже закрыто"


async def test_a_time_removed_in_the_app_is_not_brought_back(world):
    world.store.add("1", "полить цветы", deadline=wall(at(19, 12)))
    await world.ring("1", at(19, 12), deadline=True)
    world.store.items["1"]["deadline"] = ""                       # убрали срок из приложения
    await world.tick(at(19, 22))
    assert world.store.items["1"]["deadline"] == "" and not world.chat.buttons()
    assert "время убрано" in world.chat.texts()[0]


async def test_undo_does_not_overwrite_a_later_edit(world):
    world.store.add("1", "полить цветы", deadline=wall(at(19, 12)))
    await world.ring("1", at(19, 12), deadline=True)
    await world.tick(at(19, 22))                                  # переехало на завтра
    for new in ("", wall(at(27, 9))):
        world.store.items["1"]["deadline"] = new                  # потом поправили из приложения
        assert await world.press("back", "1", at(19, 22, 5)) != "Вернула"
        assert world.store.items["1"]["deadline"] == new and not world.chat.buttons()
        if not new:
            world.store.items["1"]["deadline"] = wall(at(20, 12))
            await world.ring("1", at(20, 12), deadline=True)
            await world.tick(at(20, 22))


def test_each_bot_speaks_of_itself_in_its_own_gender():
    from arcana.reminder_adapter import ArcanaReminderAdapter
    from nexus.handlers.tasks import _NexusReminderAdapter
    assert _NexusReminderAdapter().said("Убрал", "Убрала") == "Убрал"
    assert ArcanaReminderAdapter().said("Убрал", "Убрала") == "Убрала"


async def test_a_reminder_cleared_after_it_was_sent_stays_unanswered(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)))
    await world.ring("1", at(19, 12))
    world.store.items["1"]["reminder"] = ""                       # так делает движок после разовой отправки
    await world.tick(at(19, 13))
    assert world.chat.buttons() and "время убрано" not in world.chat.texts()[0]


async def test_an_unanswered_series_keeps_its_buttons_after_the_sweep(world):
    """Проход сам сдвигает серию и звонит: свой сдвиг — не чужая правка."""
    from unittest.mock import patch

    store = world.store
    yesterday = datetime.now(TZ).replace(second=0, microsecond=0) - timedelta(days=1, minutes=5)
    store.add("1", "выпить витамины", reminder=wall(yesterday), repeat="Ежедневно")

    async def owner_groups():
        return {"u": [CHAT]}, {CHAT: 3}

    async def past(user_id):
        return [await store.get("1")]

    async def shift_series(item, reminder, deadline, tz_offset):
        store.items[item.id]["reminder"] = reminder

    store.owner_groups, store.fetch_past_reminder, store.shift_series = owner_groups, past, shift_series
    await world.flow.restore(periodic=True)
    assert world.chat.rings == 1 and store.items["1"]["reminder"] > wall(yesterday)      # серия сдвинута, позвонили
    assert world.chat.buttons() and "перенесено" not in world.chat.texts()[0]


async def test_undo_does_not_overwrite_the_deadline_edited_after_the_move(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 12)), deadline=wall(at(19, 13)))
    await world.ring("1", at(19, 12))
    await world.tick(at(19, 22))                                   # оба срока прошли: переехали
    world.store.items["1"]["deadline"] = wall(at(30, 12))          # дедлайн поправили из приложения
    assert await world.press("back", "1", at(19, 22, 5)) != "Вернула"
    assert world.store.items["1"]["deadline"] == wall(at(30, 12))


async def test_a_meeting_is_not_asked_about_before_it_happens(world):
    world.store.add("1", "созвон с подрядчиком", reminder=wall(at(19, 10)), deadline=wall(at(19, 15)))
    await world.ring("1", at(19, 10))
    for moment in (at(19, 11, 5), at(19, 14)):
        await world.tick(moment)
        assert "Состоялось?" not in "".join(world.chat.texts())
    await world.ring("1", at(19, 15), deadline=True)
    await world.tick(at(19, 22, 1))                               # срок прошёл — в итоге дня спрашиваем
    assert "Состоялось?" in "".join(world.chat.texts())


async def test_a_record_with_its_deadline_ahead_is_not_moved(world):
    """Дедлайн впереди позвонит сам: перенос напоминания давал лишний звонок и оставлял старое задание дедлайна."""
    world.store.add("1", "полить цветы", reminder=wall(at(19, 21)), deadline=wall(at(20, 21)))
    await world.ring("1", at(19, 21))
    await world.tick(at(19, 22, 1))
    assert world.store.items["1"]["deadline"] == wall(at(20, 21))
    assert world.store.items["1"]["reminder"] == wall(at(19, 21))
    assert world.chat.buttons() and "перен" not in world.chat.texts()[0]


async def test_the_cap_counts_a_calendar_day_and_leaves_room_for_the_scheduled_ring(world):
    """Первый звонок ночью, повторы назавтра и ежедневный звонок того же дня — всё равно не больше трёх за день."""
    # так звонит проход: серию сдвинул на следующий раз (сегодня вечером) и напомнил про пропущенный
    world.store.add("1", "выпить витамины", reminder=wall(at(20, 22, 30)), repeat="Ежедневно")
    await world.ring("1", at(19, 22, 30))
    before = world.chat.rings
    for moment in (at(20, 9, 1), at(20, 10, 5), at(20, 12), at(20, 19, 1), at(20, 21)):
        await world.tick(moment)
    assert world.chat.rings - before == 2                           # третье место — звонку в 22:30
    await world.ring("1", at(20, 22, 30))
    await world.tick(at(20, 23, 40))
    assert world.chat.rings - before == 3


async def test_a_zone_change_does_not_read_a_series_as_edited(world):
    world.store.add("1", "выпить витамины", reminder=wall(at(20, 10)), repeat="Ежедневно")
    await world.ring("1", at(19, 10))

    async def current_tz(tg_id):
        return 5

    world.store.current_tz = current_tz                             # серия живёт по местным часам: стена та же
    await world.tick(at(19, 10, 30))
    assert world.chat.buttons() and "перенесено" not in world.chat.texts()[0]


async def test_a_series_due_later_today_keeps_its_place_in_the_cap(world):
    world.store.add("1", "выпить витамины", reminder=wall(at(19, 22, 50)), repeat="Ежедневно")
    await world.ring("1", at(19, 22, 50))                           # в базе следующий раз ещё не проставлен
    before = world.chat.rings
    for moment in (at(20, 9, 1), at(20, 10, 5), at(20, 19, 1), at(20, 21)):
        await world.tick(moment)
    assert world.chat.rings - before == 2


async def test_a_deadline_ping_after_the_end_of_day_keeps_its_buttons(world):
    world.store.add("1", "полить цветы", reminder=wall(at(19, 10)), deadline=wall(at(19, 23)))
    await world.ring("1", at(19, 10))
    await world.tick(at(19, 22, 1))
    await world.ring("1", at(19, 23), deadline=True)
    await world.tick(at(19, 23, 2))
    assert world.store.items["1"]["deadline"] == wall(at(19, 23))
    assert world.chat.buttons() and "перен" not in "".join(world.chat.texts())


@pytest.mark.parametrize("deadline,moment", [((19, 18, 30), (19, 19, 1)), ((19, 21, 30), (19, 22, 1))])
async def test_a_task_with_a_duration_pings_at_its_end(world, deadline, moment):
    """Дедлайн с длительностью звонит в конце дела: место под этот звонок держим, и переносить рано."""
    world.store.add("1", "полить цветы", reminder=wall(at(19, 10)), deadline=wall(at(*deadline)))
    plain = world.store.to_item
    world.store.to_item = lambda raw, tz: replace(plain(raw, tz), duration_min=60)
    await world.ring("1", at(19, 10))
    await world.tick(at(19, 11, 5))
    await world.tick(at(*moment))
    assert world.chat.rings == 2 and world.store.items["1"]["deadline"] == wall(at(*deadline))


@pytest.mark.parametrize("left,rings", [("", 0), (wall(at(19, 23)), 1)], ids=["cleared", "kept"])
async def test_a_deadline_removed_in_the_app_does_not_ping(world, left, rings):
    """Приложение Арканы не снимает задание у живого бота: стёртый дедлайн не должен звонить по старому заданию."""
    world.store.add("1", "полить цветы", deadline=wall(at(19, 23)))
    jobs = {}
    world.flow.init(world.chat, SimpleNamespace(add_job=lambda func, **kw: jobs.update({kw["id"]: func})))
    world.store.now = lambda: at(19, 10)
    await world.flow.schedule_deadline_check(CHAT, "полить цветы", wall(at(19, 23)), "1", 3)
    world.store.items["1"]["deadline"] = left
    await jobs["deadline_1"]()
    assert world.chat.rings == rings
