"""core/assistant_words.py — the plain words of the feed «Что меняли помощники» (#495)."""
from __future__ import annotations

from typing import Any

ATELIER_ACTIONS = {
    "wishlist_add": "Добавил в вишлист", "item_add": "Добавил вещь", "item_edit": "Изменил вещь",
    "item_state": "Переместил вещь", "item_bought": "Отметил покупку", "condition_set": "Изменил состояние вещи",
    "target_add": "Добавил пункт плана", "target_change": "Изменил пункт плана", "target_count": "Засчитал вещь в план",
    "target_uncount": "Убрал вещь из плана", "look_add": "Собрал образ", "look_change": "Изменил образ",
    "wear_add": "Отметил «Надела»", "link_add": "Добавил ссылку", "link_change": "Изменил ссылку",
    "routine_add": "Добавил уход", "routine_change": "Изменил уход", "guide_add": "Добавил гайд",
    "guide_change": "Изменил гайд", "service_add": "Добавил мастера", "service_change": "Изменил мастера",
    "profile_change": "Изменил профиль стиля", "measurement_add": "Записал мерку",
}
FIELDS = {
    "name": "название", "title": "название", "type": "вид", "kind": "вид", "brand": "бренд", "color": "оттенок",
    "color_category": "цвет", "size": "размер", "material": "материал", "seasons": "сезоны", "places": "где носить",
    "notes": "заметки", "note": "заметка", "priority": "приоритет", "scenario": "сценарий", "weather": "погода",
    "entries": "состав", "state": "где лежит", "availability": "наличие", "condition": "состояние", "role": "роль",
    "composition": "состав", "volume": "объём", "opened_on": "вскрыто", "expires_on": "годен до", "areas": "область",
    "usage_frequency": "частота", "purchased_on": "дата покупки", "purchase_price": "цена покупки", "currency": "валюта",
    "shop": "магазин", "url": "адрес", "price": "цена", "checked_on": "дата цены", "promo_until": "акция до",
    "verdict": "вердикт", "verdict_reason": "почему", "steps": "шаги", "body_md": "текст", "tags": "теги",
    "category": "раздел", "spec": "что именно", "target_qty": "сколько нужно", "qty": "количество", "value": "значение",
    "content": "текст", "status": "статус", "address": "адрес", "sale_price": "цена продажи", "sale_where": "где продаю",
    "care_notes": "уход", "usage_notes": "как пользоваться", "wear_notes": "как носить", "why_this": "почему она",
    "replace_when": "когда заменить", "uses_per_pack": "хватает на", "manual": "добавлено вручную",
    "excluded": "убрано из плана", "position": "порядок", "attrs": "настройки",
}
VALUES = {"owned": "есть", "wishlist": "вишлист", "archived": "архив", "rejected": "отказалась", "in_stock": "есть",
          "running_low": "заканчивается", "out": "закончилось", "in_use": "носится", "repair": "в починке",
          "discard": "на выброс", "keepsake": "память", "selling": "продаю"}
SECTIONS = {"color_type": "цветотип", "figure": "фигура", "wear_rules": "правила", "palette": "палитра", "likes": "нравится",
            "dislikes": "не нравится"}


def value(v: Any) -> str:
    """One old or new value as a short line; an empty string for a structure the screen cannot say."""
    if v is None or v == "" or v == []:
        return "пусто"
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, list):
        parts = [p if isinstance(p, str) else (p or {}).get("free_text") or "вещь" for p in v]
        return ", ".join(parts)[:300]
    if isinstance(v, dict):
        return ""
    return VALUES.get(str(v), str(v))[:300]
