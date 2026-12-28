"""tests/test_pg_works_repo.py — unit tests for new PgWorksRepo methods.

Uses an in-memory SQLite DB (mirrors the schema via works_tables.py).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from core.owner import NoOwner
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from arcana.repos.works_repo import Work
from arcana.repos.works_tables import (
    metadata, work_priority, work_status, works, work_repeat, work_day_of_week,
)


# ── Shared in-memory engine ──────────────────────────────────────────────────

@pytest.fixture
def engine():
    # StaticPool: all connections share one underlying DBAPI connection so
    # the in-memory DB persists across multiple engine.connect() calls.
    # Raw SQL: `works.client_id` FK points to `clients` in a different
    # MetaData object, so metadata.create_all() would fail on FK resolution.
    eng = sa.create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with eng.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE clients (id INTEGER PRIMARY KEY)"
        ))
        conn.execute(sa.text(
            "CREATE TABLE work_priority "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, "
            "emoji TEXT, label TEXT NOT NULL, sort INTEGER DEFAULT 0)"
        ))
        conn.execute(sa.text(
            "CREATE TABLE work_status "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, "
            "emoji TEXT, label TEXT NOT NULL, sort INTEGER DEFAULT 0)"
        ))
        for _t in ("work_repeat", "work_day_of_week"):
            conn.execute(sa.text(
                f"CREATE TABLE {_t} "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, "
                "emoji TEXT, label TEXT NOT NULL, sort INTEGER DEFAULT 0)"
            ))
        conn.execute(sa.text(
            "CREATE TABLE works "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
            "deadline TIMESTAMP, reminder TIMESTAMP, category TEXT, "
            "priority_id INTEGER, status_id INTEGER, client_id INTEGER, "
            "repeat_id INTEGER, day_of_week_id INTEGER, repeat_time TEXT, "
            "user_id TEXT, notes TEXT, scheduled_at TIMESTAMP, duration_min INTEGER, duration_source TEXT NOT NULL DEFAULT 'auto', tz_offset SMALLINT, "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        ))
    with eng.begin() as conn:
        conn.execute(work_repeat.insert().values(
            [{"code": "none", "emoji": "", "label": "Нет", "sort": 0},
             {"code": "daily", "emoji": "🔁", "label": "Ежедневно", "sort": 1},
             {"code": "weekly", "emoji": "🔁", "label": "Еженедельно", "sort": 2},
             {"code": "monthly", "emoji": "🔁", "label": "Ежемесячно", "sort": 3}]
        ))
        conn.execute(work_day_of_week.insert().values(
            [{"code": c, "emoji": "", "label": l, "sort": i + 1}
             for i, (c, l) in enumerate(
                 [("mon", "Пн"), ("tue", "Вт"), ("wed", "Ср"), ("thu", "Чт"),
                  ("fri", "Пт"), ("sat", "Сб"), ("sun", "Вс")])]
        ))
        conn.execute(work_priority.insert().values(
            [{"code": "urgent", "emoji": "🔴", "label": "Срочно", "sort": 0},
             {"code": "important", "emoji": "🟡", "label": "Важно", "sort": 1},
             {"code": "later", "emoji": "🟢", "label": "Можно потом", "sort": 2}]
        ))
        conn.execute(work_status.insert().values(
            [{"code": "open", "emoji": "⬜", "label": "В работе", "sort": 0},
             {"code": "done", "emoji": "✅", "label": "Готово", "sort": 1},
             {"code": "archived", "emoji": "🗄️", "label": "Архив", "sort": 2}]
        ))
    return eng


def _insert_work(engine, title="Тест", user="u1", status_code="open",
                 deadline=None, reminder=None, client_id=None):
    with engine.begin() as conn:
        status_row = conn.execute(
            sa.select(work_status.c.id).where(work_status.c.code == status_code)
        ).fetchone()
        prio_row = conn.execute(
            sa.select(work_priority.c.id).where(work_priority.c.code == "later")
        ).fetchone()
        row = conn.execute(
            works.insert().values(
                title=title, status_id=status_row[0],
                priority_id=prio_row[0], user_id=user,
                deadline=deadline, reminder=reminder, client_id=client_id,
            ).returning(works.c.id)
        ).fetchone()
    return str(row[0])


# ── find_by_id ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_find_by_id_returns_work(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, title="Найди меня")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_id(wid, "u1")
    assert result is not None
    assert result.title == "Найди меня"
    assert result.status == "open"
    assert isinstance(result, Work)


@pytest.mark.asyncio
async def test_find_by_id_returns_none_for_missing(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_id("99999", "u1")
    assert result is None


@pytest.mark.asyncio
async def test_find_by_id_invalid_id_returns_none(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_id("not-an-int", "u1")
    assert result is None


# ── list_all ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_all_returns_all_statuses(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Открытая", user="u1", status_code="open")
    _insert_work(engine, title="Готовая", user="u1", status_code="done")
    _insert_work(engine, title="Архив", user="u1", status_code="archived")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.list_all("u1")
    assert len(result) == 3
    statuses = {w.status for w in result}
    assert statuses == {"open", "done", "archived"}


@pytest.mark.asyncio
async def test_list_all_filters_by_user(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Моя", user="u1")
    _insert_work(engine, title="Чужая", user="u2")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.list_all("u1")
    assert len(result) == 1
    assert result[0].title == "Моя"


@pytest.mark.asyncio
async def test_list_all_refuses_an_empty_owner(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="А", user="u1")
    _insert_work(engine, title="Б", user="u2")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        with pytest.raises(NoOwner):
            await repo.list_all("")


# ── find_by_title (#152) ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_find_by_title_matches_substring(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Расклад для Ули", user="u1")
    _insert_work(engine, title="Ритуал очищения", user="u1")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_title("Ули", "u1")
    assert len(result) == 1
    assert result[0].title == "Расклад для Ули"


@pytest.mark.asyncio
async def test_find_by_title_excludes_done(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Готовая работа", user="u1", status_code="done")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_title("работа", "u1")
    assert result == []


@pytest.mark.asyncio
async def test_list_open_excludes_terminal_statuses(engine):
    """#95: /works показывает только открытые — done И archived (soft-delete)
    оба исключены, не только done."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Открытая", user="u1", status_code="open")
    _insert_work(engine, title="Готовая", user="u1", status_code="done")
    _insert_work(engine, title="Архивная", user="u1", status_code="archived")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.list_open("u1")
    assert [w.title for w in result] == ["Открытая"]


