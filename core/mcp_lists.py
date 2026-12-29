"""core/mcp_lists.py — the inventory in Nexus Lists for an agent over MCP (ADR-0061): checks, read, add, undo and the
owner's messages.

The routes (miniapp/backend/routes/mcp_lists.py) and the «↩️ Отменить» button in Nexus call the same functions. No LLM: the
agent already knows what to write. The rules of the agent's channel: one line of text without < or > (the owner's message
goes to Telegram as HTML), a category only from the Nexus list categories, at most ITEMS_MAX things per call. Names of
things never go to logs or alerts: alerts carry the action, an id and a count.

#445: the Arcana inventory (the practice tab) in the same shape, for the practice token: its own categories, no barter, and
a name or note that matches a client name is refused, as a practice title is (ADR-0040).

#461: Shopping in Nexus Lists under the lists token: the Nexus categories, an optional priority, the same undo.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from core import categories, mcp_practice                     # the client-name rule of practice titles (ADR-0040)
from core.list_manager import LIST_CATEGORIES, REMIND_DEFAULTS
from core.mcp_memory import McpMemoryError, one_line as line, send_alert  # noqa: F401 — send_alert: the same line format in the log group
from core.repos import pg_nexus_lists_mcp_repo as repo

WRITE_LIMIT_PER_DAY = 50
UNDO_LIMIT_PER_DAY = 50
ITEMS_MAX = 30
PRICE_MAX = 10_000_000
READ_LIMIT_MAX = 300
UNDO_CALLBACK = "mcp_lists_undo:"
DEFAULT_CATEGORY = "💳 Прочее"

# Nexus categories only: practice supplies live in Arcana, barter is never in nexus_lists.
CATEGORIES = tuple(c for c in LIST_CATEGORIES if c not in ("🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "🔄 Бартер"))
# The Arcana inventory tab's categories (miniapp/backend/routes/arcana_inventory.py ARCANA_INV_CATEGORIES); never barter.
ARCANA_CATEGORIES = ("🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "💳 Прочее")
# the action of each journal row by the token that may undo it
NEXUS_ACTIONS, ARCANA_ACTIONS = (repo.NEXUS_ADD, repo.SHOPPING_ADD), (repo.ARCANA_ADD,)
# Shopping priorities as stored (core/repos/pg_nexus_lists_repo.py NOTION_PRIORITY_TO_PG values)
PRIORITIES = ("можно_потом", "важно", "срочно")

UNDO_WORDS = {
    "undone": "↩️ Отменено",
    "already_undone": "Уже отменено",
    "expired": "Срок отмены (7 дней) вышел",
    "not_found": "Не нашёл это добавление",
    "changed": "Ты уже поменяла эти пункты сама, оставил как есть",
    "gone": "Этих пунктов уже нет",
}


def _nexus_category(raw: Dict[str, Any]) -> str:
    category = raw.get("category") or DEFAULT_CATEGORY
    if category in CATEGORIES:
        return category
    # the token of the lists does not write to the Atelier: the agent is told where such a thing goes
    where = "cosmetics and hygiene live in the Atelier, add them to its wishlist or things; " if categories.is_care(category) else ""
    raise McpMemoryError(422, "bad_category", f"{where}category is one of: {', '.join(CATEGORIES)}")


def _clean_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = line(raw.get("name"), "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    category = _nexus_category(raw)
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


def undo(user_id: str, write_id: int, actions: Optional[tuple] = None) -> Dict[str, Any]:
    """One undo for the routes and the button. A route passes the actions of its own token; the button passes none."""
    return repo.undo(user_id, int(write_id), actions=actions)


# ── Shopping (#461) ──────────────────────────────────────────────────────────

def _clean_shop_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = line(raw.get("name"), "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    category = _nexus_category(raw)
    quantity = raw.get("quantity")
    if quantity is not None and not (0 < float(quantity) <= 10000):
        raise McpMemoryError(422, "bad_quantity", "quantity is above 0 and at most 10000")
    priority = raw.get("priority")
    if priority is not None and priority not in PRIORITIES:
        raise McpMemoryError(422, "bad_priority", f"priority is one of: {', '.join(PRIORITIES)}")
    price = raw.get("price_plan")
    if price is not None and not (0 < float(price) <= PRICE_MAX):
        raise McpMemoryError(422, "bad_price", f"price_plan is above 0 and at most {PRICE_MAX}")
    return {"name": name, "category": category, "quantity": quantity, "note": line(raw.get("note"), "note"),
            "priority": priority, "group": line(raw.get("group"), "group"), "price_plan": price}


def list_shopping(user_id: str, query: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    query = line(query, "query")
    limit = max(1, min(int(limit), READ_LIMIT_MAX))
    items = repo.shopping(user_id, query, limit)
    return {"items": items, "count": len(items)}


def add_shopping(user_id: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not items or len(items) > ITEMS_MAX:
        raise McpMemoryError(422, "bad_items", f"give 1..{ITEMS_MAX} things")
    clean = [_clean_shop_item(i) for i in items]
    res = repo.add_shopping(user_id, clean)
    return {"undo_id": res["write_id"], "added": res["added"], "skipped_existing": res["skipped_existing"],
            "_names": [a["name"] for a in res["added"]]}


# ── the Arcana inventory (#445) ──────────────────────────────────────────────

def _clean_arcana_item(raw: Dict[str, Any], client_names: Iterable[str]) -> Dict[str, Any]:
    name = line(raw.get("name"), "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    category = raw.get("category") or DEFAULT_CATEGORY
    if category not in ARCANA_CATEGORIES:
        raise McpMemoryError(422, "bad_category", f"category is one of: {', '.join(ARCANA_CATEGORIES)}")
    quantity = raw.get("quantity")
    if quantity is not None and not (0 < float(quantity) <= 10000):
        raise McpMemoryError(422, "bad_quantity", "quantity is above 0 and at most 10000")
    note = line(raw.get("note"), "note")
    names = list(client_names)
    for text in (name, note):
        if text and mcp_practice.title_has_client_name(text, names):
            raise McpMemoryError(422, "client_name", "a name or note matches a client name; write it without the name")
    expires = raw.get("expires_at")
    if expires is not None and not isinstance(expires, date):
        raise McpMemoryError(422, "bad_expires_at", "expires_at is a date YYYY-MM-DD")
    return {"name": name, "category": category, "quantity": quantity, "note": note, "expires_at": expires,
            "remind_days": REMIND_DEFAULTS.get(category)}


def list_arcana_inventory(user_id: str, query: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    query = line(query, "query")
    limit = max(1, min(int(limit), READ_LIMIT_MAX))
    items = repo.arcana_inventory(user_id, query, limit)
    return {"items": items, "count": len(items)}


def add_arcana_inventory(user_id: str, items: List[Dict[str, Any]], client_names: Iterable[str]) -> Dict[str, Any]:
    if not items or len(items) > ITEMS_MAX:
        raise McpMemoryError(422, "bad_items", f"give 1..{ITEMS_MAX} things")
    names = list(client_names)
    clean = [_clean_arcana_item(i, names) for i in items]
    res = repo.add_arcana_inventory(user_id, clean)
    return {"undo_id": res["write_id"], "added": res["added"], "skipped_existing": res["skipped_existing"],
            "_names": [a["name"] for a in res["added"]]}


def public(result: Dict[str, Any]) -> Dict[str, Any]:
    """The answer to the agent: without the owner's message text."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


