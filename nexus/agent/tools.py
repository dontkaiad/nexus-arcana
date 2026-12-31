"""The tools of the agent: short descriptions over the actions that already exist. No write lives here, and no list of
categories: code chooses the category of what is added.

`look*` are run while the agent thinks; the rest are what it would do, and end its turn. Strict schemas: every object is
closed; the limits a schema cannot state (lengths, how many) are checked by code.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from core import module_map
from core.config import EXPENSE_CATEGORIES, INCOME_CATEGORIES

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


def switched_on(kind: str) -> bool:
    return kind in {k.strip().lower() for k in os.environ.get("AGENT_KINDS", "").split(",")}


def all_tools() -> List[Dict[str, Any]]:
    item = {"type": "object", "additionalProperties": False, "required": ["name"],
            "properties": {"name": S, "quantity": {"type": "number"}, "group": S, "price": {"type": "number"}}}
    out = [
        _tool("look", "Открыть место из карты.", ["place"],
              place=_enum(p.code for p in module_map.places() if p.open), shelf=S, about=S, query=S),
        _tool("look_client", "Человек как клиент в Аркане: только если спрошено.", ["name"], name=S),
        _tool("add_task", "Сказано сделать, есть «надо» или срок. *_words — её слова о времени.", ["title"],
              title=S, when_words=S, remind_words=S),
        _tool("add_note", "Мысль, идея, вещь без «сделать»; to: arcana — магия, atelier — одежда, уход.", ["text", "to"],
              text=S, to=_enum(NOTE_TO)),
        _tool("add_to_list", "buy — купить; have — уже есть; checklist — чеклист или подзадачи, name — дело. group, price — её.",
              ["list", "items"],
              list=_enum(("buy", "have", "checklist")), items={"type": "array", "items": item}, name=S),
        _tool("remember", "Вкус, привычка, событие её, кота, человека: не заметка.", ["about", "fact"], about=S, fact=S),
        _tool("ask", "Один вопрос, 2–4 варианта.", ["question", "options"], question=S,
              options={"type": "array", "items": S}),
        _tool("answer", "Ответ по найденному.", ["text"], text=S),
        _tool("leave_to_old", "Деньги, изменить, написать людям, приветствие, спасибо, болтовня.", []),
    ]
    what = ([", ".join([] if switched_on("debts") else ["Долги, цели, подушка"]) or "Бюджет"]
            if switched_on("budget") else ["Долги, цели, подушка, лимиты, бюджет" if not switched_on("debts") else "Лимиты, бюджет"] if switched_on("money") else ["Деньги"]) + ([] if switched_on("changes") else ["изменить"]) + ([] if switched_on("memory") else ["память"])
    rest = []
    if switched_on("changes"):
        rest.append(_tool(
            "change", "Уже записанное: сделано, перенести, отменить, переименовать, метка, длительность, удалить. which, "
            "when_words, new_title (имя или длительность) — её слова.",
            ["what", "op", "which"], what=_enum(("task", "buy", "have", "note")),
            op=_enum(("done", "move", "cancel", "rename", "tag", "duration", "delete")), which=S, when_words=S, new_title=S,
            section=S, priority=S))
    if switched_on("memory"):
        rest.append(_tool("memory_change", "Факт из памяти: забыть или исправить. which — её слова о нём.", ["op", "which"],
                          op=_enum(("forget", "fix")), which=S, new_fact=S))
        rest.append(_tool("set_zone", "Она сказала, в каком городе или часовом поясе она теперь.", []))
    if switched_on("money"):
        rest.append(_tool(
            "money", "Трата или доход с суммой. what — на что её словами; сумму не называй.", ["type", "what"],
            type=_enum(("expense", "income")), what=S, category=_enum(dict.fromkeys(EXPENSE_CATEGORIES + INCOME_CATEGORIES))))
    if switched_on("debts"):
        rest.append(_tool(
            "ledger", "Долг, «мне должны», цель, подушка. name — имя или цель её словами; сумму не называй.",
            ["action", "name"], action=_enum(("debt_new", "debt_pay", "debt_close", "owed_new", "owed_return", "owed_close",
                                               "goal_new", "goal_save", "goal_done", "goal_drop", "cushion_add",
                                               "cushion_target")), name=S, deadline_words=S))
    if switched_on("budget"):
        rest.append(_tool(
            "plan", "Лимит категории, разовый расход, постоянный расход каждый месяц (fixed_set — добавить или изменить, "
            "fixed_off — убрать). name — на что её словами; сумму не называй.", ["action", "name"],
            action=_enum(("limit", "one_off", "fixed_set", "fixed_off")), name=S, category=_enum(EXPENSE_CATEGORIES)))
    if rest:
        out[-1] = _tool("leave_to_old", f"{', '.join(what)}, написать людям, приветствие, спасибо, болтовня.", [])
        out[-1:-1] = rest
    return out
