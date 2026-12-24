"""The places of Nexus on the map (core/module_map): tasks, purchases, inventory, notes, and her own words."""
from __future__ import annotations

from typing import Any, Dict, List

from core.module_map import Place

LIMIT = 20


def _fold(value: str) -> str:
    return str(value or "").lower().replace("ё", "е")


def _match(rows: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    words = _fold(query).split()
    return [r for r in rows if all(w in _fold(r["title"]) for w in words)][:LIMIT]


def _owner(user_id: str) -> str:
    if not user_id:                      # the readers take an empty owner for «everybody»
        raise ValueError("no owner")
    return user_id


def _tasks(user_id: str, shelf: str, about: str, query: str) -> Any:
    from nexus.repos.pg_tasks_repo import _list_active_sync
    return _match([{"title": t.title, "deadline": t.deadline[:16], "category": t.category}
                   for t in _list_active_sync(_owner(user_id), True)], query)


def _notes(user_id: str, shelf: str, about: str, query: str) -> Any:
    from nexus.repos.pg_notes_repo import _list_recent_sync
    rows = _list_recent_sync(_owner(user_id), 300)
    if shelf:
        rows = [n for n in rows if _fold(shelf) in [_fold(t) for t in n.tags]]
    return _match([{"title": n.title, "tags": n.tags, "date": n.date} for n in rows], query)


def _list(kind: str):
    def read(user_id: str, shelf: str, about: str, query: str) -> Any:
        from core import mcp_lists
        items = (mcp_lists.list_shopping if kind == "purchases" else mcp_lists.list_inventory)(_owner(user_id), limit=300)
        return _match([{"title": i["name"], "quantity": i.get("quantity")} for i in items["items"]], query)

    return read


def _words(user_id: str, shelf: str, about: str, query: str) -> Any:
    """Her words as they came (inbox_thoughts): never summed up, never changed; forwarded ones are not hers."""
    from nexus.repos import pg_inbox_repo
    words = query.split()
    if not words:
        return "назови слова в query"
    return pg_inbox_repo.search_words(_owner(user_id), words)


PLACES = [
    Place("tasks", "core", "дела: сделать, позвонить (add_task)", _tasks),
    Place("purchases", "core", "что купить (add_to_list buy)", _list("purchases")),
    Place("inventory", "core", "что есть дома: техника, расходники (add_to_list have)", _list("inventory")),
    Place("notes", "core", "идеи, ссылки, неясное (add_note)", _notes),
    Place("words", "core", "её прежние слова, если факт неясен; нужен query", _words),
]
