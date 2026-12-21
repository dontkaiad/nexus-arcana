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
    "item_state": "перенёс вещь", "wear_add": "отметил «Надела»", "link_add": "добавил ссылку на магазин",
    "link_change": "поправил ссылку на магазин", "routine_add": "добавил уход", "routine_change": "поправил уход",
    "guide_add": "добавил гайд", "guide_change": "поправил гайд", "service_add": "добавил мастера",
    "service_change": "поправил мастера",
}
_FIELD_WORDS = {
    "name": "название", "type": "вид", "brand": "бренд", "color": "оттенок", "color_category": "цвет", "size": "размер", "material": "материал",
    "seasons": "сезоны", "places": "где носить", "uses_per_pack": "хватает на", "wear_notes": "как носить", "care_notes": "уход", "usage_notes": "как пользоваться",
    "why_this": "почему она", "replace_when": "когда заменить", "notes": "заметки", "priority": "приоритет",
    "title": "название", "scenario": "сценарий", "weather": "погода", "entries": "состав",
    "availability": "наличие", "role": "роль", "composition": "состав", "volume": "объём", "opened_on": "вскрыто",
    "expires_on": "годен до", "areas": "область", "usage_frequency": "частота", "routine_order": "порядок в рутине",
    "cat_risk": "кот-риск", "purchased_on": "дата покупки", "purchase_price": "цена", "currency": "валюта",
    "purchase_no": "номер покупки", "shop": "магазин", "url": "адрес", "price": "цена", "checked_on": "дата цены",
    "promo_until": "акция до", "verdict": "вердикт", "verdict_reason": "почему", "steps": "шаги",
    "body_md": "текст", "tags": "теги", "category": "раздел", "item_id": "вещь", "routine_id": "уход",
    "kind": "вид", "address": "адрес", "price_note": "цены", "valid_until": "актуально до", "status": "статус",
    "periodicity": "как часто", "schedule_kind": "расписание", "every_n_days": "раз в N дней", "condition": "условие",
}
_STATE_WORDS = {"owned": "в «есть»", "wishlist": "в вишлист", "archived": "в архив", "rejected": "в «отказалась»"}
_AVAILABILITY_WORDS = {"in_stock": "есть", "running_low": "заканчивается", "out": "закончилось"}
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

def add_wishlist(user_id: str, *, name: str, type: str, color: Optional[str] = None,
                 color_category: Optional[str] = None, size: Optional[str] = None,
                 why_this: Optional[str] = None, priority: Optional[int] = None, url: Optional[str] = None,
                 price: Optional[float] = None, currency: Optional[str] = None) -> Dict[str, Any]:
    name = line(name, "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    values = {"name": name, "type": type, "color": line(color, "color"), "color_category": color_category,
              "size": line(size, "size"),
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
                "replace_when", "notes", "composition", "volume", "usage_frequency")
_TEXT_LISTS = ("areas", "cat_risk")


def _thing_values(values: Dict[str, Any]) -> Dict[str, Any]:
    """Text fields one line each; None means «not sent» and is dropped."""
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            continue
        if key in _TEXT_FIELDS:
            out[key] = line(value, key)
        elif key in _TEXT_LISTS:
            out[key] = [x for x in (line(v, key) for v in value) if x]
        else:
            out[key] = value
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


def edit_item(user_id: str, item_id: int, *, clear: Optional[List[str]] = None, price: Optional[float] = None,
              **fields: Any) -> Dict[str, Any]:
    """Fields of a thing. `price` is the purchase price; `currency` may change alone. `clear` names fields to empty
    (`price` for the purchase price)."""
    values = _thing_values(fields)
    if price is not None:
        values["purchase_price"] = price
    for name in clear or []:
        key = "purchase_price" if name == "price" else name
        if key in ("name", "type", "currency"):
            raise McpMemoryError(422, "bad_clear", "name, type and currency cannot be cleared")
        if key in values:
            raise McpMemoryError(422, "bad_clear", f"{name} is both set and cleared")
        values[key] = [] if key in writes.LIST_ITEM_FIELDS else None
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field to set or to clear")
    res = _run(writes.edit_item, user_id, item_id, values)
    item = res["item"]
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": item["id"], "undo_id": res["write_id"], "changed": sorted(values), "_text": f"«{item['name']}»: {words}"}


def set_state(user_id: str, item_id: int, *, state: str) -> Dict[str, Any]:
    try:
        res = writes.set_state(user_id, item_id, state)
    except ValueError as e:
        if str(e) == "use bought":
            raise McpMemoryError(409, "use_bought", "a wanted thing becomes owned through item/bought")
        if str(e) == "same state":
            raise McpMemoryError(409, "same_state", "the thing is already in this state")
        raise _repo_error(e)
    except repo.NotFound as e:
        raise _repo_error(e)
    item = res["item"]
    return {"id": item["id"], "undo_id": res["write_id"], "state": state,
            "_text": f"«{item['name']}» {_STATE_WORDS.get(state, state)}"}


