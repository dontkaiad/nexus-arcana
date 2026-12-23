"""core/memory_reserved.py — what Memory never holds as a live row (#421, step 4 of ADR-0058 section 7).

The zone and the city (`user_settings`), the budget plan (`budget_lines`, `budget_windfall`), debts and goals (`debts`, `goals`) and
the Arcana codeword dictionary (`arcana_codewords`) have their own tables. A row of `memories` with one of these keys or
categories is refused: the database trigger `memories_reserved_guard` (migration `e2a4c6b8d0f3`) is the last line, for any path that
writes (bot, Mini App, MCP, import, scripts). Before a write the bot and the agents do not lose the fact: `ordinary_category` gives
a fact the model filed under a reserved category the ordinary category beside it (import, agents), and the memory parser sends a
plan line or a codeword to its table.

The same list closes these keys to the agents' reads (`core/memory_mcp_scope.py`) and to the Mini App list.
"""
from __future__ import annotations

import re
from typing import Dict, Tuple

# key prefixes (lower case) by the table that owns them
SETTINGS_KEYS: Tuple[str, ...] = ("tz_", "city_", "location_")
BUDGET_KEYS: Tuple[str, ...] = ("income_", "постоянно_", "разовый_", "лимит_", "impulse_windfall_")
DEBT_GOAL_KEYS: Tuple[str, ...] = ("долг_", "цель_")
RESERVED_KEY_PREFIXES: Tuple[str, ...] = SETTINGS_KEYS + BUDGET_KEYS + DEBT_GOAL_KEYS
# the technical rows even the owner's trusted agent never reads (money rows are the owner's own and are open to it)
SERVICE_KEY_PREFIXES: Tuple[str, ...] = SETTINGS_KEYS + ("impulse_windfall_",)

# a category a model may name, and the ordinary category such a fact goes to instead (import, agents)
FALLBACK = "🗂 Прочее"
ORDINARY_FOR: Dict[str, str] = {
    "💰 Лимит": FALLBACK, "📥 Доход": FALLBACK, "📋 Долги": FALLBACK, "🎯 Цели": FALLBACK, "Настройки": FALLBACK,
    "🔒 Постоянные": "🏠 Быт", "🎭 Фигуранты": "👥 Люди",
}
RESERVED_CATEGORIES: Tuple[str, ...] = tuple(ORDINARY_FOR)


def _bare(category: str) -> str:
    return re.sub(r"[^\w]+", "", category or "").lower()


_BY_BARE = {_bare(k): v for k, v in ORDINARY_FOR.items()}


def ordinary_category(category: str) -> str:
    """The category itself, or the ordinary one when it is reserved; «Цели» without the emoji counts too."""
    return _BY_BARE.get(_bare(category), category)


def is_reserved(category: str, key_name: str) -> bool:
    return (category or "") in RESERVED_CATEGORIES or (key_name or "").lower().startswith(RESERVED_KEY_PREFIXES)


def like_patterns(prefixes: Tuple[str, ...] = RESERVED_KEY_PREFIXES) -> list:
    """SQL LIKE patterns for the prefixes (the underscore escaped)."""
    return [re.sub(r"([\\%_])", r"\\\1", p) + "%" for p in prefixes]
