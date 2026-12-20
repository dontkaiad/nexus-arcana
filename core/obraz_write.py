"""core/obraz_write.py — wardrobe changes from an agent over MCP (#414): checks, the actions, undo and the owner's messages.

The routes (miniapp/backend/routes/mcp_obraz_write.py) and the «↩️ Отменить» button in Nexus call the same functions. No LLM:
the agent already understood what to change. Field limits and choices are the repo's (`pg_obraz_repo`); here are only the
rules of the agent's channel: one line of text, no < or > (the owner's message goes to Telegram as HTML), and money only with a
known currency. Texts of things never go to logs or alerts: alerts carry the action and an id.
"""
from __future__ import annotations

import html
from datetime import date
from typing import Any, Dict, List, Optional

from core.mcp_memory import _CTRL, McpMemoryError, send_alert  # noqa: F401 — send_alert: the same line format in the log group
from core.repos import pg_obraz_mcp_repo as writes
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import PROFILE_LABELS

WRITE_LIMIT_PER_DAY = 200   # one cleanup of cards, plan and looks takes more than 50 (#441)
UNDO_LIMIT_PER_DAY = 50
UNDO_CALLBACK = "mcp_obraz_undo:"
LOOK_ENTRIES_MAX = 30

UNDO_WORDS = {
    "undone": "↩️ Отменено",
    "already_undone": "Уже отменено",
    "expired": "Срок отмены (7 дней) вышел",
    "not_found": "Не нашёл это изменение",
    "changed": "Ты уже поменяла это сама, оставила как есть",
    "gone": "Этой записи уже нет",
}
_ACTION_WORDS = {
    "wishlist_add": "добавил в вишлист", "target_change": "поправил пункт плана", "target_count": "засчитал в план",
    "target_uncount": "снял с пункта плана",
    "look_add": "собрал образ", "condition_set": "поменял состояние",
    "item_add": "добавил вещь", "item_edit": "поправил вещь", "item_bought": "отметил купленной",
    "profile_change": "поправил профиль", "measurement_add": "записал мерку", "target_add": "добавил пункт плана",
    "look_change": "поправил образ",
}
_FIELD_WORDS = {
    "name": "название", "type": "вид", "brand": "бренд", "color": "цвет", "size": "размер", "material": "материал",
    "seasons": "сезоны", "wear_notes": "как носить", "care_notes": "уход", "usage_notes": "как пользоваться",
    "why_this": "почему она", "replace_when": "когда заменить", "notes": "заметки", "priority": "приоритет",
    "title": "название", "scenario": "сценарий", "weather": "погода", "entries": "состав",
}
_CONDITION_WORDS = {"in_use": "носится", "repair": "в починке", "discard": "на выброс", "keepsake": "память", "selling": "продаю"}


