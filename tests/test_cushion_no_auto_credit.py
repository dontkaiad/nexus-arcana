"""#493: the cushion changes only by an explicit action; the rollback of the old automatic credits.

Amounts are invented."""
from __future__ import annotations

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
import ast
import asyncio
import pathlib
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa

from core.repos.cushion_table import cushion, cushion_transactions
from core.repos.pg_cushion_repo import PgCushionRepo, _repo as cushion_repo
from nexus.handlers import finance
from scripts import cushion_payday_rollback as script
from nexus.handlers import finance_budget_save

ROOT = pathlib.Path(__file__).resolve().parents[1]


async def test_period_without_records_is_unknown_not_saved():
    data = {"доходы": [], "постоянные": [], "цели": [{"name": "Телефон", "target": 111}], "долги": [],
            "лимиты": [], "подушка": {"balance": 1, "target": 999}}
    with patch.object(finance, "_get_payday", AsyncMock(return_value=1)), \
         patch.object(finance._repo, "query_records", AsyncMock(return_value=[])), \
         patch.object(finance_budget_save, "_get_limits", AsyncMock(return_value={"привычки": 700})), patch.object(finance, "_get_limits", AsyncMock(return_value={"привычки": 700})), \
         patch.object(finance_budget_save, "_load_budget_data", AsyncMock(return_value=data)), patch.object(finance, "_load_budget_data", AsyncMock(return_value=data)):
        text, saved = await finance_budget_save._budget_period_review("u")
    assert saved == 0.0
    assert "Данных нет" in text
    assert "сэкономила" not in text.lower() and "💡" not in text


async def test_bot_start_on_payday_sends_and_writes_nothing():
    """The real main() and its startup hooks, on the first day of a period; only the outside world is faked."""
    from nexus import nexus_bot

    bot = AsyncMock()
    scheduler = MagicMock()
    hooks = []

    async def polling(*a, **k):
        for hook in hooks:
            await hook()

    dp = MagicMock()
    dp.startup.register = hooks.append
    dp.start_polling = polling
    add = AsyncMock()
    with patch.object(nexus_bot, "bot", bot), patch.object(nexus_bot, "dp", dp), \
         patch("nexus.handlers.tasks.init_scheduler", lambda b: None), \
         patch("nexus.handlers.tasks._scheduler", scheduler), \
         patch("nexus.handlers.tasks.restore_reminders_on_startup", AsyncMock()), \
         patch("miniapp.backend.server.run_api_in_background", AsyncMock()), \
         patch("core.data_paths.migrate_legacy_dbs", lambda *a: None), \
         patch("core.data_paths.log_persistent_dbs", lambda *a: None), \
         patch.object(nexus_bot, "log_version", lambda *a: None), \
         patch.object(nexus_bot, "start_heartbeat", lambda: None), \
         patch.object(finance, "_get_payday", AsyncMock(return_value=datetime.now().day)), \
         patch.object(cushion_repo, "add_to_balance", add):
        await nexus_bot.main()
        await asyncio.sleep(0)
    assert hooks
    add.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    jobs = [c.kwargs.get("id") for c in scheduler.add_job.call_args_list]
    assert jobs and "budget_payday_review" not in jobs


def test_no_caller_of_the_removed_senders():
    gone = ("maybe_payday_reminder", "_send_payday_review", "proactive_budget_review")
    for folder in ("nexus", "core", "miniapp/backend", "arcana"):
        for path in (ROOT / folder).rglob("*.py"):
            names = {getattr(n, "id", None) or getattr(n, "attr", None) or getattr(n, "name", None)
                     for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))}
            assert not names & set(gone), path


# ── rollback ────────────────────────────────────────────────────────────────

@pytest.fixture
def engine():
    """The real table of the test Postgres (CHECK and the unique index of the migration); owned by this file."""
    from core.db import get_engine
    eng = get_engine()

    def clean():
        with eng.begin() as conn:
            conn.execute(cushion_transactions.delete())
            conn.execute(cushion.delete())

    clean()
    with patch("core.repos.pg_cushion_repo._get_engine", return_value=eng):
        yield eng
    clean()


async def _seed():
    await cushion_repo.add_to_balance("u", 100, source="manual")
    await cushion_repo.add_to_balance("u", 700, source="payday_auto", note="план 200 + экономия 500 · период 2026-10")
    await cushion_repo.add_to_balance("u", 300, source="payday_auto", note="план 300 + экономия 0 · период 2026-11")