def add_wear(user_id: str, *, item_id: Optional[int] = None, look_id: Optional[int] = None,
             worn_on: Optional[date] = None) -> Dict[str, Any]:
    if (item_id is None) == (look_id is None):
        raise McpMemoryError(422, "bad_wear", "give item_id or look_id, one of them")
    today = repo.home_today()
    try:
        res = writes.add_wear(user_id, worn_on or today, today, item_id=item_id, look_id=look_id)
    except ValueError as e:
        if str(e) == "only an owned thing can be worn":
            raise McpMemoryError(409, "not_owned", "only an owned thing can be worn")
        if str(e) == "nothing in the look to wear":
            raise McpMemoryError(409, "nothing_to_wear", "the look has no owned thing")
        raise _repo_error(e)
    except repo.NotFound as e:
        raise _repo_error(e)
    day = res["worn_on"].isoformat()
    return {"id": item_id or look_id, "undo_id": res["write_id"], "worn_on": day, "marked": res["marked"],
            "already": res["already"], "_text": f"«{res['name']}», {day}"}


def add_link(user_id: str, item_id: int, *, url: str, shop: Optional[str] = None, price: Optional[float] = None,
             currency: Optional[str] = None, checked_on: Optional[date] = None, promo_until: Optional[date] = None,
             verdict: Optional[str] = None, verdict_reason: Optional[str] = None) -> Dict[str, Any]:
    values: Dict[str, Any] = {"url": url, "shop": line(shop, "shop"), "verdict_reason": line(verdict_reason, "verdict_reason"),
                              "checked_on": checked_on, "promo_until": promo_until, "verdict": verdict}
    values = {k: v for k, v in values.items() if v is not None}
    if price is not None:
        values.update(price=price, currency=currency or "RUB")
    elif currency is not None:
        raise McpMemoryError(422, "bad_value", "currency goes only with price")
    res = _run(writes.add_link, user_id, item_id, values)
    return {"id": res["link"]["id"], "undo_id": res["write_id"], "_text": f"«{res['item_name']}»"}


_LINK_CLEARABLE = ("shop", "price", "checked_on", "promo_until", "verdict_reason")


def change_link(user_id: str, link_id: int, *, clear: Optional[List[str]] = None, **fields: Any) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for key, value in fields.items():
        if value is None:
            continue
        values[key] = line(value, key) if key in ("shop", "verdict_reason") else value
    for key in clear or []:
        if key not in _LINK_CLEARABLE:
            raise McpMemoryError(422, "bad_clear", f"{key} cannot be cleared")
        if key in values:
            raise McpMemoryError(422, "bad_clear", f"{key} is both set and cleared")
        values[key] = None
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field to set or to clear")
    res = _run(writes.change_link, user_id, link_id, values)
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": link_id, "undo_id": res["write_id"], "changed": sorted(values), "_text": f"«{res['item_name']}»: {words}"}


