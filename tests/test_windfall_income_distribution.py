"""tests/test_windfall_income_distribution.py

Непредвиденный доход (не Зарплата/Практика): план разбивки (тяжёлый месяц докидывает 🎲 Импульсивные с потолком
3000₽/период, остаток — активный долг либо подушка) только предлагается; записывает его кнопка «Распределить так»
(tests/test_money_explicit_only.py).
"""
from __future__ import annotations

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nexus.handlers import finance
from nexus.handlers import finance_windfall
from nexus.handlers import finance_money
from nexus.handlers import finance_budget_run
from nexus.handlers import finance_budget_save


_BUDGET_TIGHT = {
    # income - fixed - debt_payment < BUDGET_TIGHT_THRESHOLD (25500) → тяжёлый
    "доходы": [{"name": "зарплата", "amount": 30000}],
    "постоянные": [{"name": "аренда", "amount": 10000}],
    "долги": [], "цели": [], "лимиты": [],
}
_BUDGET_NORMAL_WITH_DEBT = {
    # income - fixed - debt_payment = 100000 - 10000 - 5000 = 85000 ≥ 25500 → обычный
    "доходы": [{"name": "зарплата", "amount": 100000}],
    "постоянные": [{"name": "аренда", "amount": 10000}],
    "долги": [{"name": "Фрося", "amount": 20000, "deadline": "2026-12-01",
               "strategy": "", "monthly_payment": 5000}],
    "цели": [], "лимиты": [],
}
_BUDGET_NORMAL_NO_DEBT = {
    "доходы": [{"name": "зарплата", "amount": 100000}],
    "постоянные": [{"name": "аренда", "amount": 10000}],
    "долги": [], "цели": [], "лимиты": [],
}


async def _pressed(amount, uid, user_id):
    """Что пишет кнопка «Распределить так»: посчитать план и применить его."""
    plan = await finance_windfall._compute_windfall_plan(amount, user_id, 3)
    text, _leftover = await finance_windfall._apply_windfall_plan(amount, user_id, plan)
    return text


