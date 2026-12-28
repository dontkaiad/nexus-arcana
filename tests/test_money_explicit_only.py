"""#510: the cushion, goals and debts change only by the owner's explicit action. Amounts are invented.

The guard walks the call graph up from every write to these three: the chain has to end at a button, a Mini App
write or a command the owner typed. A new scheduler job, startup hook or message handler that reaches a write
fails here."""
from __future__ import annotations

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
import ast
import pathlib
from contextlib import ExitStack
from collections import defaultdict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa

import core.pending_kv as kv
from core.repos.cushion_table import cushion, cushion_transactions
from core.repos.debts_table import debts
from core.repos.goals_table import goals
from core.repos.pg_cushion_repo import _repo as cushion_repo
from core.repos.pg_debts_repo import _repo as debt_repo
from core.repos.pg_goals_repo import _repo as goals_repo
from nexus.handlers import finance
from scripts import cushion_overflow_rollback as overflow_script
from nexus.handlers import finance_windfall
from nexus.handlers import finance_money
from nexus.handlers import finance_budget_save

ROOT = pathlib.Path(__file__).resolve().parents[1]
FOLDERS = ("nexus", "core", "arcana", "miniapp/backend")

# ── static guard ────────────────────────────────────────────────────────────

MONEY_REPOS = {"pg_cushion_repo": {"_cushion_repo", "cushion_repo"}, "pg_goals_repo": {"_goals_repo"},
               "pg_debts_repo": {"_debt_repo"}}
RECEIVERS = set().union(*MONEY_REPOS.values())
MUTATORS = {"add_to_balance", "reverse_entry", "add_saved", "set_status", "upsert", "reduce_amount", "deactivate"}

# a write the owner typed herself; buttons and Mini App writes are recognised by their decorator
TYPED_COMMANDS = {"handle_debt_command", "handle_they_owe_command", "handle_goal_command",
                  "handle_cushion_command", "handle_windfall_split_text", "parse_and_store"}
# the agent's two doors (#552): her own words with a sum read by code, and «Вернуть»; who may call them is pinned below
AGENT_DOORS = {"ledger_run", "ledger_take_back"}
EXPLICIT_DECORATORS = {"callback_query", "post", "put", "patch", "delete"}


def _trees():
    for folder in FOLDERS:
        for path in (ROOT / folder).rglob("*.py"):
            yield path, ast.parse(path.read_text(encoding="utf-8"))


def _units(tree):
    """Top-level functions and methods (nested functions belong to their parent) and the module's own code."""
    loose = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield item.name, item
                else:
                    loose.append(item)
        elif not isinstance(node, (ast.Import, ast.ImportFrom)):
            loose.append(node)
    yield "<module>", ast.Module(body=loose, type_ignores=[])


def _writes(node) -> bool:
    return any(isinstance(n, ast.Attribute) and n.attr in MUTATORS and isinstance(n.value, ast.Name)
               and n.value.id in RECEIVERS for n in ast.walk(node))


def _is_button_or_form(node) -> bool:
    for dec in getattr(node, "decorator_list", []):
        func = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(func, ast.Attribute) and func.attr in EXPLICIT_DECORATORS:
            return True
    return False


def _unexplained_writers(trees) -> "set[str]":
    nodes, refs = {}, defaultdict(set)
    for path, tree in trees:
        for name, node in _units(tree):
            unit = (str(path.relative_to(ROOT)), name)
            nodes[unit] = node
            for n in ast.walk(node):
                ref = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
                if ref and ref != name:
                    refs[ref].add(unit)
    todo = [u for u, n in nodes.items() if _writes(n)]
    assert todo, "the guard found no write at all"
    seen, bad = set(), set()
    while todo:
        unit = todo.pop()
        if unit in seen:
            continue
        seen.add(unit)
        path, name = unit
        if name in TYPED_COMMANDS | AGENT_DOORS or _is_button_or_form(nodes[unit]):
            continue
        callers = refs.get(name, set()) - {unit}
        if name == "<module>" or not callers:
            bad.add(f"{path}:{name}")
        todo.extend(callers)
    return bad


