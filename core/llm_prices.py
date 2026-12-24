"""core/llm_prices.py — what a call cost, by the prices of core/models.py: the spending counter and scripts/llm_usage_stats.py read it.

A cache write costs 1.25x the input for a 5-minute TTL and 2x for 1 hour; the share of a cache read is in core/models.py.
A speech model is priced by the minute, and its row of the log holds seconds instead of input tokens.
"""
from __future__ import annotations

from core.models import CACHE_READ_SHARE, PRICE_PER_MINUTE, PRICES

# A model the table does not know is counted as the dearest one: the counter may overstate, never hide.
UNKNOWN = (10.00, 50.00)


def price(model: str):
    for prefix, pair in PRICES:
        if (model or "").startswith(prefix):
            return pair
    return UNKNOWN


def cost(model: str, i: int, cw: int, cr: int, o: int, ttl_1h_share: float = 0.0) -> float:
    if model in PRICE_PER_MINUTE:
        return i / 60 * PRICE_PER_MINUTE[model]
    pin, pout = price(model)
    write_mult = 1.25 * (1 - ttl_1h_share) + 2.0 * ttl_1h_share
    read_mult = next((share for prefix, share in CACHE_READ_SHARE.items() if (model or "").startswith(prefix)), 0.10)
    return (i * pin + cw * pin * write_mult + cr * pin * read_mult + o * pout) / 1_000_000