def line(raw: Optional[str], field: str) -> Optional[str]:
    """One line without control characters and without < >; None for nothing."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if _CTRL.search(text) or "<" in text or ">" in text:
        raise McpMemoryError(422, f"bad_{field}", f"{field} must be one line without control characters and without < >")
    return text


def _repo_error(e: Exception) -> McpMemoryError:
    if isinstance(e, repo.NotFound):
        return McpMemoryError(404, "not_found", f"{e} not found")
    return McpMemoryError(422, "bad_value", str(e))


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (repo.NotFound, ValueError) as e:
        raise _repo_error(e)


# ── actions (sync: the routes call them in a thread) ─────────────────────────

def add_wishlist(user_id: str, *, name: str, type: str, color: Optional[str] = None, size: Optional[str] = None,
                 why_this: Optional[str] = None, priority: Optional[int] = None, url: Optional[str] = None,
                 price: Optional[float] = None, currency: Optional[str] = None) -> Dict[str, Any]:
    name = line(name, "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    values = {"name": name, "type": type, "color": line(color, "color"), "size": line(size, "size"),
              "why_this": line(why_this, "why_this"), "priority": priority}
    values = {k: v for k, v in values.items() if v is not None}
    similar = _run(repo.similar_items, user_id, name, type=type, color=values.get("color"))
    link = None
    if url:
        link = {"url": url, "price": price, "currency": currency or "RUB"}
    elif price is not None:
        values.update(purchase_price=price, currency=currency or "RUB")
    res = _run(writes.add_wishlist, user_id, values, link)
    item = res["item"]
    return {"id": item["id"], "undo_id": res["write_id"], "similar": similar, "_text": f"«{item['name']}»"}


def change_target(user_id: str, target_id: int, *, target_qty: Optional[int] = None, spec: Optional[str] = None,
                  note: Optional[str] = None) -> Dict[str, Any]:
    values = {k: v for k, v in (("target_qty", target_qty), ("spec", line(spec, "spec")), ("note", line(note, "note")))
              if v is not None}
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give target_qty, spec or note")
    res = _run(writes.change_target, user_id, target_id, values)
    if res is None:
        raise McpMemoryError(404, "not_found", "target not found")
    t = res["target"]
    return {"id": t["id"], "undo_id": res["write_id"], "have_to": t["target_qty"], "_text": f"«{_target_name(t)}»"}


def count_towards_target(user_id: str, target_id: int, item_id: int, qty: Optional[int] = None) -> Dict[str, Any]:
    res = _run(writes.count_towards_target, user_id, target_id, item_id, qty)
    return {"id": target_id, "undo_id": res["write_id"],
            "_text": f"«{res['item_name']}» → «{_target_name(res['target'])}»"}


def uncount_from_target(user_id: str, target_id: int, item_id: int) -> Dict[str, Any]:
    res = _run(writes.uncount_from_target, user_id, target_id, item_id)
    return {"id": target_id, "undo_id": res["write_id"],
            "_text": f"«{res['item_name']}» ← «{_target_name(res['target'])}»"}


def _clean_entries(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not entries or len(entries) > LOOK_ENTRIES_MAX:
        raise McpMemoryError(422, "bad_entries", f"a look has 1..{LOOK_ENTRIES_MAX} entries")
    clean = []
    for entry in entries:
        words = line(entry.get("free_text"), "entry")
        if entry.get("item_id"):
            clean.append({"item_id": int(entry["item_id"]), "free_text": words})
        elif words:
            clean.append({"free_text": words})
        else:
            raise McpMemoryError(422, "bad_entries", "each entry is an item_id or free_text")
    return clean


def add_look(user_id: str, *, title: str, entries: List[Dict[str, Any]], scenario: Optional[str] = None,
             seasons: Optional[List[str]] = None, weather: Optional[str] = None, notes: Optional[str] = None) -> Dict[str, Any]:
    title = line(title, "title")
    if not title:
        raise McpMemoryError(422, "bad_title", "title is empty")
    clean = _clean_entries(entries)
    values = {"title": title, "scenario": line(scenario, "scenario"), "seasons": seasons or [],
              "weather": line(weather, "weather"), "notes": line(notes, "notes")}
    res = _run(writes.add_look, user_id, values, clean)
    return {"id": res["look"]["id"], "undo_id": res["write_id"], "_text": f"«{res['look']['title']}»"}


def set_condition(user_id: str, item_id: int, *, condition: str, sale_price: Optional[float] = None,
                  sale_currency: Optional[str] = None, sale_where: Optional[str] = None) -> Dict[str, Any]:
    values: Dict[str, Any] = {"condition": condition}
    if condition == "selling":
        for key, value in (("sale_price", sale_price), ("sale_currency", sale_currency),
                           ("sale_where", line(sale_where, "sale_where"))):
            if value is not None:
                values[key] = value
    elif any(v is not None for v in (sale_price, sale_currency, sale_where)):
        raise McpMemoryError(422, "bad_sale", "sale fields go only with condition selling")
    try:
        res = writes.set_condition(user_id, item_id, values)
    except ValueError as e:
        if str(e) == "not owned":
            raise McpMemoryError(409, "not_owned", "only an owned thing has a condition")
        raise _repo_error(e)
    except repo.NotFound as e:
        raise _repo_error(e)
    item = res["item"]
    return {"id": item["id"], "undo_id": res["write_id"],
            "_text": f"«{item['name']}»: {_CONDITION_WORDS.get(condition, condition)}"}


_TEXT_FIELDS = ("name", "brand", "color", "size", "material", "wear_notes", "care_notes", "usage_notes", "why_this",
                "replace_when", "notes")


def _thing_values(values: Dict[str, Any]) -> Dict[str, Any]:
    """Text fields one line each; None means «not sent» and is dropped."""
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            continue
        out[key] = line(value, key) if key in _TEXT_FIELDS else value
    return out


def _money(values: Dict[str, Any], price: Optional[float], currency: Optional[str]) -> None:
    if price is not None:
        values.update(purchase_price=price, currency=currency or "RUB")
    elif currency is not None:
        raise McpMemoryError(422, "bad_value", "currency goes only with price")


def add_item(user_id: str, *, name: str, type: str, price: Optional[float] = None, currency: Optional[str] = None,
             purchased_on: Optional[date] = None, **fields: Any) -> Dict[str, Any]:
    values = _thing_values({"name": name, "type": type, **fields})
    if not values.get("name"):
        raise McpMemoryError(422, "bad_name", "name is empty")
    _money(values, price, currency)
    if purchased_on is not None:
        values["purchased_on"] = purchased_on
    similar = _run(repo.similar_items, user_id, values["name"], type=type, color=values.get("color"))
    res = _run(writes.add_item, user_id, values)
    item = res["item"]
    return {"id": item["id"], "undo_id": res["write_id"], "similar": similar, "_text": f"«{item['name']}»"}


def edit_item(user_id: str, item_id: int, *, clear: Optional[List[str]] = None, **fields: Any) -> Dict[str, Any]:
    values = _thing_values(fields)
    for key in clear or []:
        if key in ("name", "type"):
            raise McpMemoryError(422, "bad_clear", "name and type cannot be cleared")
        if key in values:
            raise McpMemoryError(422, "bad_clear", f"{key} is both set and cleared")
        values[key] = [] if key == "seasons" else None
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field to set or to clear")
    res = _run(writes.edit_item, user_id, item_id, values)
    item = res["item"]
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": item["id"], "undo_id": res["write_id"], "changed": sorted(values), "_text": f"«{item['name']}»: {words}"}


def mark_bought(user_id: str, item_id: int, *, price: Optional[float] = None, currency: Optional[str] = None,
                purchased_on: Optional[date] = None, size: Optional[str] = None,
                color: Optional[str] = None) -> Dict[str, Any]:
    values = _thing_values({"size": size, "color": color})
    _money(values, price, currency)
    if purchased_on is not None:
        values["purchased_on"] = purchased_on
    try:
        res = writes.mark_bought(user_id, item_id, values)
    except ValueError as e:
        if str(e) == "not wishlist":
            raise McpMemoryError(409, "not_wishlist", "only a wishlist thing can be bought")
        raise _repo_error(e)
    except repo.NotFound as e:
        raise _repo_error(e)
    item = res["item"]
    return {"id": item["id"], "undo_id": res["write_id"], "purchased_on": str(item.get("purchased_on") or ""),
            "_text": f"«{item['name']}»"}


def change_profile(user_id: str, section: str, *, text: Optional[str] = None, add: Optional[List[str]] = None,
                   remove: Optional[List[str]] = None) -> Dict[str, Any]:
    add = [x for x in (line(e, "entry") for e in add or []) if x]
    remove = [x for x in (line(e, "entry") for e in remove or []) if x]
    words = None if text is None else line(text, "text") or ""
    if words is None and not add and not remove:
        raise McpMemoryError(422, "nothing_to_change", "give text, add or remove")
    try:
        res = writes.change_profile(user_id, section, text=words, add=add, remove=remove)
    except ValueError as e:
        if str(e) == "no such entry":
            raise McpMemoryError(404, "no_entry", "an entry to remove is not in the section")
        raise _repo_error(e)
    return {"id": res["id"], "undo_id": res["write_id"], "section": section,
            "_text": f"«{PROFILE_LABELS.get(section, section)}»"}


def add_measurement(user_id: str, *, name: str, value: float, measured_on: Optional[date] = None,
                    note: Optional[str] = None) -> Dict[str, Any]:
    name = line(name, "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    try:
        res = writes.add_measurement(user_id, name, value, measured_on or repo.home_today(), line(note, "note"))
    except repo.NotFound:
        raise McpMemoryError(404, "no_measure_type", "no such measure type in the Atelier")
    except ValueError as e:
        raise _repo_error(e)
    number = res["value"].normalize()
    return {"id": res["measurement_id"], "undo_id": res["write_id"],
            "_text": f"{res['name']}: {number:f} {res['unit']}"}


def add_target(user_id: str, *, category: str, need: int, spec: Optional[str] = None, note: Optional[str] = None,
               type: Optional[str] = None) -> Dict[str, Any]:
    category = line(category, "category")
    if not category:
        raise McpMemoryError(422, "bad_category", "category is empty")
    values = {"category": category, "target_qty": need, "spec": line(spec, "spec"), "note": line(note, "note"),
              "type": type}
    try:
        res = writes.add_target(user_id, values)
    except ValueError as e:
        if str(e) == "target exists":
            raise McpMemoryError(409, "target_exists", "the plan already has this point")
        raise _repo_error(e)
    t = res["target"]
    return {"id": t["id"], "undo_id": res["write_id"], "_text": f"«{_target_name(t)}»"}


def change_look(user_id: str, look_id: int, *, entries: Optional[List[Dict[str, Any]]] = None,
                **fields: Any) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for key in ("title", "scenario", "weather", "notes"):
        if fields.get(key) is not None:
            values[key] = line(fields[key], key)
            if key == "title" and not values[key]:
                raise McpMemoryError(422, "bad_title", "title is empty")
    if fields.get("seasons") is not None:
        values["seasons"] = fields["seasons"]
    if entries is not None:
        values["entries"] = _clean_entries(entries)
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field or entries")
    res = _run(writes.change_look, user_id, look_id, values)
    if res is None:
        raise McpMemoryError(404, "not_found", "look not found")
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": look_id, "undo_id": res["write_id"], "_text": f"«{res['look']['title']}»: {words}"}


def undo(user_id: str, write_id: int) -> Dict[str, Any]:
    """One undo for the route and the button. → {outcome, action?, ref_id?}."""
    return writes.undo(user_id, int(write_id))


def public(result: Dict[str, Any]) -> Dict[str, Any]:
    """The answer to the agent: without the owner's message text."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _target_name(target: Dict[str, Any]) -> str:
    return f"{target['category']}: {target['spec']}" if target.get("spec") else target["category"]


# ── texts ────────────────────────────────────────────────────────────────────

def chat_text(action: str, text: str) -> str:
    return f"🪞 Claude {_ACTION_WORDS[action]}: {html.escape(text)}"


def undo_keyboard(write_id: int) -> dict:
    return {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"{UNDO_CALLBACK}{int(write_id)}"}]]}


def undo_chat_text(action: str) -> str:
    return f"↩️ Claude отменил: {_ACTION_WORDS.get(action, 'изменение')}"


def alert_written(action: str, ref_id: int) -> str:
    """To the log group: the action and an id only."""
    return f"🤖 Claude, гардероб: {action} #{int(ref_id)}"


def alert_undone(action: str, ref_id: int) -> str:
    return f"🤖 Отменено, гардероб: {action} #{int(ref_id)}"