@pytest.mark.asyncio
async def test_find_by_title_excludes_archived(engine):
    """#95: title-поиск тоже не должен возвращать архивные работы."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Архивная работа", user="u1", status_code="archived")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_title("работа", "u1")
    assert result == []


@pytest.mark.asyncio
async def test_find_by_title_filters_by_user(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="Общее имя", user="u1")
    _insert_work(engine, title="Общее имя", user="u2")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_title("Общее имя", "u1")
    assert len(result) == 1


@pytest.mark.asyncio
async def test_find_by_title_empty_query_returns_all_open(engine):
    """Пустой query (as used by on_complete_task's id-prefix lookup) → все
    открытые работы пользователя, без фильтра по названию."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    _insert_work(engine, title="А", user="u1")
    _insert_work(engine, title="Б", user="u1")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        result = await repo.find_by_title("", "u1")
    assert len(result) == 2


# ── set_status ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_status_done(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, title="Сделать", status_code="open")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        ok = await repo.set_status(wid, "done", "u1")
        w = await repo.find_by_id(wid, "u1")
    assert ok is True
    assert w is not None
    assert w.status == "done"


@pytest.mark.asyncio
async def test_set_status_archived(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, title="Отменить", status_code="open")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        ok = await repo.set_status(wid, "archived", "u1")
        w = await repo.find_by_id(wid, "u1")
    assert ok is True
    assert w.status == "archived"


@pytest.mark.asyncio
async def test_set_status_returns_false_for_missing(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        ok = await repo.set_status("99999", "done", "u1")
    assert ok is False


# ── set_deadline ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_deadline_updates_field(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, title="Дедлайн")
    new_date = date(2026, 12, 31)
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        ok = await repo.set_deadline(wid, new_date, "u1")
        w = await repo.find_by_id(wid, "u1")
    assert ok is True
    assert w is not None
    assert w.deadline_dt is not None
    assert w.deadline_dt.year == 2026
    assert w.deadline_dt.month == 12
    assert w.deadline_dt.day == 31


@pytest.mark.asyncio
async def test_set_deadline_returns_false_for_missing(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        ok = await repo.set_deadline("99999", date(2026, 1, 1), "u1")
    assert ok is False


# ── row_to_work extended fields ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_find_by_id_populates_deadline_iso(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    dl = datetime(2026, 8, 15, 9, 30, tzinfo=timezone.utc)
    wid = _insert_work(engine, title="Deadline test", deadline=dl)
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        w = await repo.find_by_id(wid, "u1")
    assert w is not None
    assert w.deadline_iso != ""
    assert "2026" in w.deadline_iso
    assert w.deadline_dt is not None


# ── выборки для restore (общий движок напоминаний, паритет с Nexus) ──────────

def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)   # sqlite хранит наивное UTC


@pytest.mark.asyncio
async def test_active_with_past_reminder_only_open_and_past(engine):
    from datetime import timedelta
    from arcana.repos.pg_works_repo import PgWorksRepo
    past = _insert_work(engine, title="прошло", reminder=_utc_now() - timedelta(hours=2))
    _insert_work(engine, title="будущее", reminder=_utc_now() + timedelta(hours=2))
    _insert_work(engine, title="без reminder")
    _insert_work(engine, title="закрыто", status_code="done", reminder=_utc_now() - timedelta(hours=2))
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        got = await PgWorksRepo().active_with_past_reminder("u1")
    assert [w.id for w in got] == [past]


@pytest.mark.asyncio
async def test_active_with_future_deadline_no_reminder(engine):
    from datetime import timedelta
    from arcana.repos.pg_works_repo import PgWorksRepo
    want = _insert_work(engine, title="пинг", deadline=_utc_now() + timedelta(hours=5))
    _insert_work(engine, title="есть reminder", deadline=_utc_now() + timedelta(hours=5),
                 reminder=_utc_now() + timedelta(hours=1))
    _insert_work(engine, title="дедлайн прошёл", deadline=_utc_now() - timedelta(hours=5))
    _insert_work(engine, title="закрыто", status_code="archived", deadline=_utc_now() + timedelta(hours=5))
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        got = await PgWorksRepo().active_with_future_deadline_no_reminder("u1")
    assert [w.id for w in got] == [want]


@pytest.mark.asyncio
async def test_active_recurring_without_reminder(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, title="серия")
    other = _insert_work(engine, title="разовая")
    with engine.begin() as conn:
        conn.execute(works.update().where(works.c.id == int(wid)).values(repeat_time="10:00"))
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        got = await PgWorksRepo().active_recurring_without_reminder("u1")
    assert [w.id for w in got] == [wid] and other not in [w.id for w in got]


@pytest.mark.asyncio
async def test_clear_and_set_reminder(engine):
    from datetime import timedelta
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, reminder=_utc_now() + timedelta(hours=1))
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        assert await repo.clear_reminder(wid, "u1") is True
        assert (await repo.find_by_id(wid, "u1")).reminder_dt is None
        assert await repo.set_reminder(wid, datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc), "u1") is True
        assert (await repo.find_by_id(wid, "u1")).reminder_dt.hour == 7
        assert await repo.clear_reminder("99999", "u1") is False