def test_every_money_write_is_reached_only_by_an_explicit_action():
    assert not _unexplained_writers(_trees())


@pytest.mark.parametrize("code", [
    "async def nightly():\n    await _cushion_repo.add_to_balance('u', 1)\nscheduler.add_job(nightly)",
    "@router.message(F.text)\nasync def on_text(m):\n    await helper()\n"
    "async def helper():\n    await _debt_repo.reduce_amount('u', 'i_owe', 'x', 1)",
    "async def _on_startup():\n    await _goals_repo.add_saved('u', 'x', 1)\ndp.startup.register(_on_startup)",
])
def test_the_guard_catches_an_automatic_write(code):
    assert _unexplained_writers([(ROOT / "nexus" / "fake.py", ast.parse(code))])


def test_the_agent_doors_are_called_only_from_the_agent():
    """A scheduler job or a startup hook calling one of them would be an automatic write."""
    allowed = {"ledger_run": {"nexus/agent/ledger.py", "nexus/agent/live.py"},
               "ledger_take_back": {"nexus/agent/changes.py"}}
    called = defaultdict(set)
    for path, tree in _trees():
        for n in ast.walk(tree):
            ref = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
            if ref in AGENT_DOORS:
                called[ref].add(str(path.relative_to(ROOT)))
    assert dict(called) == allowed


def test_money_repos_are_imported_only_under_known_names():
    """The guard matches the receiver's name; another alias would slip past it."""
    for path, tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("core.repos.pg_"):
                allowed = MONEY_REPOS.get(node.module.rsplit(".", 1)[1])
                for alias in node.names:
                    if allowed and alias.name == "_repo":
                        assert alias.asname in allowed, f"{path}: {alias.asname}"


# ── behaviour against the real tables ───────────────────────────────────────

USER, TG = "u-money", 4242


@pytest.fixture
def money(tmp_path):
    """Real tables of the test Postgres, owned by this file; a throwaway pending store."""
    from core.db import get_engine
    eng = get_engine()

    def clean():
        with eng.begin() as conn:
            for t in (cushion_transactions, cushion, goals, debts):
                conn.execute(t.delete())

    clean()
    with patch("core.repos.pg_cushion_repo._get_engine", return_value=eng), \
         patch("core.repos.pg_goals_repo._get_engine", return_value=eng), \
         patch("core.repos.pg_debts_repo._get_engine", return_value=eng), \
         patch.object(kv, "_DB_PATH", str(tmp_path / "pk.db")):
        yield eng
    clean()


async def _seed():
    await cushion_repo.add_to_balance(USER, 1000)
    await goals_repo.upsert(USER, "телефон", target=90000)
    await debt_repo.upsert(USER, "Тучка", "i_owe", amount=5000, monthly_payment=500)


def _state(eng):
    with eng.connect() as conn:
        return (float(conn.execute(sa.select(cushion.c.balance)).scalar_one()),
                [float(r[0]) for r in conn.execute(sa.select(goals.c.saved))],
                [float(r[0]) for r in conn.execute(sa.select(debts.c.amount))])


def _msg(text=""):
    m = MagicMock()
    m.from_user.id = TG
    m.text = text
    m.answer = AsyncMock()
    return m


def _call(data):
    c = MagicMock()
    c.from_user.id = TG
    c.data = data
    c.answer = AsyncMock()
    c.message = MagicMock()
    c.message.edit_text = AsyncMock()
    c.message.answer = AsyncMock()
    c.message.from_user.is_bot = True
    c.message.chat.id = TG
    return c


def _button(answer, action: str) -> str:
    rows = answer.await_args.kwargs["reply_markup"].inline_keyboard
    return next(b.callback_data for row in rows for b in row if b.callback_data.startswith(action + ":"))