def _patches(budget_data, impulse_bonus=0.0, limits=None):
    """Общий набор моков для плана разбивки."""
    return [
        patch.object(finance_windfall, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance_budget_run, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance_budget_save, "_get_user_tz", AsyncMock(return_value=3)), patch.object(finance, "_get_user_tz", AsyncMock(return_value=3)),
        patch.object(finance, "_get_payday", AsyncMock(return_value=1)),
        patch.object(finance_windfall, "_load_budget_data", AsyncMock(return_value=budget_data)), patch.object(finance_budget_run, "_load_budget_data", AsyncMock(return_value=budget_data)), patch.object(finance_budget_save, "_load_budget_data", AsyncMock(return_value=budget_data)), patch.object(finance, "_load_budget_data", AsyncMock(return_value=budget_data)),
        patch.object(finance_windfall, "_get_impulse_windfall_bonus", AsyncMock(return_value=impulse_bonus)),
        patch.object(finance_windfall, "_add_impulse_windfall_bonus",
                     AsyncMock(side_effect=lambda uid, ps, amt: impulse_bonus + amt)),
        patch.object(finance_windfall, "_get_limits", AsyncMock(return_value=limits or {})), patch.object(finance_budget_save, "_get_limits", AsyncMock(return_value=limits or {})), patch.object(finance, "_get_limits", AsyncMock(return_value=limits or {})),
        patch.object(finance_budget_save, "_save_memory_entry", AsyncMock()), patch.object(finance, "_save_memory_entry", AsyncMock()),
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
async def test_tight_month_full_headroom_all_to_impulse():
    """Тяжёлый месяц, доход 2000₽, headroom полный (3000) → всё в Импульсивные,
    ничего в долг/подушку."""
    with _apply(_patches(_BUDGET_TIGHT, impulse_bonus=0.0)), \
         patch("core.repos.pg_cushion_repo._repo.add_to_balance", AsyncMock()) as m_cushion, \
         patch.object(finance_money, "_partial_debt_payment", AsyncMock()), patch.object(finance, "_partial_debt_payment", AsyncMock()) as m_debt:
        msg = await _pressed(2000, uid=1, user_id="u-1")

    assert "🎲 Импульсивные +2,000₽" in msg
    assert "Долг" not in msg
    assert "Подушка" not in msg
    m_cushion.assert_not_called()
    m_debt.assert_not_called()


@pytest.mark.asyncio
async def test_tight_month_partial_headroom_splits_impulse_and_debt():
    """Тяжёлый месяц, доход 5000₽, headroom 3000 (ничего ещё не добавлено) →
    3000 в Импульсивные, 2000 — остаток по правилу обычного месяца (долг)."""
    budget = dict(_BUDGET_TIGHT, долги=[{"name": "Фрося", "amount": 20000,
                  "deadline": "2026-12-01", "strategy": "", "monthly_payment": 1000}])
    with _apply(_patches(budget, impulse_bonus=0.0)), \
         patch.object(finance_money, "_partial_debt_payment", AsyncMock(return_value=(18000, 0.0))), patch.object(finance, "_partial_debt_payment", AsyncMock(return_value=(18000, 0.0))) as m_debt:
        msg = await _pressed(5000, uid=1, user_id="u-1")

    assert "Импульсивные +3" in msg
    assert "Долг Фрося +2" in msg
    m_debt.assert_awaited_once_with("Фрося", 2000, "u-1")


@pytest.mark.asyncio
async def test_tight_month_headroom_exhausted_all_to_debt():
    """Тяжёлый месяц, доход 2000₽, headroom уже исчерпан прошлым windfall в
    этом периоде → все 2000 идут в долг/подушку, не в Импульсивные."""
    budget = dict(_BUDGET_TIGHT, долги=[{"name": "Фрося", "amount": 20000,
                  "deadline": "2026-12-01", "strategy": "", "monthly_payment": 1000}])
    with _apply(_patches(budget, impulse_bonus=3000.0)), \
         patch.object(finance_money, "_partial_debt_payment", AsyncMock(return_value=(18000, 0.0))), patch.object(finance, "_partial_debt_payment", AsyncMock(return_value=(18000, 0.0))) as m_debt:
        msg = await _pressed(2000, uid=1, user_id="u-1")

    assert "Импульсивные" not in msg
    assert "Долг Фрося +2" in msg
    m_debt.assert_awaited_once_with("Фрося", 2000, "u-1")


@pytest.mark.asyncio
async def test_normal_month_with_active_debt_all_to_debt():
    """Обычный месяц, есть активный долг → весь доход в долг."""
    with _apply(_patches(_BUDGET_NORMAL_WITH_DEBT)), \
         patch.object(finance_money, "_partial_debt_payment", AsyncMock(return_value=(12000, 0.0))), patch.object(finance, "_partial_debt_payment", AsyncMock(return_value=(12000, 0.0))) as m_debt, \
         patch("core.repos.pg_cushion_repo._repo.add_to_balance", AsyncMock()) as m_cushion:
        msg = await _pressed(8000, uid=1, user_id="u-1")

    assert "Импульсивные" not in msg
    assert "Долг Фрося +8" in msg
    assert "осталось 12" in msg or "осталось 12,000" in msg or "12,000" in msg
    m_debt.assert_awaited_once_with("Фрося", 8000, "u-1")
    m_cushion.assert_not_called()


@pytest.mark.asyncio
async def test_normal_month_no_debt_all_to_cushion():
    """Обычный месяц, долгов с платежом нет → весь доход в подушку."""
    with _apply(_patches(_BUDGET_NORMAL_NO_DEBT)), \
         patch("core.repos.pg_cushion_repo._repo.add_to_balance",
               AsyncMock(return_value=15000)) as m_cushion:
        msg = await _pressed(3000, uid=1, user_id="u-1")

    assert "Импульсивные" not in msg
    assert "Долг" not in msg
    assert "🛡️ Подушка +3" in msg
    m_cushion.assert_awaited_once()
    call = m_cushion.call_args
    assert call.args[0] == "u-1"
    assert call.args[1] == 3000
    assert call.kwargs.get("source") == "windfall_income"


# ── handle_windfall_income: единая точка входа (из core/classifier) ──────────

def _msg():
    m = MagicMock()
    m.from_user.id = 42
    m.answer = AsyncMock()
    return m


@pytest.mark.parametrize("cat,title,expect", [
    ("💰 Зарплата", "зарплата", False),
    ("🔮 Практика", "расклад", False),
    ("🏠 Жильё", "аренда квартиры", False),
    ("🎁 Подарок", "подарок от бабушки", True),
    ("💳 Прочее", "вернули за телефон", True),
    ("💳 Прочее", "зарплата аванс", False),   # по описанию
])
def test_is_windfall_income(cat, title, expect):
    assert finance_windfall._is_windfall_income(cat, title) is expect


@pytest.mark.parametrize("amount", [2000, 60000])
@pytest.mark.asyncio
async def test_handle_windfall_any_amount_only_offers(amount):
    msg = _msg()
    with patch.object(finance_windfall, "_send_windfall_prompt", AsyncMock()) as m_p, \
         patch.object(finance_windfall, "_apply_windfall_plan", AsyncMock()) as m_apply:
        ok = await finance_windfall.handle_windfall_income(msg, amount, "🎁 Подарок", "подарок", "u-1")
    assert ok is True
    m_p.assert_awaited_once_with(msg, amount, 42, "u-1")
    m_apply.assert_not_awaited()


@pytest.mark.parametrize("amount,cat", [(0, "🎁 Подарок"), (-100, "🎁 Подарок"), (60000, "💰 Зарплата")])
@pytest.mark.asyncio
async def test_handle_windfall_skips(amount, cat):
    with patch.object(finance_windfall, "_send_windfall_prompt", AsyncMock()) as m_p:
        assert await finance_windfall.handle_windfall_income(_msg(), amount, cat, "x", "u-1") is False
    m_p.assert_not_awaited()


@pytest.mark.asyncio
async def test_classifier_income_calls_windfall():
    """core/classifier.process_item на income → handle_windfall_income."""
    import core.classifier as clf
    msg = _msg()
    data = {"type": "income", "amount": 3000, "category": "🎁 Подарок",
            "title": "подарок", "confidence": "high", "source": "💳 Карта"}
    with patch.object(clf, "_fin_repo") as m_repo, \
         patch("nexus.handlers.finance.handle_windfall_income", AsyncMock()) as m_wf, \
         patch.object(clf, "react", AsyncMock()):
        m_repo.add = AsyncMock(return_value="fin-1")
        await clf.process_item(data, "подарок 3000", msg, {}, user_id="u-1")
    m_wf.assert_awaited_once()
    assert m_wf.await_args.args[1] == 3000