def _written_deadline(tz_offset):
    """Что репозиторий отправил бы в UPDATE works.deadline (aware-datetime). SQLite смещение
    теряет, поэтому берём значение из выражения, а не из БД."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = None
    conn.execute.return_value.rowcount = 1
    eng = MagicMock()
    eng.begin.return_value.__enter__.return_value = conn
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=eng):
        PgWorksRepo()._set_deadline_sync("5", date(2026, 12, 31), "u1", tz_offset)
    updates = [c.args[0] for c in conn.execute.call_args_list if hasattr(c.args[0], "compile")
               and "UPDATE" in str(c.args[0])]
    return updates[-1].compile().params["deadline"]


def test_set_deadline_with_tz_keeps_local_midnight():
    """Перенос из Mini App: «без времени» = полночь ЛОКАЛЬНОГО дня (МСК → 21:00 UTC накануне),
    а не UTC-полночь — иначе в показе 03:00 и дедлайн-пинг в 03:00."""
    got = _written_deadline(3).astimezone(timezone.utc)
    assert (got.day, got.hour) == (30, 21)


def test_set_deadline_without_tz_keeps_legacy_utc_midnight():
    got = _written_deadline(None).astimezone(timezone.utc)
    assert (got.day, got.hour) == (31, 0)


# ── duration_source: слот Зари ('auto') vs длительность пользователя ('user'), ADR-0043 п. 8 ──

_RITUAL = "✨ Ритуал"
_DL = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)      # 15:00 МСК: явное время → ритуал занимает слот


def _dur_row(engine, wid):
    with engine.connect() as c:
        r = c.execute(sa.select(works.c.duration_min, works.c.duration_source,
                                works.c.scheduled_at).where(works.c.id == int(wid))).fetchone()
    return r[0], r[1], r[2] is not None


async def _make(engine, category=_RITUAL, deadline=_DL, **kw):
    from arcana.repos.pg_works_repo import PgWorksRepo
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        return await PgWorksRepo().create(
            title="Работа", priority="Важно", deadline=deadline, category=category,
            user_id="u1", tz_offset=3, **kw)


@pytest.mark.asyncio
async def test_a_user_duration_is_stored_as_user_and_still_takes_the_slot(engine):
    wid = await _make(engine, duration_min=90)
    assert _dur_row(engine, wid) == (90, "user", True)


@pytest.mark.asyncio
async def test_the_zarya_slot_is_stored_as_auto(engine):
    wid = await _make(engine)
    assert _dur_row(engine, wid) == (60, "auto", True)


@pytest.mark.asyncio
async def test_no_slot_and_no_duration_is_auto_with_nothing(engine):
    wid = await _make(engine, category="📚 Прочее")
    assert _dur_row(engine, wid) == (None, "auto", False)


@pytest.mark.asyncio
async def test_a_user_duration_without_a_slot_is_kept(engine):
    wid = await _make(engine, category="📚 Прочее", duration_min=45)
    assert _dur_row(engine, wid) == (45, "user", False)


@pytest.mark.asyncio
async def test_set_props_duration_marks_it_user(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine)                                   # auto 60
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        assert await PgWorksRepo().set_props(wid, "u1", 3, duration_min=60) is True
    assert _dur_row(engine, wid)[:2] == (60, "user")            # те же 60, но теперь задано пользователем


@pytest.mark.asyncio
async def test_editing_the_slot_never_overwrites_a_user_duration(engine):
    """Сдвиг дедлайна/смена категории пересчитывает слот, но 'user' не трогает."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine, duration_min=90)
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        await PgWorksRepo().set_props(wid, "u1", 3, deadline="2026-12-02T18:00")
        await PgWorksRepo().set_props(wid, "u1", 3, category="🃏 Расклад", deadline="2026-12-03T10:00")
    assert _dur_row(engine, wid) == (90, "user", True)