def _income_patches(debt_left=5000):
    data = {"доходы": [{"name": "зп", "amount": 100000}], "постоянные": [], "цели": [], "лимиты": [],
            "долги": [{"name": "Тучка", "amount": debt_left, "monthly_payment": 500, "deadline": ""}]}
    return (patch.object(finance_windfall, "_load_budget_data", AsyncMock(return_value=data)), patch.object(finance_budget_save, "_load_budget_data", AsyncMock(return_value=data)), patch.object(finance, "_load_budget_data", AsyncMock(return_value=data)),
            patch.object(finance, "_get_payday", AsyncMock(return_value=1)),
            patch.object(finance_windfall, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance_budget_save, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance, "_get_user_tz", AsyncMock(return_value=3)))


async def _income(amount, message=None):
    msg = message or _msg()
    with ExitStack() as stack:
        for p in _income_patches():
            stack.enter_context(p)
        assert await finance_windfall.handle_windfall_income(msg, amount, "🎁 Подарок", "подарок", USER)
    return msg


@pytest.mark.parametrize("amount", [3000, 900000])
async def test_income_alone_changes_nothing(money, amount):
    await _seed()
    before = _state(money)
    msg = await _income(amount)
    assert _state(money) == before
    assert _button(msg.answer, "windfall_asis")


async def test_overspend_alone_changes_nothing(money):
    await _seed()
    before = _state(money)
    msg = _msg()
    record = MagicMock(amount=800.0, category="🚬 Привычки")
    with patch.object(finance_windfall, "_get_limits", AsyncMock(return_value={"привычки": 100.0})), patch.object(finance_budget_save, "_get_limits", AsyncMock(return_value={"привычки": 100.0})), patch.object(finance, "_get_limits", AsyncMock(return_value={"привычки": 100.0})), \
         patch.object(finance._repo, "query_records", AsyncMock(return_value=[record])):
        await finance._check_budget_limit("🚬 Привычки", msg, USER, amount=800)
        await finance._check_budget_limit("🚬 Привычки", msg, USER, amount=800)
    assert _state(money) == before
    assert "сверх лимита" in msg.answer.await_args.args[0]


@pytest.mark.parametrize("action,handler,expected", [
    ("windfall_asis", "on_windfall_asis", (1000.0, [0.0], [2000.0])),
    ("windfall_all_cushion", "on_windfall_all_cushion", (4000.0, [0.0], [5000.0])),
    ("windfall_close_debts", "on_windfall_close_debts", (1000.0, [0.0], [2000.0])),
    ("windfall_skip", "on_windfall_skip", (1000.0, [0.0], [5000.0])),
])
async def test_each_button_acts_once(money, action, handler, expected):
    await _seed()
    data = _button((await _income(3000)).answer, action)
    for _ in range(2):
        await getattr(finance_windfall, handler)(_call(data))
    assert _state(money) == expected


async def test_two_open_offers_do_not_break_the_impulse_cap(money):
    await _seed()
    bonus = {"total": 0.0}

    async def add(_user, _period, amount):
        bonus["total"] += amount
        return bonus["total"]

    tight = {"доходы": [{"name": "зп", "amount": 100000}], "постоянные": [{"name": "жильё", "amount": 99000}],
             "цели": [], "лимиты": [],
             "долги": [{"name": "Тучка", "amount": 5000, "monthly_payment": 500, "deadline": ""}]}
    with patch.object(finance_windfall, "_load_budget_data", AsyncMock(return_value=tight)), patch.object(finance_budget_save, "_load_budget_data", AsyncMock(return_value=tight)), patch.object(finance, "_load_budget_data", AsyncMock(return_value=tight)), \
         patch.object(finance, "_get_payday", AsyncMock(return_value=1)), \
         patch.object(finance_windfall, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance_budget_save, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance, "_get_user_tz", AsyncMock(return_value=3)), \
         patch.object(finance_windfall, "_get_impulse_windfall_bonus", AsyncMock(side_effect=lambda *a: bonus["total"])), \
         patch.object(finance_windfall, "_add_impulse_windfall_bonus", AsyncMock(side_effect=add)), \
         patch.object(finance_windfall, "_get_limits", AsyncMock(return_value={})), patch.object(finance_budget_save, "_get_limits", AsyncMock(return_value={})), patch.object(finance, "_get_limits", AsyncMock(return_value={})), \
         patch.object(finance_budget_save, "_save_memory_entry", AsyncMock()), patch.object(finance, "_save_memory_entry", AsyncMock()):
        offers = []
        for _ in range(2):
            msg = _msg()
            await finance_windfall.handle_windfall_income(msg, 3000, "🎁 Подарок", "подарок", USER)
            offers.append(_button(msg.answer, "windfall_asis"))
        await finance_windfall.on_windfall_asis(_call(offers[0]))
        second = _call(offers[1])
        await finance_windfall.on_windfall_asis(second)
        assert (bonus["total"], _state(money)) == (3000.0, (1000.0, [0.0], [5000.0]))   # устаревший план не записан

        await finance_windfall.on_windfall_asis(_call(_button(second.message.edit_text, "windfall_asis")))
    assert (bonus["total"], _state(money)) == (3000.0, (1000.0, [0.0], [2000.0]))


