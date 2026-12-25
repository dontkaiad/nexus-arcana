"""Unit tests для core/budget.py — парсинг бюджетных записей из Памяти."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from core.budget import (
    BUDGET_KEY_TO_CATEGORY,
    GOAL_RE,
    INCOME_RE,
    LIMIT_AMOUNT_RE,
    LIMIT_FACT_RE,
    PERMANENT_RE,
    cat_link,
    display_limit_name,
    load_budget_data,
    parse_amount,
)


def test_parse_amount_various_formats():
    assert parse_amount("15000") == 15000.0
    assert parse_amount("15 000") == 15000.0
    assert parse_amount("15,5") == 15.5
    assert parse_amount("1 234.56") == pytest.approx(1234.56)


def test_cat_link_strips_emoji_and_slash():
    assert cat_link("🚬 Привычки") == "привычки"
    assert cat_link("🍱 Кафе/Доставка") == "кафе"
    assert cat_link("💳 Прочее") == "прочее"
    assert cat_link("Здоровье") == "здоровье"


def test_display_limit_name_mapping():
    assert display_limit_name("привычки") == "🚬 Привычки"
    assert display_limit_name("лимит_импульсивные") == "🎲 Импульсивные"
    # fallback: неизвестное имя возвращается как есть
    assert display_limit_name("шмурдяк") == "шмурдяк"


def test_budget_key_to_category_map_complete():
    # все 5 префиксов должны быть мапаны на Notion-категории
    assert set(BUDGET_KEY_TO_CATEGORY) == {
        "income_", "постоянно_", "лимит_", "цель_", "долг_"
    }


# ── Regex: каждый тип записи ────────────────────────────────────────────────

def test_income_regex_extracts_name_and_amount():
    m = INCOME_RE.search("доход: зарплата — 100 000₽/мес")
    assert m
    assert m.group(1).strip() == "зарплата"
    assert parse_amount(m.group(2)) == 100000.0


def test_permanent_regex():
    m = PERMANENT_RE.search("постоянно: аренда — 40000₽")
    assert m and parse_amount(m.group(2)) == 40000.0


def test_goal_regex_with_monthly_saving():
    m = GOAL_RE.search("цель: Новый ноутбук — 100 000₽ · откладываю 8000₽")
    assert m
    assert m.group(1).strip() == "Новый ноутбук"
    assert parse_amount(m.group(2)) == 100000.0
    assert parse_amount(m.group(3)) == 8000.0


def test_goal_regex_without_saving():
    m = GOAL_RE.search("цель: подушка — 50 000₽")
    assert m
    assert m.group(3) is None


def test_limit_fact_regex():
    m = LIMIT_FACT_RE.search("лимит: 🚬 Привычки — 10000₽/мес")
    assert m
    assert "Привычки" in m.group(1)
    assert parse_amount(m.group(2)) == 10000.0


def test_limit_amount_regex_extracts_currency_number():
    m = LIMIT_AMOUNT_RE.search("лимит: что-то — 5 000₽/мес")
    assert m and m.group(1).replace(" ", "") == "5000"


# ── load_budget_data: интеграционный тест с мок-Notion ──────────────────────

@pytest.mark.asyncio
async def test_load_budget_data_routes_keys_into_buckets():
    """load_budget_data раскладывает строки плана (budget_lines) по bucket'ам и парсит суммы/поля; долги и цели — из своих таблиц."""
    from unittest.mock import AsyncMock
    import core.repos.pg_debts_repo as drmod
    import core.repos.pg_goals_repo as grmod
    from core import budget_lines
    from core.repos.pg_debts_repo import Debt
    from core.repos.pg_goals_repo import Goal

    await budget_lines.save("u-1", "income", "зарплата", 100000)
    await budget_lines.save("u-1", "fixed", "аренда", 40000, category="🏠 Жильё")
    await budget_lines.save("u-1", "limit", "🚬 Привычки", 10000, category="🚬 Привычки")
    fake_debts = [
        Debt(id="4", user_id="", name="Vika", kind="i_owe",
             amount=50000.0, deadline="апрель", strategy="", monthly_payment=0.0,
             is_active=True, created_at="", updated_at=""),
    ]
    fake_goals = [Goal(id="3", name="Новый ноутбук", target=100000, monthly=8000, saved=0)]

    with patch.object(drmod._repo, "list_active", AsyncMock(return_value=fake_debts)), \
         patch.object(grmod._repo, "list_active", AsyncMock(return_value=fake_goals)):
        data = await load_budget_data("u-1")

    assert len(data["доходы"]) == 1 and data["доходы"][0]["amount"] == 100000
    assert len(data["постоянные"]) == 1 and data["постоянные"][0]["name"] == "аренда (🏠 Жильё)"
    assert len(data["цели"]) == 1
    assert data["цели"][0]["saving"] == 8000  # = monthly, для формулы бюджета
    assert data["цели"][0]["target"] == 100000
    assert len(data["долги"]) == 1
    assert data["долги"][0]["deadline"] == "апрель"
    assert len(data["лимиты"]) == 1
    assert data["лимиты"][0]["amount"] == 10000


