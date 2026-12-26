"""Who booked and what they may do with it (#578). A real database, invented people."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from core.booking import repo as bkrepo
from core.booking.slots import Slot, covers
from core.booking.tables import booking, booking_availability, booking_meeting_type
from core.db import get_engine
from miniapp.backend.app import app
from miniapp.backend.routes import booking as bk

UID = "test-requester-owner"
OWNER_TG, FRIEND_TG, OTHER_TG = 111, 555001, 555002
MSK = timezone(timedelta(hours=3))
DAY = date(2031, 1, 15)          # ahead of the database clock too: «upcoming» is asked of the database


def at(hour: int) -> str:
    return datetime.combine(DAY, time(hour), tzinfo=MSK).isoformat()


def _clean():
    from arcana.repos.works_tables import works
    from nexus.repos.tasks_tables import tasks
    with get_engine().begin() as conn:
        for table in (booking, booking_availability, works, tasks):
            conn.execute(table.delete().where(table.c.user_id == UID))


@pytest.fixture
def env():
    _clean()
    with get_engine().begin() as conn:
        for context in ("friends", "arcana"):
            conn.execute(booking_availability.insert().values(
                user_id=UID, context=context, specific_date=DAY, start_time=time(15), end_time=time(19), min_notice_hours=0, max_advance_days=3650))
    bk._anon.clear()
    who = {"p": bk.Principal(role="guest")}
    app.dependency_overrides[bk.booking_principal] = lambda: who["p"]
    said = AsyncMock(return_value=True)
    with patch.object(bk, "_owner_user_id", AsyncMock(return_value=UID)), \
         patch("core.bot_notify.notify_user", said), \
         patch("core.bot_notify.telegram_person", AsyncMock(return_value=("", ""))), \
         patch("core.bot_notify.notify_booking_log_background"), \
         patch("core.config.config.allowed_ids", [OWNER_TG]):
        client = TestClient(app)

        def as_(tg_id=None, role="guest"):
            who["p"] = bk.Principal(role=role, tg_id=tg_id)
            return client

        yield as_, said
    app.dependency_overrides.pop(bk.booking_principal, None)
    _clean()


def book(client, context="friends", start=15, **more):
    body = {"context": context, "start": at(start), "note": "кофе", "requester_name": "Тучка", "requester_contact": "@tuchka_example", **more}
    return client.post("/api/booking/book", json=body)


def kinds() -> dict:
    """What the site does before a practice is asked for, then the rows themselves."""
    TestClient(app).get("/api/booking/meeting-types?context=arcana")
    with get_engine().connect() as conn:
        rows = conn.execute(sa.select(booking_meeting_type.c.slug, booking_meeting_type.c.id)
                            .where(booking_meeting_type.c.context == "arcana")).all()
    return dict(rows)


def work_of(booking_id: int):
    from arcana.repos.works_tables import works
    with get_engine().connect() as conn:
        work_id = conn.execute(sa.select(booking.c.arcana_work_id).where(booking.c.id == booking_id)).scalar()
        if work_id is None:
            return None
        return conn.execute(sa.select(works.c.title, works.c.category).where(works.c.id == int(work_id))).first()


def test_only_a_consultation_is_offered_and_the_old_kinds_are_switched_off_once(env):
    as_, _ = env
    row = booking_meeting_type
    old = dict(user_id=UID, context="arcana", slug="practice-ritual", title="Ритуал")
    mine = sa.and_(row.c.user_id == UID, row.c.context == "arcana")
    offered = lambda: [t["title"] for t in as_().get("/api/booking/meeting-types?context=arcana").json()["types"]]   # noqa: E731
    with get_engine().begin() as conn:
        conn.execute(row.delete().where(mine))
        conn.execute(row.insert().values(**old))
    assert offered() == ["Консультация"]
    with get_engine().begin() as conn:               # switched on by the owner again: it stays on
        conn.execute(row.update().where(mine, row.c.slug == "practice-ritual").values(active=True))
    assert set(offered()) == {"Консультация", "Ритуал"}
    with get_engine().begin() as conn:
        conn.execute(row.delete().where(mine, row.c.slug == "practice-ritual"))


def test_a_switched_off_kind_stays_off(env):
    first = kinds()
    mine = booking_meeting_type.c.id == first["practice-consult"]
    try:
        with get_engine().begin() as conn:
            conn.execute(booking_meeting_type.update().where(mine).values(active=False))
        assert kinds() == first
        with get_engine().connect() as conn:
            assert conn.execute(sa.select(booking_meeting_type.c.active).where(mine)).scalar() is False
    finally:
        with get_engine().begin() as conn:
            conn.execute(booking_meeting_type.update().where(mine).values(active=True))


def test_a_chain_of_slots_covers_and_a_gap_does_not():
    base = datetime(2030, 1, 1, 10, tzinfo=timezone.utc)
    hour = timedelta(hours=1)
    slots = [Slot(base, base + hour), Slot(base + hour, base + 2 * hour), Slot(base + 3 * hour, base + 4 * hour)]
    assert covers(slots, base, base + 2 * hour)
    assert not covers(slots, base, base + 3 * hour)
    assert not covers(slots, base + hour / 2, base + hour)


def test_a_signed_in_booking_is_moved_and_cancelled_by_that_account_only(env):
    as_, _ = env
    made = book(as_(FRIEND_TG, "friend"), hours=2).json()
    token = made["token"]
    for stranger, status in ((as_(OTHER_TG, "friend"), 403),):
        assert stranger.post(f"/api/booking/request/{token}/move", json={"start": at(16)}).status_code == status
        assert stranger.post(f"/api/booking/{token}/cancel").status_code == status
        assert stranger.post(f"/api/booking/request/{token}/note", json={"note": "чай"}).status_code == status
        assert stranger.get("/api/booking/mine").json() == {"bookings": []}
    nobody = as_()
    assert nobody.post(f"/api/booking/{token}/cancel").status_code == 401
    assert nobody.get("/api/booking/mine").status_code == 401
    assert nobody.post(f"/api/booking/request/{token}/move", json={"start": at(16)}).status_code == 401

    friend = as_(FRIEND_TG, "friend")
    assert [b["token"] for b in friend.get("/api/booking/mine").json()["bookings"]] == [token]
    # its own hours do not stand in its way; past the end of the window there is no room
    moved = friend.post(f"/api/booking/request/{token}/move", json={"start": at(16)})
    assert moved.status_code == 200 and moved.json()["status"] == "confirmed"
    assert friend.post(f"/api/booking/request/{token}/move", json={"start": at(18)}).status_code == 409
    assert friend.post(f"/api/booking/{token}/cancel").json()["status"] == "cancelled_by_requester"


def test_a_taken_slot_is_not_moved_into(env):
    as_, _ = env
    first = book(as_(FRIEND_TG, "friend"), start=15).json()
    second = book(as_(OTHER_TG, "friend"), start=17).json()
    got = as_(OTHER_TG, "friend").post(f"/api/booking/request/{second['token']}/move", json={"start": first["start"]})
    assert got.status_code == 409


def test_without_signing_in_a_name_and_a_contact_are_asked_and_the_token_is_the_key(env):
    as_, said = env
    nobody = as_()
    assert book(nobody, "arcana", requester_contact=" ").status_code == 422
    assert book(nobody, "arcana", requester_name="").status_code == 422
    made = book(nobody, "arcana", meeting_type_id=kinds()["practice-consult"], note="<b>x</b>")
    assert made.status_code == 200 and made.json()["status"] == "pending"
    token = made.json()["token"]
    text = said.await_args.args[1]
    assert "/api/" not in text and "<b>x</b>" not in text and "&lt;b&gt;x" in text
    assert nobody.get(f"/api/booking/request/{token}").json()["kind"] == "Консультация"
    assert nobody.post(f"/api/booking/{token}/cancel").json()["status"] == "cancelled_by_requester"


def test_a_moved_practice_waits_again_and_its_kind_reaches_the_work(env):
    as_, _ = env
    made = book(as_(), "arcana", meeting_type_id=kinds()["practice-consult"]).json()
    with patch("miniapp.backend.routes.booking._caller_uid", AsyncMock(return_value=UID)):
        from miniapp.backend.auth import current_user_id
        app.dependency_overrides[current_user_id] = lambda: OWNER_TG
        try:
            assert as_().post(f"/api/booking/requests/{made['id']}/confirm").status_code == 200
        finally:
            app.dependency_overrides.pop(current_user_id, None)
    assert tuple(work_of(made["id"])) == ("🔮 Тучка: консультация", "🃏 Расклад")
    moved = as_().post(f"/api/booking/request/{made['token']}/move", json={"start": at(17)}).json()
    assert moved["status"] == "pending" and work_of(made["id"]) is None


def test_the_calendar_file_is_for_a_confirmed_booking_of_the_caller(env):
    as_, _ = env
    meeting = book(as_(FRIEND_TG, "friend")).json()
    got = as_(FRIEND_TG, "friend").get(f"/api/booking/request/{meeting['token']}/event.ics")
    assert got.headers["content-type"].startswith("text/calendar") and "SUMMARY:Встреча с Кай" in got.text
    assert as_(OTHER_TG, "friend").get(f"/api/booking/request/{meeting['token']}/event.ics").status_code == 403
    waiting = book(as_(), "arcana", start=17).json()
    assert as_().get(f"/api/booking/request/{waiting['token']}/event.ics").status_code == 404


def test_requests_without_signing_in_are_counted_per_address(env):
    as_, _ = env
    with patch.object(bk, "busy_intervals", AsyncMock(return_value=[])), \
         patch("core.booking.slots.busy_intervals", AsyncMock(return_value=[])):          # the same hour every time
        codes = [book(as_(), "arcana").status_code for _ in range(bk.ANON_PER_DAY + 1)]
        assert codes == [200] * bk.ANON_PER_DAY + [429]
        assert book(as_(FRIEND_TG, "friend"), "arcana").status_code == 200       # a signed-in one is not counted


def test_a_meeting_type_of_another_context_is_refused(env):
    as_, _ = env
    assert book(as_(FRIEND_TG, "friend"), meeting_type_id=kinds()["practice-consult"]).status_code == 400


def test_the_pictures_are_named_pictures_where_the_system_does_not_know_webp():
    with patch("starlette.responses.guess_type", return_value=(None, None)):
        got = TestClient(app).get("/assets/zarya-keys.webp", headers={"host": "booking.heylark.dev"})
    assert got.headers["content-type"] == "image/webp"


def test_assets_of_the_booking_host_are_cached_long_and_only_there():
    client = TestClient(app)
    got = client.get("/assets/key-1.webp", headers={"host": "booking.heylark.dev"})
    assert got.status_code == 200 and "max-age=2592000" in got.headers["cache-control"]
    assert client.get("/assets/../index.html", headers={"host": "booking.heylark.dev"}).status_code in (200, 404)
    assert client.get("/assets/%2e%2e%2findex.html", headers={"host": "booking.heylark.dev"}).status_code == 404
    other = client.get("/assets/key-1.webp", headers={"host": "core.heylark.dev"})
    assert "max-age=2592000" not in other.headers.get("cache-control", "")


def test_the_old_admin_is_for_the_owner_only():
    client = TestClient(app, follow_redirects=False)
    host = {"host": "booking.heylark.dev"}
    assert client.get("/admin", headers=host).status_code == 303
    app.dependency_overrides[bk.booking_principal] = lambda: bk.Principal(role="admin", tg_id=OWNER_TG)
    try:
        page = client.get("/admin", headers=host)
    finally:
        app.dependency_overrides.pop(bk.booking_principal, None)
    assert page.status_code == 200 and "safe(await r.json())" in page.text


def test_the_owner_learns_how_to_answer_a_guest_and_the_log_does_not(env):
    logged = []
    as_, said = env
    with patch("core.bot_notify.notify_booking_log_background", logged.append):
        made = book(as_(), "arcana", requester_contact="@tuchka_example <i>")
    assert made.status_code == 200
    assert any("@tuchka_example &lt;i&gt;" in c.args[1] for c in said.await_args_list)
    assert logged and not any("tuchka_example" in text for text in logged)
    assert "contact" not in as_().get(f"/api/booking/request/{made.json()['token']}").json()


def test_a_friend_without_access_no_longer_moves_a_meeting(env):
    as_, _ = env
    token = book(as_(FRIEND_TG, "friend")).json()["token"]
    assert as_(FRIEND_TG, "guest").post(f"/api/booking/request/{token}/move", json={"start": at(17)}).status_code == 403
    assert as_(FRIEND_TG, "guest").post(f"/api/booking/{token}/cancel").status_code == 200


def test_the_status_says_who_may_change_it_and_a_guest_sees_no_owner_id(env):
    as_, _ = env
    token = book(as_(FRIEND_TG, "friend")).json()["token"]
    assert as_().get(f"/api/booking/request/{token}").json()["can_change"] is False
    assert as_(FRIEND_TG, "friend").get(f"/api/booking/request/{token}").json()["can_change"] is True
    kinds()
    types = as_().get("/api/booking/meeting-types?context=arcana").json()["types"]
    assert types and not any("user_id" in t for t in types)


def test_a_signed_in_guest_is_named_by_telegram_not_by_the_form(env):
    as_, said = env
    with patch("core.bot_notify.telegram_person", AsyncMock(return_value=("Рыжик", "@ryzhik_example"))):
        made = book(as_(OTHER_TG), "arcana", requester_name="", requester_contact="").json()
    assert made["requester_name"] == "Рыжик"
    assert "@ryzhik_example" in said.await_args.args[1]
    with get_engine().connect() as conn:
        assert conn.execute(sa.select(booking.c.requester_contact).where(booking.c.id == made["id"])).scalar() == "@ryzhik_example"


async def test_telegram_person_reads_the_chat_and_is_quiet_when_there_is_none():
    from core import bot_notify
    with patch.object(bot_notify, "_token_for", return_value="t"), \
         patch.object(bot_notify, "_post", AsyncMock(return_value={"first_name": "Рыжик", "last_name": "Тестовый", "username": "ryzhik_example"})):
        assert await bot_notify.telegram_person(1) == ("Рыжик Тестовый", "@ryzhik_example")
    with patch.object(bot_notify, "_token_for", return_value="t"), patch.object(bot_notify, "_post", AsyncMock(return_value=None)):
        assert await bot_notify.telegram_person(1) == ("", "")


def test_a_visitor_is_called_by_the_first_word_of_the_name_the_owner_wrote(env):
    as_, _ = env
    bk._tg_names.clear()
    asked = AsyncMock(return_value=("Пончик Тестовый", ""))
    me = lambda *who: as_(*who).get("/api/booking/me").json()["name"]   # noqa: E731
    with patch("core.auth_grants.get_display_name", AsyncMock(return_value="Рыжик с работы")), patch("core.bot_notify.telegram_person", asked):
        assert me(FRIEND_TG, "friend") == "Рыжик" and me(OTHER_TG) == "Рыжик"
        assert me() == "" and me(OWNER_TG, "admin") == ""
        asked.assert_not_awaited()
    with patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), patch("core.bot_notify.telegram_person", asked):
        assert [me(FRIEND_TG, "friend") for _ in range(3)] == ["Пончик"] * 3
        assert asked.await_count == 1
        assert me(OTHER_TG) == ""                       # not one of hers: no name
    bk._tg_names.clear()


def test_what_is_not_a_name_is_not_said():
    from core.auth_grants import call_name
    assert [call_name(x) for x in ("🖤", "x_X", "7", "", None, "Анна-Мария Т.")] == ["", "", "", "", "", "Анна-Мария"]
