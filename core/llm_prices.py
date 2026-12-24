"""core/llm_prices.py — what a call cost, by the prices of core/models.py: the spending counter and scripts/llm_usage_stats.py read it.

USD per 1M tokens (input, output). A cache write costs 1.25x the input for a 5-minute TTL and 2x for 1 hour, a cache read
0.1x. Check against the provider's price list when a model is added.
"""
from __future__ import annotations

from core.models import PRICES

# A model the table does not know is counted as the dearest one: the counter may overstate, never hide.
UNKNOWN = (5.00, 25.00)


def price(model: str):
    for prefix, pair in PRICES:
        if (model or "").startswith(prefix):
            return pair
    return UNKNOWN


def cost(model: str, i: int, cw: int, cr: int, o: int, ttl_1h_share: float = 0.0) -> float:
    pin, pout = price(model)
    write_mult = 1.25 * (1 - ttl_1h_share) + 2.0 * ttl_1h_share
    return (i * pin + cw * pin * write_mult + cr * pin * 0.10 + o * pout) / 1_000_000