@pytest.mark.asyncio
async def test_editing_the_slot_fills_an_empty_duration_as_auto(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine, category="📚 Прочее")
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        await PgWorksRepo().set_props(wid, "u1", 3, category=_RITUAL, deadline="2026-12-02T18:00")
    assert _dur_row(engine, wid) == (60, "auto", True)


@pytest.mark.asyncio
async def test_clearing_a_user_duration_returns_to_the_auto_slot(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine, duration_min=90)
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        await PgWorksRepo().set_props(wid, "u1", 3, duration_min=None, deadline="2026-12-01T15:00")
    assert _dur_row(engine, wid) == (60, "auto", True)


@pytest.mark.asyncio
async def test_clearing_a_user_duration_without_a_slot_leaves_nothing(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine, category="📚 Прочее", duration_min=45)
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        await PgWorksRepo().set_props(wid, "u1", 3, duration_min=None)
        w = await PgWorksRepo().find_by_id(wid, "u1")
    assert (w.duration_min, w.duration_source) == (None, "auto")


@pytest.mark.asyncio
async def test_the_work_model_carries_the_source(engine):
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = await _make(engine, duration_min=90)
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        w = await PgWorksRepo().find_by_id(wid, "u1")
    assert (w.duration_min, w.duration_source) == (90, "user")


@pytest.mark.parametrize("asking", ["somebody-else", "u1"])
@pytest.mark.asyncio
async def test_a_work_of_another_owner_or_of_nobody_is_not_found(engine, asking):
    """#367: every read and write by number asks for the owner; a work without one belongs to nobody."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    wid = _insert_work(engine, user="" if asking == "u1" else "u1")
    repo = PgWorksRepo()
    with patch("arcana.repos.pg_works_repo.get_engine", return_value=engine):
        assert await repo.find_by_id(wid, asking) is None
        assert await repo.set_status(wid, "done", asking) is False
        assert await repo.set_deadline(wid, date(2026, 1, 1), asking) is False
        assert await repo.set_reminder(wid, datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc), asking) is False
        assert await repo.clear_reminder(wid, asking) is False
        assert await repo.set_props(wid, asking, 3, priority="urgent") is False
        assert await repo.mark_done(wid, asking) is False
        assert await repo.snapshot(wid, asking) is None
    with engine.connect() as conn:
        row = conn.execute(sa.select(works.c.deadline, works.c.reminder).where(works.c.id == int(wid))).one()
    assert tuple(row) == (None, None)