# ── texts ────────────────────────────────────────────────────────────────────

def chat_text(names: List[str], *, arcana: bool = False, shopping: bool = False) -> str:
    """Об отдельных записях бот не пишет (#492): пустой текст не отправляется. Журнал и отмена через MCP остаются."""
    return ""


def undo_keyboard(write_id: int) -> dict:
    return {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"{UNDO_CALLBACK}{int(write_id)}"}]]}


def undo_chat_text(removed: int, kept: int, action: str = repo.NEXUS_ADD) -> str:
    """Отмену агент видит в ответе маршрута; в чат не пишем (#492)."""
    return ""


def undo_words(res: Dict[str, Any]) -> str:
    if res["outcome"] == "undone" and res.get("kept"):
        return f"↩️ Отменено, {res['kept']} оставил: ты их уже меняла"
    return UNDO_WORDS[res["outcome"]]


def alert_written(write_id: int, count: int, action: str = repo.NEXUS_ADD) -> str:
    """To the log group: the action, an id and a count only."""
    return f"🤖 Claude, инвентарь: {action} #{int(write_id)} ({int(count)})"


def alert_undone(write_id: int, removed: int, action: str = repo.NEXUS_ADD) -> str:
    return f"🤖 Отменено, инвентарь: {action} #{int(write_id)} ({int(removed)})"
