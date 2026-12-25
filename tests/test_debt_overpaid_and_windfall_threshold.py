"""tests/test_debt_overpaid_and_windfall_threshold.py

Часть 1: reduce_amount() больше не теряет переплату — overpaid проброшен
через _partial_debt_payment/_partial_they_owe_payment до обоих текстовых
хендлеров ("отдала X" / they_owe), которые предупреждают об излишке кнопками.

Часть 2: кнопки под предложением распределить доход; остаток в подушку сам не уходит (#510).
"""
from __future__ import annotations

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nexus.handlers import finance
import core.pending_kv as _kv
from nexus.handlers import finance_windfall
from nexus.handlers import finance_money


@pytest.fixture(autouse=True)
def _kv_tmp(tmp_path):
    with patch.object(_kv, "_DB_PATH", str(tmp_path / "pk.db")):
        yield


def _msg(uid: int = 42):
    m = MagicMock()
    m.from_user.id = uid
    m.answer = AsyncMock()
    return m


def _call(uid: int = 42, data: str = ""):
    c = MagicMock()
    c.from_user.id = uid
    c.data = data
    c.message = MagicMock()
    c.message.edit_text = AsyncMock()
    c.answer = AsyncMock()
    return c


def _buttons(answer_call) -> list:
    return [b.callback_data for row in answer_call.kwargs["reply_markup"].inline_keyboard for b in row]


def _offer(uid: int, **value) -> str:
    return finance_windfall._new_offer(uid, value)


def _offered(msg) -> dict:
    """The cushion button under the last message: what it would deposit."""
    token = _buttons(msg.answer.call_args_list[-1])[0].split(":")[1]
    return _kv.get(msg.from_user.id, f"{finance_windfall._PK_OFFER}:{token}")


# ── Часть 1: overpaid не теряется ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_partial_debt_payment_returns_overpaid_tuple():
    """reduce_amount с payment > amount → overpaid корректно посчитан и
    возвращён, new_amount=0, closed=True (интеграционно, через реальный
    _reduce_amount_sync/SQLite — не мок)."""
    import sqlalchemy as sa
    from sqlalchemy.pool import StaticPool
    import core.repos.pg_debts_repo as drmod

    eng = sa.create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                          poolclass=StaticPool)
    with eng.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE debts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, "
            "kind TEXT NOT NULL DEFAULT 'i_owe', amount REAL NOT NULL, "
            "deadline TEXT, strategy TEXT, monthly_payment REAL NOT NULL DEFAULT 0, "
            "is_active INTEGER NOT NULL DEFAULT 1, "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        ))
    repo = drmod.PgDebtsRepo()
    with patch("core.repos.pg_debts_repo._get_engine", return_value=eng):
        await repo.upsert("u1", "Аня", "i_owe", amount=5000)
        result = await repo.reduce_amount("u1", "i_owe", "Аня", payment=7000)

    new_amount, closed, overpaid = result
    assert new_amount == 0.0
    assert closed is True
    assert overpaid == 2000.0


@pytest.mark.asyncio
async def test_debt_command_overpaid_shows_buttons():
    """'отдала Ане 7к' на долг 5000₽ → долг закрыт + сообщение о переплате
    2000₽ с кнопками [В подушку] [Оставить так]."""
    import core.repos.pg_debts_repo as drmod

    msg = _msg()
    msg.text = "отдала Ане 7к"
    with patch.object(drmod._repo, "reduce_amount",
                      AsyncMock(return_value=(0.0, True, 2000.0))):
        await finance.handle_debt_command(msg, user_id="u-1")

    calls = [c.args[0] for c in msg.answer.call_args_list]
    assert any("закрыт" in t for t in calls)
    assert any("переплату 2,000₽" in t for t in calls)
    assert _offered(msg) == {"amount": 2000.0, "user_id": "u-1", "source": "debt_overpaid", "note": "переплата по долгу"}


@pytest.mark.asyncio
async def test_they_owe_overpaid_shows_buttons():
    """'Нюша вернула 7к' на долг 5000₽ → полностью + переплата 2000₽ кнопками."""
    import core.repos.pg_debts_repo as drmod

    msg = _msg()
    msg.text = "Нюша вернула 7к"
    with patch.object(drmod._repo, "reduce_amount",
                      AsyncMock(return_value=(0.0, True, 2000.0))):
        await finance.handle_they_owe_command(msg, user_id="u-1")

    calls = [c.args[0] for c in msg.answer.call_args_list]
    assert any("полностью" in t for t in calls)
    assert any("переплату 2,000₽" in t for t in calls)


@pytest.mark.asyncio
async def test_debt_command_no_overpaid_no_extra_message():
    """Ровно закрыла долг (payment == amount) → без сообщения о переплате."""
    import core.repos.pg_debts_repo as drmod

    msg = _msg()
    msg.text = "отдала Ане 5к"
    with patch.object(drmod._repo, "reduce_amount",
                      AsyncMock(return_value=(0.0, True, 0.0))):
        await finance.handle_debt_command(msg, user_id="u-1")

    assert msg.answer.call_count == 1
    assert "переплат" not in msg.answer.call_args_list[0].args[0]