@pytest.mark.asyncio
async def test_load_budget_data_skips_inactive():
    from unittest.mock import AsyncMock
    from core.repos import pg_budget_repo
    import core.repos.pg_goals_repo as grmod

    await pg_budget_repo.upsert("u-1", "fixed", "x", "X", 0, active=False)
    await pg_budget_repo.upsert("u-1", "fixed", "y", "Y", 500, active=False)

    with patch.object(grmod._repo, "list_active", AsyncMock(return_value=[])):
        data = await load_budget_data("u-1")

    assert data["цели"] == [] and data["постоянные"] == []


# ── БАГ 2: "бюджет X рублей" / "у меня 100к в месяц" распознаётся как income_ ──

def test_parse_system_has_budget_income_examples():
    from core.memory import _PARSE_SYSTEM

    assert "бюджет 100000 рублей" in _PARSE_SYSTEM
    assert "у меня 100к в месяц" in _PARSE_SYSTEM
    assert '"ключ":"income_бюджет"' in _PARSE_SYSTEM
    # ключ дохода/бюджета обязан начинаться с income_
    assert "'income_'" in _PARSE_SYSTEM


def test_income_regex_parses_budget_phrasing_fact():
    m = INCOME_RE.search("доход: 💰 Бюджет — 100000₽/мес")
    assert m
    assert m.group(1).strip() == "💰 Бюджет"
    assert parse_amount(m.group(2)) == 100000.0


@pytest.mark.asyncio
async def test_load_budget_data_reads_persistent_one_time():
    """load_budget_data читает разовые позиции (kind one_time) в bucket 'разовые' — нужно чтобы пересчёт принятого плана не терял
    one_time. Выключенная позиция пропускается."""
    from core import budget_lines
    from core.repos import pg_budget_repo

    await budget_lines.save("u-1", "one_time", "билет в казань", 15000)
    await budget_lines.save("u-1", "one_time", "госпошлина", 3500)
    await pg_budget_repo.upsert("u-1", "one_time", "старое", "старое", 999, active=False)
    data = await load_budget_data("u-1")

    assert len(data["разовые"]) == 2  # неактивная запись пропущена
    names = {r["name"]: r["amount"] for r in data["разовые"]}
    assert names == {"билет в казань": 15000.0, "госпошлина": 3500.0}


@pytest.mark.asyncio
async def test_load_budget_data_reads_budget_phrasing_income():
    """«бюджет 100000 рублей» (ключ income_бюджет, факт «доход: 💰 Бюджет — …») — доход плана."""
    from core import budget_lines

    assert await budget_lines.save_from_fact("u-1", "income_бюджет", "доход: 💰 Бюджет — 100000₽/мес") is False
    data = await load_budget_data("u-1")
    assert data["доходы"] == [{"name": "💰 Бюджет", "amount": 100000.0}]
