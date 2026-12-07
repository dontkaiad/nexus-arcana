"""core/obraz_rates.py — central bank rates for wardrobe prices (ADR-0046).

The only external call is a GET of the daily table of cbr.ru for a date: no key, nothing about the owner.
A failure is never an error for the caller: the newest kept rate is shown with its date, and fixing the rate
of a purchase is tried again by the daily job.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, Optional, Tuple

import httpx

from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import CURRENCIES

logger = logging.getLogger("obraz.rates")

CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"
FOREIGN = CURRENCIES[1:]
_ATTEMPTS = 3
_TIMEOUT = 10.0


def _download(on: date) -> bytes:
    """The daily table in force on `on`. Retries what may pass: network trouble and 5xx."""
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            response = httpx.get(CBR_URL, params={"date_req": on.strftime("%d/%m/%Y")}, timeout=_TIMEOUT,
                                 follow_redirects=True)
            response.raise_for_status()
            return response.content
        except httpx.HTTPStatusError as e:
            if e.response.status_code < 500 or attempt == _ATTEMPTS:
                raise
        except httpx.TransportError:
            if attempt == _ATTEMPTS:
                raise
    raise RuntimeError("unreachable")


def parse(content: bytes) -> Tuple[date, Dict[str, Decimal]]:
    """XML of cbr.ru → (the date of the rates, {code: rubles per one unit}). ValueError if it is not that."""
    try:
        root = ET.fromstring(content)
        on = datetime.strptime(root.attrib["Date"], "%d.%m.%Y").date()
        rates = {}
        for valute in root.findall("Valute"):
            code = valute.findtext("CharCode")
            if code in FOREIGN:
                value = Decimal(valute.findtext("Value").replace(",", "."))
                rates[code] = (value / Decimal(valute.findtext("Nominal"))).quantize(Decimal("0.000001"))
    except (ET.ParseError, KeyError, AttributeError, InvalidOperation, ZeroDivisionError) as e:
        raise ValueError(f"not a rates table: {type(e).__name__}")
    if set(rates) != set(FOREIGN) or any(rate <= 0 for rate in rates.values()):
        raise ValueError("a rate is missing")
    return on, rates


def fetch(on: date) -> Optional[Tuple[date, Dict[str, Decimal]]]:
    """Downloads and keeps the rates in force on `on`; None when the bank cannot be asked."""
    try:
        found = parse(_download(on))
    except (httpx.HTTPError, ValueError, OSError) as e:
        logger.warning("rates for %s not received: %s", on.isoformat(), type(e).__name__)
        return None
    repo.save_rates(*found)
    return found


def fix_purchase_rates(user_id: Optional[str] = None, item_id: Optional[int] = None,
                       today: Optional[date] = None) -> int:
    """Gives bought foreign-currency things the rate of their purchase day (of today when no day is known).
    What the bank could not answer for stays open. Returns how many were fixed."""
    waiting = repo.items_awaiting_rate(user_id, item_id)
    asked: Dict[date, Optional[tuple]] = {}
    fixed = 0
    for item in waiting:
        day = item["purchased_on"] or today or repo.home_today()
        if day not in asked:
            asked[day] = fetch(day)
        if asked[day]:
            on, rates = asked[day]
            repo.fix_rate(item["id"], rates[item["currency"]], on)
            fixed += 1
    return fixed


def daily_job() -> None:
    """Today's rates, then the purchases still without one. Never raises: a scheduler job."""
    try:
        fetch(repo.home_today())
        fix_purchase_rates()
    except Exception:                                  # noqa: BLE001 - tomorrow is another try
        logger.exception("rates job failed")
