"""The tools of the agent: short descriptions over the actions that already exist. No write lives here, and no list of
categories: code chooses the category of what is added.

`look*` are run while the agent thinks; the rest are what it would do, and end its turn. Strict schemas: every object is
closed; the limits a schema cannot state (lengths, how many) are checked by code.
"""
from __future__ import annotations

import os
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


def changes_on() -> bool:
    return "changes" in {k.strip().lower() for k in os.environ.get("AGENT_KINDS", "").split(",")}


def all_tools() -> List[Dict[str, Any]]:
    item = {"type": "object", "additionalProperties": False, "required": ["name"],
            "properties": {"name": S, "quantity": {"type": "number"}}}
    out = [
        _tool("look", "Открыть место из карты.", ["place"],
              place=_enum(p.code for p in module_map.places() if p.open), shelf=S, about=S, query=S),
        _tool("look_client", "Человек как клиент в Аркане: только если спрошено.", ["name"], name=S),
        _tool("add_task", "Сказано сделать, есть «надо» или срок. *_words — её слова о времени.", ["title"],
              title=S, when_words=S, remind_words=S),
        _tool("add_note", "Мысль, идея, вещь без «сделать»; to: arcana — магия, atelier — одежда, уход.", ["text", "to"],
              text=S, to=_enum(NOTE_TO)),
        _tool("add_to_list", "buy — сказано купить; have — уже есть.", ["list", "items"],
              list=_enum(("buy", "have")), items={"type": "array", "items": item}),
        _tool("remember", "Вкус, привычка, событие её, кота, человека: не заметка.", ["about", "fact"], about=S, fact=S),
        _tool("ask", "Один вопрос, 2–4 варианта.", ["question", "options"], question=S,
              options={"type": "array", "items": S}),
        _tool("answer", "Ответ по найденному.", ["text"], text=S),
        _tool("leave_to_old", "Деньги, изменить, написать людям, приветствие, спасибо, болтовня.", []),
    ]
    if changes_on():
        out[-1] = _tool("leave_to_old", "Деньги, память, написать людям, приветствие, спасибо, болтовня.", [])
        out.insert(-1, _tool(
            "change", "Уже записанное: сделано, перенести, отменить, переименовать, метка, удалить. which и when_words — её слова.",
            ["what", "op", "which"], what=_enum(("task", "buy", "have", "note")),
            op=_enum(("done", "move", "cancel", "rename", "tag", "delete")), which=S, when_words=S, new_title=S,
            category=S, priority=S))
    return out