@pytest.mark.asyncio
async def test_overpaid_cushion_button_adds_once():
    token = _offer(42, amount=2000.0, user_id="u-1", source="debt_overpaid", note="переплата по долгу")
    call = _call(42, f"cushion_put:{token}")
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance", AsyncMock(return_value=9000.0)) as m_cushion:
        await finance_windfall.on_cushion_put(call, user_id="u-1")
        await finance_windfall.on_cushion_put(call, user_id="u-1")

    m_cushion.assert_awaited_once()
    assert m_cushion.call_args.args == ("u-1", 2000.0)
    assert "9,000" in call.message.edit_text.call_args.args[0]


@pytest.mark.asyncio
async def test_overpaid_keep_button_does_nothing_extra():
    token = _offer(42, amount=2000.0, user_id="u-1", source="debt_overpaid", note="x")
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance", AsyncMock()) as m_cushion:
        await finance_windfall.on_cushion_keep(_call(42, f"cushion_keep:{token}"))
        await finance_windfall.on_cushion_put(_call(42, f"cushion_put:{token}"), user_id="u-1")
    m_cushion.assert_not_called()


# ── Часть 2: кнопки под доходом ───────────────────────────────────────────────────

_BUDGET_NORMAL_NO_DEBT = {
    "доходы": [{"name": "зарплата", "amount": 100000}],
    "постоянные": [{"name": "аренда", "amount": 10000}],
    "долги": [], "цели": [], "лимиты": [],
}
_BUDGET_NORMAL_WITH_DEBTS = {
    "доходы": [{"name": "зарплата", "amount": 100000}],
    "постоянные": [{"name": "аренда", "amount": 10000}],
    "долги": [
        {"name": "Фрося", "amount": 20000, "deadline": "2026-12-01",
         "strategy": "", "monthly_payment": 5000},
        {"name": "Банк", "amount": 30000, "deadline": "2027-01-01",
         "strategy": "", "monthly_payment": 3000},
    ],
    "цели": [], "лимиты": [],
}


def _threshold_patches(budget_data):
    return [
        patch.object(finance_windfall, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance, "_get_user_tz", AsyncMock(return_value=3)),
        patch.object(finance, "_get_payday", AsyncMock(return_value=1)),
        patch.object(finance_windfall, "_load_budget_data", AsyncMock(return_value=budget_data)), patch.object(finance, "_load_budget_data", AsyncMock(return_value=budget_data)),
        patch.object(finance_windfall, "_get_impulse_windfall_bonus", AsyncMock(return_value=0.0)),
    ]


class _apply:
    def __init__(self, patchers):
        self._patchers = patchers

    def __enter__(self):
        for p in self._patchers:
            p.__enter__()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patchers):
            p.__exit__(*exc)
        return False


@pytest.mark.asyncio
async def test_manual_prompt_shows_preview_and_buttons():
    msg = _msg()
    with _apply(_threshold_patches(_BUDGET_NORMAL_WITH_DEBTS)):
        await finance_windfall._send_windfall_prompt(msg, 2_500_000, uid=1, user_id="u-1")

    text, kwargs = msg.answer.call_args.args[0], msg.answer.call_args.kwargs
    assert "2,500,000₽" in text
    assert "Предлагаю так" in text and "Пока не нажмёшь" in text
    markup = kwargs["reply_markup"]
    button_texts = [b.text for row in markup.inline_keyboard for b in row]
    assert any("подушку" in t for t in button_texts)
    assert any("долги" in t for t in button_texts)
    assert any("Разделить" in t for t in button_texts)
    assert any("Распределить так" in t for t in button_texts)
    assert any("Не распределять" in t for t in button_texts)
    token = _buttons(msg.answer.call_args)[0].split(":")[1]
    assert _kv.get(1, f"{finance_windfall._PK_OFFER}:{token}")["amount"] == 2_500_000


@pytest.mark.asyncio
async def test_windfall_all_cushion_button_moves_whole_amount():
    token = finance_windfall._new_offer(42, {
        "amount": 2_500_000, "plan": {"debts": []}, "user_id": "u-1",
    })
    call = _call(42, f"windfall_all_cushion:{token}")
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=2_600_000)) as m_cushion:
        await finance_windfall.on_windfall_all_cushion(call)

    m_cushion.assert_awaited_once()
    assert m_cushion.call_args.args[0] == "u-1"
    assert m_cushion.call_args.args[1] == 2_500_000
    assert m_cushion.call_args.kwargs.get("source") == "windfall_income"
    assert _kv.get(42, finance_windfall._PK_WINDFALL) is None
    assert "2,500,000₽" in call.message.edit_text.call_args.args[0]


