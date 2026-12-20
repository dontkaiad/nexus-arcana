"""core/mcp_lists.py — the inventory in Nexus Lists for an agent over MCP (ADR-0061): checks, read, add, undo and the
owner's messages.

The routes (miniapp/backend/routes/mcp_lists.py) and the «↩️ Отменить» button in Nexus call the same functions. No LLM: the
agent already knows what to write. The rules of the agent's channel: one line of text without < or > (the owner's message
goes to Telegram as HTML), a category only from the Nexus list categories, at most ITEMS_MAX things per call. Names of
things never go to logs or alerts: alerts carry the action, an id and a count.
"""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

from core.list_manager import LIST_CATEGORIES, REMIND_DEFAULTS
from core.mcp_memory import McpMemoryError, send_alert  # noqa: F401 — send_alert: the same line format in the log group
from core.obraz_write import line
from core.repos import pg_nexus_lists_mcp_repo as repo

WRITE_LIMIT_PER_DAY = 50
UNDO_LIMIT_PER_DAY = 50
ITEMS_MAX = 30
READ_LIMIT_MAX = 300
UNDO_CALLBACK = "mcp_lists_undo:"
DEFAULT_CATEGORY = "💳 Прочее"
_NAMES_IN_MESSAGE = 15

# Nexus categories only: practice supplies live in Arcana, barter is never in nexus_lists.
CATEGORIES = tuple(c for c in LIST_CATEGORIES if c not in ("🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "🔄 Бартер"))

UNDO_WORDS = {
    "undone": "↩️ Отменено",
    "already_undone": "Уже отменено",
    "expired": "Срок отмены (7 дней) вышел",
    "not_found": "Не нашёл это добавление",
    "changed": "Ты уже поменяла эти пункты сама, оставил как есть",
    "gone": "Этих пунктов уже нет",
}


def _clean_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = line(raw.get("name"), "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    category = raw.get("category") or DEFAULT_CATEGORY
    if category not in CATEGORIES:
        raise McpMemoryError(422, "bad_category", f"category is one of: {', '.join(CATEGORIES)}")
    quantity = raw.get("quantity")
    if quantity is not None and not (0 < float(quantity) <= 10000):
        raise McpMemoryError(422, "bad_quantity", "quantity is above 0 and at most 10000")
    return {"name": name, "category": category, "quantity": quantity, "location": line(raw.get("location"), "location"),
            "note": line(raw.get("note"), "note"), "remind_days": REMIND_DEFAULTS.get(category)}


# ── actions (sync: the routes call them in a thread) ─────────────────────────

def list_inventory(user_id: str, query: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    query = line(query, "query")
    limit = max(1, min(int(limit), READ_LIMIT_MAX))
    items = repo.inventory(user_id, query, limit)
    return {"items": items, "count": len(items)}


def add_inventory(user_id: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not items or len(items) > ITEMS_MAX:
        raise McpMemoryError(422, "bad_items", f"give 1..{ITEMS_MAX} things")
    clean = [_clean_item(i) for i in items]
    res = repo.add_inventory(user_id, clean)
    return {"undo_id": res["write_id"], "added": res["added"], "skipped_existing": res["skipped_existing"],
            "_names": [a["name"] for a in res["added"]]}


def undo(user_id: str, write_id: int) -> Dict[str, Any]:
    """One undo for the route and the button."""
    return repo.undo(user_id, int(write_id))


def public(result: Dict[str, Any]) -> Dict[str, Any]:
    """The answer to the agent: without the owner's message text."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


# ── texts ────────────────────────────────────────────────────────────────────

def chat_text(names: List[str]) -> str:
    shown = ", ".join(html.escape(n) for n in names[:_NAMES_IN_MESSAGE])
    rest = len(names) - _NAMES_IN_MESSAGE
    tail = f" и ещё {rest}" if rest > 0 else ""
    return f"📦 Claude добавил в инвентарь ({len(names)}): {shown}{tail}"


def undo_keyboard(write_id: int) -> dict:
    return {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"{UNDO_CALLBACK}{int(write_id)}"}]]}


def undo_chat_text(removed: int, kept: int) -> str:
    tail = f", {kept} оставил: ты их уже меняла" if kept else ""
    return f"↩️ Claude убрал из инвентаря {removed}{tail}"


def undo_words(res: Dict[str, Any]) -> str:
    if res["outcome"] == "undone" and res.get("kept"):
        return f"↩️ Отменено, {res['kept']} оставил: ты их уже меняла"
    return UNDO_WORDS[res["outcome"]]


def alert_written(write_id: int, count: int) -> str:
    """To the log group: the action, an id and a count only."""
    return f"🤖 Claude, инвентарь: inventory_add #{int(write_id)} ({int(count)})"


def alert_undone(write_id: int, removed: int) -> str:
    return f"🤖 Отменено, инвентарь: inventory_add #{int(write_id)} ({int(removed)})"