def _steps(steps: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if steps is None:
        return None
    clean = []
    for step in steps:
        words = line(step.get("text"), "step")
        if not words:
            raise McpMemoryError(422, "bad_step", "each step has text")
        clean.append({"text": words, **({"item_id": int(step["item_id"])} if step.get("item_id") else {})})
    if not clean:
        raise McpMemoryError(422, "bad_step", "a routine has at least one step")
    return clean


def _routine_values(fields: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for key in ("name", "periodicity", "notes", "condition"):
        if fields.get(key) is not None:
            values[key] = line(fields[key], key)
    for key in ("schedule_kind", "every_n_days"):
        if fields.get(key) is not None:
            values[key] = fields[key]
    if fields.get("steps") is not None:
        values["steps"] = _steps(fields["steps"])
    return values


def add_routine(user_id: str, **fields: Any) -> Dict[str, Any]:
    values = _routine_values(fields)
    if not values.get("name"):
        raise McpMemoryError(422, "bad_name", "name is empty")
    res = _run(writes.add_routine, user_id, values)
    return {"id": res["routine"]["id"], "undo_id": res["write_id"], "_text": f"«{res['routine']['name']}»"}


def change_routine(user_id: str, routine_id: int, *, clear: Optional[List[str]] = None, **fields: Any) -> Dict[str, Any]:
    values = _routine_values(fields)
    if "name" in values and not values["name"]:
        raise McpMemoryError(422, "bad_name", "name is empty")
    for key in clear or []:
        if key not in ("periodicity", "notes", "condition", "schedule_kind", "every_n_days"):
            raise McpMemoryError(422, "bad_clear", f"{key} cannot be cleared")
        if key in values:
            raise McpMemoryError(422, "bad_clear", f"{key} is both set and cleared")
        values[key] = None
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field to set or to clear")
    res = _run(writes.change_routine, user_id, routine_id, values)
    if res is None:
        raise McpMemoryError(404, "not_found", "routine not found")
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": routine_id, "undo_id": res["write_id"], "_text": f"«{res['routine']['name']}»: {words}"}


_GUIDE_CLEARABLE = ("tags", "category", "item_id", "routine_id")
_SERVICE_CLEARABLE = ("url", "address", "price_note", "valid_until", "notes")


def _cleared(values: Dict[str, Any], clear: Optional[List[str]], allowed: tuple) -> Dict[str, Any]:
    for key in clear or []:
        if key not in allowed:
            raise McpMemoryError(422, "bad_clear", f"{key} cannot be cleared")
        if key in values:
            raise McpMemoryError(422, "bad_clear", f"{key} is both set and cleared")
        values[key] = [] if key == "tags" else None
    if not values:
        raise McpMemoryError(422, "nothing_to_change", "give a field to set or to clear")
    return values


def _guide_values(fields: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for key in ("title", "category"):
        if fields.get(key) is not None:
            values[key] = line(fields[key], key)
    if fields.get("body_md") is not None:
        body = fields["body_md"].replace("\r\n", "\n").strip()
        # markdown keeps its line breaks and tabs; no other control characters and no < (no HTML in a guide)
        if _CTRL.search(body.replace("\n", "").replace("\t", "")) or "<" in body:
            raise McpMemoryError(422, "bad_text", "guide text without control characters and without <")
        if not body:
            raise McpMemoryError(422, "bad_text", "guide text is empty")
        values["body_md"] = body
    if fields.get("tags") is not None:
        values["tags"] = [t for t in (line(t, "tag") for t in fields["tags"]) if t]
    for key in ("item_id", "routine_id"):
        if fields.get(key) is not None:
            values[key] = int(fields[key])
    return values


def add_guide(user_id: str, **fields: Any) -> Dict[str, Any]:
    values = _guide_values(fields)
    if not values.get("title"):
        raise McpMemoryError(422, "bad_name", "title is empty")
    if not values.get("body_md"):
        raise McpMemoryError(422, "bad_text", "guide text is empty")
    res = _run(writes.add_guide, user_id, values)
    return {"id": res["guide"]["id"], "undo_id": res["write_id"], "_text": f"«{res['guide']['title']}»"}


def change_guide(user_id: str, guide_id: int, *, clear: Optional[List[str]] = None, **fields: Any) -> Dict[str, Any]:
    values = _guide_values(fields)
    if "title" in values and not values["title"]:
        raise McpMemoryError(422, "bad_name", "title is empty")
    values = _cleared(values, clear, _GUIDE_CLEARABLE)
    res = _run(writes.change_guide, user_id, guide_id, values)
    if res is None:
        raise McpMemoryError(404, "not_found", "guide not found")
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": guide_id, "undo_id": res["write_id"], "_text": f"«{res['guide']['title']}»: {words}"}


def _service_values(fields: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for key in ("name", "address", "price_note", "notes"):
        if fields.get(key) is not None:
            values[key] = line(fields[key], key)
    for key in ("kind", "status", "url", "valid_until"):
        if fields.get(key) is not None:
            values[key] = fields[key]
    return values


def add_service(user_id: str, **fields: Any) -> Dict[str, Any]:
    values = _service_values(fields)
    if not values.get("name"):
        raise McpMemoryError(422, "bad_name", "name is empty")
    res = _run(writes.add_service, user_id, values)
    return {"id": res["service"]["id"], "undo_id": res["write_id"], "_text": f"«{res['service']['name']}»"}


def change_service(user_id: str, service_id: int, *, clear: Optional[List[str]] = None, **fields: Any) -> Dict[str, Any]:
    values = _service_values(fields)
    if "name" in values and not values["name"]:
        raise McpMemoryError(422, "bad_name", "name is empty")
    values = _cleared(values, clear, _SERVICE_CLEARABLE)
    res = _run(writes.change_service, user_id, service_id, values)
    if res is None:
        raise McpMemoryError(404, "not_found", "service not found")
    words = ", ".join(_FIELD_WORDS.get(k, k) for k in values)
    return {"id": service_id, "undo_id": res["write_id"], "_text": f"«{res['service']['name']}»: {words}"}


def mark_bought(user_id: str, item_id: int, *, price: Optional[float] = None, currency: Optional[str] = None,
                purchased_on: Optional[date] = None, size: Optional[str] = None,
                color: Optional[str] = None, color_category: Optional[str] = None) -> Dict[str, Any]:
    values = _thing_values({"size": size, "color": color, "color_category": color_category})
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
                    note: Optional[str] = None, unit: Optional[str] = None) -> Dict[str, Any]:
    name = line(name, "name")
    if not name:
        raise McpMemoryError(422, "bad_name", "name is empty")
    try:
        res = writes.add_measurement(user_id, name, value, measured_on or repo.home_today(), line(note, "note"), unit)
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
