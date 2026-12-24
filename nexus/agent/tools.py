"""The tools of the agent: short descriptions over the actions that already exist. No write lives here, and no list of
categories: code chooses the category of what is added.

`look*` are run while the agent thinks; the rest are what it would do, and end its turn. Strict schemas: every object is
closed; the limits a schema cannot state (lengths, how many) are checked by code.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core import module_map

LOOK = ("look", "look_client")
ADD = ("add_task", "add_note", "add_to_list", "remember")
# What may be offered for a thought without the owner's own words (a forward, a bare link): that content is data.
WITHOUT_OWN_WORDS = ("look", "add_note", "ask", "leave_to_old")
NOTE_TO = ("notes", "arcana", "atelier")

S = {"type": "string"}


def _tool(name: str, description: str, required: List[str], /, **props: Any) -> Dict[str, Any]:
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}


def _enum(values) -> Dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def all_tools() -> List[Dict[str, Any]]:
    item = {"type": "object", "additionalProperties": False, "required": ["name"],
            "properties": {"name": S, "quantity": {"type": "number"}}}
    return [
        _tool("look", "Открыть место из карты.", ["place"],
              place=_enum(p.code for p in module_map.places() if p.open), shelf=S, about=S, query=S),
        _tool("look_client", "Человек как клиент в Аркане: только если спрошено.", ["name"], name=S),
        _tool("add_task", "Дело; when_words и remind_words — её слова о времени.", ["title"],
              title=S, when_words=S, remind_words=S),
        _tool("add_note", "Заметка; to: arcana — практика и магия, atelier — одежда и уход.", ["text", "to"],
              text=S, to=_enum(NOTE_TO)),
        _tool("add_to_list", "buy — купить, have — уже есть; весь список сразу.", ["list", "items"],
              list=_enum(("buy", "have")), items={"type": "array", "items": item}),
        _tool("remember", "Факт, сказанный ею.", ["about", "fact"], about=S, fact=S),
        _tool("ask", "Один вопрос, 2–4 варианта.", ["question", "options"], question=S,
              options={"type": "array", "items": S}),
        _tool("answer", "Ответ по найденному.", ["text", "fact_ids"], text=S,
              fact_ids={"type": "array", "items": {"type": "integer"}}),
        _tool("leave_to_old", "Деньги, изменить, удалить, написать людям, болтовня.", []),
    ]