@pytest.mark.asyncio
async def test_windfall_close_debts_button_offers_the_remainder():
    """2 долга (20000 + 30000 = 50000) из 2 500 000₽ → оба закрыты, остаток
    2 450 000₽ предлагается кнопкой и сам никуда не уходит."""
    debts = [
        {"name": "Фрося", "amount": 20000},
        {"name": "Банк", "amount": 30000},
    ]
    token = finance_windfall._new_offer(42, {
        "amount": 2_500_000, "plan": {"debts": debts}, "user_id": "u-1",
    })
    call = _call(42, f"windfall_close_debts:{token}")

    debt_calls = []

    async def fake_partial(name, payment, user_id):
        debt_calls.append((name, payment, user_id))
        return (0, 0.0)

    with patch.object(finance_money, "_partial_debt_payment", AsyncMock(side_effect=fake_partial)), patch.object(finance, "_partial_debt_payment", AsyncMock(side_effect=fake_partial)), \
         patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=2_450_000)) as m_cushion:
        call.message.answer = AsyncMock()
        await finance_windfall.on_windfall_close_debts(call)

    assert debt_calls == [("Фрося", 20000, "u-1"), ("Банк", 30000, "u-1")]
    m_cushion.assert_not_awaited()
    text = call.message.edit_text.call_args.args[0]
    assert "Фрося" in text and "Банк" in text
    offer = call.message.answer.call_args
    assert "2,450,000₽" in offer.args[0] and _buttons(offer)[0].startswith("cushion_put:")
    assert _kv.get(42, finance_windfall._PK_WINDFALL) is None


@pytest.mark.asyncio
async def test_windfall_split_button_asks_clarifying_question_keeps_pending():
    token = finance_windfall._new_offer(42, {
        "amount": 2_500_000, "plan": {"debts": []}, "user_id": "u-1",
    })
    call = _call(42, f"windfall_split:{token}")
    await finance_windfall.on_windfall_split(call)

    text = call.message.edit_text.call_args.args[0]
    assert "1,250,000" in text
    # split не завершает флоу — pending остаётся + помечается mode=split
    p = _kv.get(42, finance_windfall._PK_WINDFALL)
    assert p is not None and p.get("mode") == "split"
    _kv.delete(42, finance_windfall._PK_WINDFALL)


@pytest.mark.asyncio
async def test_windfall_split_text_parses_cushion_and_goal():
    """После «⚖️ Разделить» Кай пишет «X в подушку, Y на цель Z» —
    handle_windfall_split_text раскладывает."""
    _kv.save(42, finance_windfall._PK_WINDFALL, {
        "amount": 100000, "plan": {}, "user_id": "u-1", "mode": "split",
    }, ttl=1800)
    msg = _msg()
    msg.text = "60000 в подушку, 40000 на цель телефон"
    fake_goals = MagicMock()
    fake_goals.add_saved = AsyncMock(return_value=40000.0)
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=160000.0)) as m_cushion, \
         patch("core.repos.pg_goals_repo._repo", fake_goals):
        handled = await finance_windfall.handle_windfall_split_text(msg, user_id="u-1")

    assert handled is True
    assert m_cushion.await_args.args[1] == 60000.0
    fake_goals.add_saved.assert_awaited_once_with("u-1", "телефон", 40000.0)
    assert _kv.get(42, finance_windfall._PK_WINDFALL) is None


@pytest.mark.asyncio
async def test_windfall_split_text_remainder_is_a_button():
    """Разбивка меньше суммы → остаток сам не уходит, только кнопкой."""
    _kv.save(42, finance_windfall._PK_WINDFALL, {
        "amount": 100000, "plan": {}, "user_id": "u-1", "mode": "split",
    }, ttl=1800)
    msg = _msg()
    msg.text = "30000 на цель телефон"
    fake_goals = MagicMock()
    fake_goals.add_saved = AsyncMock(return_value=30000.0)
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=170000.0)) as m_cushion, \
         patch("core.repos.pg_goals_repo._repo", fake_goals):
        await finance_windfall.handle_windfall_split_text(msg, user_id="u-1")

    m_cushion.assert_not_awaited()
    assert _offered(msg)["amount"] == 70000.0


@pytest.mark.asyncio
async def test_windfall_split_text_noop_without_pending():
    msg = _msg()
    msg.text = "50000 в подушку"
    assert await finance_windfall.handle_windfall_split_text(msg, user_id="u-1") is False


@pytest.mark.asyncio
async def test_windfall_asis_button_applies_computed_plan():
    token = finance_windfall._new_offer(42, {
        "amount": 60000,
        "plan": {"period_start": "2026-09-01", "is_tight": False,
                 "to_impulse": 0.0, "remainder": 60000, "debt_name": "", "debts": []},
        "user_id": "u-1",
    })
    call = _call(42, f"windfall_asis:{token}")
    with patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=60000)) as m_cushion:
        await finance_windfall.on_windfall_asis(call)

    m_cushion.assert_awaited_once()
    assert m_cushion.call_args.args[1] == 60000
    assert _kv.get(42, finance_windfall._PK_WINDFALL) is None
    assert "распределён" in call.message.edit_text.call_args.args[0]