def _snapshot(engine):
    with engine.connect() as conn:
        rows = conn.execute(sa.select(cushion_transactions.c.id, cushion_transactions.c.amount,
                                      cushion_transactions.c.source).order_by(cushion_transactions.c.id)).fetchall()
        balance = conn.execute(sa.select(cushion.c.balance)).scalar_one()
    return [tuple(r) for r in rows], float(balance)


async def _records(**k):
    return [] if k["date_from"].startswith("2026-10") else [MagicMock()]


async def test_dry_run_reads_only(engine):
    await _seed()
    before = _snapshot(engine)
    with patch.object(script._finance_repo, "query_records", _records):
        out = "\n".join(await script.run(1))
    assert _snapshot(engine) == before
    assert "ЗАПИСЕЙ О ТРАТАХ НЕТ" in out and "записей о тратах 1" in out
    assert "баланс 1,100₽ → после отката 100₽" in out and "ничего не записано" in out


async def test_apply_reverses_with_new_rows_and_only_once(engine):
    await _seed()
    old_rows, _ = _snapshot(engine)
    with patch.object(script._finance_repo, "query_records", _records):
        first = await script.run(1, apply=True)
        after = _snapshot(engine)
        second = await script.run(1, apply=True)
    assert first[-1] == "откачено записей: 2" and second[-1] == "откачено записей: 0"
    assert first[-2].endswith("после записи 100₽, совпало")
    assert _snapshot(engine) == after
    rows, balance = after
    assert rows[:3] == old_rows and balance == 100
    assert [(float(a), s) for _, a, s in rows[3:]] == [(-700, "payday_rollback"), (-300, "payday_rollback")]


async def test_ids_narrow_the_rollback(engine):
    await _seed()
    tx = (await cushion_repo.list_auto_entries_all_owners("payday_auto"))[0]
    with patch.object(script._finance_repo, "query_records", _records):
        await script.run(1, apply=True, ids={tx.id})
    assert _snapshot(engine)[1] == 400


async def test_a_reversal_renamed_by_a_downgrade_is_not_repeated(engine):
    await _seed()
    with patch.object(script._finance_repo, "query_records", _records):
        await script.run(1, apply=True)
        with engine.begin() as conn:
            conn.execute(cushion_transactions.update().where(cushion_transactions.c.source == "payday_rollback")
                         .values(source="manual"))
        again = await script.run(1, apply=True)
    assert again[-1] == "откачено записей: 0" and _snapshot(engine)[1] == 100


async def test_concurrent_deposits_are_all_kept(engine):
    await cushion_repo.add_to_balance("u", 1)
    await asyncio.gather(*[cushion_repo.add_to_balance("u", 10) for _ in range(8)])
    assert _snapshot(engine)[1] == 81


@pytest.mark.parametrize("value", ["", " , "])
def test_empty_ids_is_refused(value):
    with patch("sys.argv", ["x", "--ids", value, "--apply"]), patch.object(script, "_main", AsyncMock()) as run, \
         pytest.raises(SystemExit):
        script.main()
    run.assert_not_called()


async def test_database_refuses_a_second_reversal(engine):
    await _seed()
    tx = (await cushion_repo.list_auto_entries_all_owners("payday_auto"))[0]
    assert await PgCushionRepo().reverse_entry("payday_auto", tx.id) == 400
    assert await PgCushionRepo().reverse_entry("payday_auto", tx.id) is None
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(cushion_transactions.insert().values(
            user_id="u", amount=-1, source="payday_rollback", note=f"откат начисления #{tx.id}"))


@pytest.mark.parametrize("note,created,payday,expected", [
    ("период 2026-10", date(2026, 11, 1), 1, (date(2026, 10, 1), date(2026, 10, 31))),
    ("период 2026-12", date(2027, 1, 5), 5, (date(2026, 12, 5), date(2027, 1, 4))),
    ("взнос", date(2026, 1, 1), 1, (date(2025, 12, 1), date(2025, 12, 31))),
    ("период 2026-02", date(2026, 3, 31), 31, (date(2026, 2, 28), date(2026, 3, 30))),
])
def test_period_of(note, created, payday, expected):
    assert script.period_of(note, created, payday) == expected
