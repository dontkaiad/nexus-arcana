"""tests/test_obraz_rates.py — central bank rates and prices in foreign currencies, on a real test database.
The bank is replaced: no network. All names and numbers are invented."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import delete

from core import obraz_rates
from core.db import get_engine
from core.repos import pg_obraz_import_repo as imports
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata, obraz_rates as rates_table

MARK = "test-obraz-rates"
TODAY = date(2026, 3, 20)


@pytest.fixture(autouse=True)
def _cleanup():
    def wipe():
        with get_engine().begin() as conn:
            for table in reversed(metadata.sorted_tables):
                conn.execute(delete(table).where(table.c.user_id == MARK))
            conn.execute(delete(rates_table))
    wipe()
    yield
    wipe()


def table(on: str, eur: str, usd: str) -> bytes:
    valute = "<Valute><CharCode>{}</CharCode><Nominal>{}</Nominal><Name>Валюта</Name><Value>{}</Value></Valute>"
    body = valute.format("EUR", 1, eur) + valute.format("USD", 10, usd) + valute.format("GBP", 1, "1,0")
    return f'<?xml version="1.0" encoding="windows-1251"?><ValCurs Date="{on}">{body}</ValCurs>'.encode("cp1251")


def bank(by_day: dict):
    """A bank that knows the tables of some days: {date: (eur, usd per 10)}."""
    def download(on: date) -> bytes:
        if on not in by_day:
            raise httpx.ConnectError("no table")
        return table(on.strftime("%d.%m.%Y"), *by_day[on])
    return patch("core.obraz_rates._download", side_effect=download)


def keep(on=TODAY, eur="100", usd="90"):
    repo.save_rates(on, {"EUR": Decimal(eur), "USD": Decimal(usd)})


def item(name="Берет", **extra):
    return repo.create_item(MARK, {"type": "clothing", "name": name, **extra})


def card(item_id):
    return repo.item_card(MARK, item_id)


def test_the_table_of_the_bank_is_read_per_one_unit():
    on, rates = obraz_rates.parse(table("07.12.2026", "95,5000", "812,3400"))
    assert (on, rates) == (date(2026, 12, 7), {"EUR": Decimal("95.5"), "USD": Decimal("81.234")})
    for broken in (b"<html>", b'<ValCurs Date="07.12.2026"></ValCurs>', table("07.12.2026", "x", "1")):
        with pytest.raises(ValueError):
            obraz_rates.parse(broken)


def test_when_the_bank_is_silent_the_last_kept_rate_stays_with_its_date():
    with bank({date(2026, 3, 1): ("100", "900")}):
        assert obraz_rates.fetch(date(2026, 3, 1))
        assert obraz_rates.fetch(date(2026, 3, 2)) is None
    wanted = item(state="wishlist")
    repo.add_link(MARK, wanted["id"], {"url": "https://example.invalid/a", "price": 20, "currency": "€"})
    cost = card(wanted["id"])["cost"]
    assert (cost["price"], cost["currency"], cost["rub"], cost["rate_date"]) == (20, "EUR", 2000, date(2026, 3, 1))


def test_without_any_rate_only_the_price_as_it_is():
    bought = item(purchase_price=10, currency="USD")
    assert card(bought["id"])["cost"] == {"price": 10, "currency": "USD", "rub": None, "rate_date": None}
    totals = repo.summary(MARK)["owned"]
    assert (totals["cost"], totals["approx"], totals["cost_other"], totals["priced"]) == (0, False, {"USD": 10}, 0)


def test_links_are_compared_in_rubles_and_sums_say_they_are_approximate():
    keep()
    wanted = item(state="wishlist")
    for number, (price, currency) in enumerate([(2500, "RUB"), (20, "EUR"), (30, "USD")]):
        repo.add_link(MARK, wanted["id"], {"url": f"https://example.invalid/{number}", "price": price, "currency": currency})
    item("Шарф", purchase_price=500)
    assert (card(wanted["id"])["cost"]["currency"], card(wanted["id"])["cost"]["rub"]) == ("EUR", 2000)
    result = repo.summary(MARK)
    assert (result["wishlist"]["cost"], result["wishlist"]["approx"]) == (2000, True)
    assert (result["owned"]["cost"], result["owned"]["approx"]) == (500, False)


def test_marking_as_bought_dates_the_purchase_and_fixes_the_rate_of_that_day():
    wanted = item(state="wishlist", purchase_price=10, currency="EUR")
    keep(eur="100")
    assert card(wanted["id"])["cost"]["rub"] == 1000                      # the wishlist follows today's rate
    repo.update_item(MARK, wanted["id"], {"state": "owned", "purchased_on": None}, today=TODAY)
    with bank({TODAY: ("110", "900")}):
        assert obraz_rates.fix_purchase_rates(MARK, wanted["id"], TODAY) == 1
    keep(on=date(2026, 4, 1), eur="200")
    bought = card(wanted["id"])
    assert (bought["purchased_on"], bought["cost"]["rub"], bought["cost"]["rate_date"]) == (TODAY, 1100, TODAY)


def test_a_given_purchase_date_is_kept_and_a_change_of_it_takes_the_rate_again():
    wanted = item(state="wishlist", purchase_price=10, currency="EUR", purchased_on=date(2026, 1, 5))
    repo.update_item(MARK, wanted["id"], {"state": "owned"}, today=TODAY)
    days = {date(2026, 1, 5): ("80", "900"), date(2026, 2, 5): ("85", "900")}
    with bank(days):
        obraz_rates.fix_purchase_rates(MARK)
        assert card(wanted["id"])["cost"]["rub"] == 800
        repo.update_item(MARK, wanted["id"], {"purchase_price": 20})                  # the price alone: same rate
        assert card(wanted["id"])["cost"]["rub"] == 1600
        repo.update_item(MARK, wanted["id"], {"purchased_on": date(2026, 2, 5)})
        obraz_rates.fix_purchase_rates(MARK)
        assert card(wanted["id"])["cost"]["rub"] == 1700
    repo.update_item(MARK, wanted["id"], {"currency": "USD"})
    assert repo.get_item(MARK, wanted["id"])["purchase_rate"] is None
    repo.update_item(MARK, wanted["id"], {"state": "wishlist"})
    assert repo.items_awaiting_rate(MARK) == []


def test_the_daily_job_never_raises_and_catches_up_later():
    bought = item(purchase_price=10, currency="EUR", purchased_on=date(2026, 1, 5))
    with patch.object(repo, "home_today", return_value=TODAY):
        obraz_rates.daily_job()                                           # the bank is silent: nothing breaks
        assert repo.get_item(MARK, bought["id"])["purchase_rate"] is None
        with bank({TODAY: ("100", "900"), date(2026, 1, 5): ("80", "900")}):
            obraz_rates.daily_job()
    assert repo.get_item(MARK, bought["id"])["purchase_rate"] == 80
    assert repo.current_rates()["EUR"] == (Decimal("100"), TODAY)


def test_the_import_keeps_currencies_of_items_links_and_analogs():
    imports.load_document(MARK, {"source": {"origin": "file", "title": "Пример", "priority": 1, "raw_text": "выдумано"},
                                 "fragments": [
        {"target_type": "wishlist", "payload": {"type": "clothing", "name": "Панама"}},
        {"target_type": "wishlist", "payload": {
            "type": "clothing", "name": "Берет", "purchase_price": 5, "currency": "$",
            "links": [{"url": "https://example.invalid/b", "price": 7, "currency": "eur"}],
            "analogs": [{"name": "Панама", "price": 9, "currency": "€"}]}}]})
    imports.set_status(MARK, [r["id"] for r in imports.list_staging(MARK)], "approved")
    assert imports.commit(MARK)["committed"] == 2
    beret = next(i for i in repo.list_items(MARK) if i["name"] == "Берет")
    full = card(beret["id"])
    assert (full["currency"], full["links"][0]["currency"], full["analogs"][0]["pair"]["currency"]) == ("USD", "EUR", "EUR")
    assert full["attrs"] == {}
    with pytest.raises(ValueError):
        repo.update_item(MARK, beret["id"], {"currency": "тугрик"})