async def test_remainder_waits_for_its_own_button(money):
    await _seed()
    call = _call(_button((await _income(8000)).answer, "windfall_close_debts"))
    await finance_windfall.on_windfall_close_debts(call)
    assert _state(money) == (1000.0, [0.0], [0.0])          # долг закрыт, 3000 остатка никуда не ушли
    put = _button(call.message.answer, "cushion_put")
    for _ in range(2):
        await finance_windfall.on_cushion_put(_call(put), user_id=USER)
    assert _state(money)[0] == 4000.0


async def test_split_text_moves_only_the_named_share_once(money):
    await _seed()
    await finance_windfall.on_windfall_split(_call(_button((await _income(3000)).answer, "windfall_split")))
    msg = _msg("1000 на цель телефон")
    assert await finance_windfall.handle_windfall_split_text(msg, user_id=USER)
    assert not await finance_windfall.handle_windfall_split_text(_msg("1000 на цель телефон"), user_id=USER)
    assert _state(money) == (1000.0, [1000.0], [5000.0])
    assert _button(msg.answer, "cushion_put")


async def test_income_confirmed_by_a_button_keeps_the_offer_for_the_person(money):
    """After the «it is income» button the message belongs to the bot: the offer must be the person's."""
    await _seed()
    message = _msg()
    message.from_user.id, message.from_user.is_bot, message.chat.id = 999999, True, TG
    data = _button((await _income(3000, message)).answer, "windfall_all_cushion")
    await finance_windfall.on_windfall_all_cushion(_call(data))
    assert _state(money)[0] == 4000.0


async def test_an_old_button_without_a_token_moves_nothing(money):
    await _seed()
    before = _state(money)
    for data in ("windfall_asis", "windfall_all_cushion", "overpaid_cushion"):
        call = _call(data)
        await finance_money.on_stale_money_button(call)
        call.answer.assert_awaited_once()
    assert _state(money) == before


# ── rollback of the old overspend debits ────────────────────────────────────

async def test_overflow_rollback_reads_by_default_and_applies_once(money):
    await cushion_repo.add_to_balance(USER, 900, source="payday_auto", note="период 2026-09")
    await cushion_repo.add_to_balance(USER, -600, source="overflow", note="Перерасход")
    await cushion_repo.add_to_balance(USER, -300, source="overflow", note="Перерасход")

    def rows():
        with money.connect() as conn:
            return conn.execute(sa.select(cushion_transactions.c.amount, cushion_transactions.c.source)
                                .order_by(cushion_transactions.c.id)).fetchall()

    before = rows()
    dry = "\n".join(await overflow_script.run())
    assert rows() == before and "ничего не записано" in dry
    assert "баланс 0₽ → после отката этих списаний 900₽" in dry and "если откатить и их, останется 0₽" in dry

    first = await overflow_script.run(apply=True)
    second = await overflow_script.run(apply=True)
    assert first[-2].endswith("после записи 900₽, совпало") and first[-1] == "откачено записей: 2"
    assert second[-1] == "откачено записей: 0"
    assert rows()[:3] == before and [(float(a), s) for a, s in rows()[3:]] == [
        (600, "overflow_rollback"), (300, "overflow_rollback")]
