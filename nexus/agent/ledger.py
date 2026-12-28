"""Debts, goals and the cushion by the agent. The sum is read by code (nexus/agent/money), whose debt or goal is meant is
found by code, closing and dropping are asked about, and «Вернуть» gives the rows back as they were."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from core import finance_ledger as books
from core.finance_ledger import name_key as _key
from core.repos import row_snapshot
from core.ru_morph import normalize_phrase
from nexus.agent.act import Stays
from nexus.agent.changes import NO, YES, Outcome, _esc, _keep
from nexus.agent.money import _call_of, found, shown, sums

# action → (table, kind of a debt, what it needs)
ACTIONS = {
    "debt_new": ("debts", "i_owe"), "debt_pay": ("debts", "i_owe"), "debt_close": ("debts", "i_owe"),
    "owed_new": ("debts", "they_owe"), "owed_return": ("debts", "they_owe"), "owed_close": ("debts", "they_owe"),
    "goal_new": ("goals", ""), "goal_save": ("goals", ""), "goal_done": ("goals", ""), "goal_drop": ("goals", ""),
    "cushion_add": ("cushion", ""), "cushion_target": ("cushion", ""),
}
NEW = ("debt_new", "owed_new", "goal_new")
NO_SUM = ("debt_close", "owed_close", "goal_done", "goal_drop")
ASKED_FIRST = ("debt_close", "owed_close", "goal_drop")


def _stem(name: str) -> str:
    """«Ане», «Аня» and «Аню» are one name: the last vowels are the case."""
    words = re.findall(r"[a-zа-я0-9]+", str(name).casefold().replace("ё", "е"))
    return " ".join(re.sub(r"[аеиоуыэюяйь]+$", "", w) or w for w in words)


def _matches(said: str, names: List[str], action: str) -> List[str]:
    """The exact name first. A new debt or goal takes over a row only by the exact name; a payment also by its cases."""
    exact = [n for n in names if _key(n) == _key(said)]
    if action in NEW:
        return exact[:1] or [said]
    words = _stem(said).split()
    return exact or [n for n in names if words and all(w in _stem(n).split() for w in words)]


# words that may follow a name without making it another name
_AFTER_NAME = {"долг", "долга", "долгу", "долгов", "за", "по", "из", "еще", "сегодня", "вчера", "руб", "рублей", "р", "и", "а"}


async def _sure(ctx, said: str, names: List[str]) -> str:
    """The row this very payment names without a doubt: she said `said` herself, and it is the name as written or a known
    alias of the person. Another name standing elsewhere in the message never counts."""
    words = f" {_key(ctx.text + ' ' + ctx.heard)} "
    if f" {_key(said)} " not in words:
        return ""
    for text in (ctx.text, ctx.heard):                 # «мария петрова» is not «Мария»: a word glued to the name asks
        follow = re.search(rf"(?<![а-яё]){re.escape(_key(said))}[ \u00a0]+([а-я]+)", text.casefold().replace("ё", "е"))
        if follow and follow.group(1) not in _AFTER_NAME:
            return ""
    exact = [n for n in names if _key(n) == _key(said)]
    if exact:
        return exact[0]
    persons = await books.named_persons(ctx.user_id, said, names)
    return persons[0] if len(persons) == 1 else ""


async def _whose(ctx, todo: Dict[str, Any], names: List[str]):
    """Money moves on a name only when she said it: a similar one is asked about. → the name, or the question."""
    action, said = todo["op"], todo["name"]
    sure = await _sure(ctx, said, names)
    if sure:
        return sure
    merged = normalize_phrase(said.casefold())                  # what the repo would take for the same row
    same = [n for n in names if normalize_phrase(n.casefold()) == merged]
    if action in NEW:
        near = [n for n in names if _stem(n) == _stem(said)]
    else:
        near = _matches(said, names, action)
    hits = list(dict.fromkeys(same + near))
    if not hits:
        return said if action in NEW else Outcome(f"Не нашёл: {_esc(said)}. Ничего не записал.", failed=True)
    yes = {**todo, "named": True}
    choices = {f"Да, {h}"[:40]: {**yes, "name": h} for h in hits[:3]}
    if action in NEW and not same:
        choices[f"Новый: {said}"[:40]] = yes
    question = f"Это про «{hits[0]}»?" if len(hits) == 1 else "Про кого это?"
    return Outcome(question=question, choices={**choices, NO: None})


def _todo(ctx, args: Dict[str, Any]) -> dict:
    return {"what": "ledger", "op": str(args.get("action")), "name": " ".join(str(args.get("name") or "").split())[:100],
            "deadline": str(args.get("deadline_words") or "")}


async def apply(ctx, msg, calls: List[Dict[str, Any]]) -> Outcome:
    """One record per thought: with two sums each button keeps the name standing beside its sum."""
    text = ctx.heard if sums(ctx.heard) else ctx.text
    amounts = found(text)
    named = [{**c, "what": c.get("name") or ""} for c in calls]
    first = _call_of(named, text, amounts, 0) if amounts else calls[0]
    todo = _todo(ctx, first)
    if todo["op"] not in NO_SUM:
        if not amounts:
            return Outcome(question="Какая сумма? Ответь числом.", choices={NO: None})
        if len(amounts) > 1:
            choices = {}
            for at, (value, _place) in enumerate(amounts[:3]):
                one = _todo(ctx, _call_of(named, text, amounts, at))
                choices[f"{one['name'][:20] or 'Подушка'} {shown(value)}"] = {**one, "amount": value}
            return Outcome(question="Тут не одна сумма. Какую записать? Остальное пришли отдельно.",
                           choices={**choices, NO: None})
        todo["amount"] = amounts[0][0]
    return await ledger_run(ctx, msg, todo)


async def ledger_run(ctx, msg, todo: Dict[str, Any], *, sure: bool = False) -> Outcome:
    action, amount = todo["op"], float(todo.get("amount") or 0)
    table, kind = ACTIONS[action]
    if table == "cushion":
        return await _cushion(ctx, action, amount)
    if not todo["name"]:
        return Outcome("Не понял, о ком или о чём это. Ничего не записал.", failed=True)
    names = await books.names(ctx.user_id, table, kind)
    if table == "debts" and not todo.get("named"):
        whose = await _whose(ctx, todo, names)
        if isinstance(whose, Outcome):
            return whose
        todo = {**todo, "name": whose, "named": True}
    hits = [todo["name"]] if todo.get("named") else _matches(todo["name"], names, action)
    if not hits:
        return Outcome(f"Не нашёл: {_esc(todo['name'])}. Ничего не записал.", failed=True)
    if len(hits) > 1:
        return Outcome(question="Что именно?", choices={**{h[:40]: {**todo, "name": h} for h in hits[:3]}, NO: None})
    name = hits[0]
    left = await books.owed(ctx.user_id, kind, name) if action in ("debt_pay", "owed_return") else None
    closes = action in ASKED_FIRST or (left is not None and amount >= left)
    if closes and not sure:
        said = f"Убрать цель «{name}»?" if action == "goal_drop" else f"Закрыть долг «{name}»?"
        return Outcome(question=said, choices={YES: {**todo, "name": name, "sure": True}, NO: None})
    before = await books.state(ctx.user_id, table)
    ok, line = await books.ledger_write(ctx.user_id, action, kind, name, amount, todo.get("deadline") or "")
    if not ok:
        return Outcome(f"Не нашёл: {_esc(name)}. Ничего не записал.", failed=True)
    after = await books.state(ctx.user_id, table)
    changed = row_snapshot.differs(before, after)
    await _keep(ctx, {"what": "ledger", "op": action, "id": "", "table": table, "changed": changed,
                      "now": {i: after[i] for i in changed}}, f"«{name}» — {line}")
    return Outcome(f"<b>{_esc(name)}</b>\n{_esc(line)}")


async def _cushion(ctx, action: str, amount: float) -> Outcome:
    if action == "cushion_add":
        balance = await books.ledger_cushion_add(ctx.user_id, amount)
        data, line = {"amount": amount}, f"+{shown(amount)}₽, теперь {shown(balance)}₽"
    else:
        data = {"target": await books.ledger_cushion_target(ctx.user_id, amount), "now": amount}
        line = f"цель {shown(amount)}₽"
    await _keep(ctx, {"what": "ledger", "op": action, "id": "", **data}, f"подушка — {line}")
    return Outcome(f"<b>Подушка</b>\n{line}")


async def ledger_take_back(user_id: str, data: dict) -> bool:
    """A row changed after this record is left as it is: putting the old one back would erase the later change."""
    if data["op"] == "cushion_add":
        await books.ledger_cushion_add(user_id, -data["amount"], note="возврат")
        return True
    if data["op"] == "cushion_target":
        if await books.cushion_goal(user_id) != data["now"]:
            raise Stays("ты уже меняла сама")
        await books.ledger_cushion_target(user_id, data["target"])
        return True
    current = await books.state(user_id, data["table"])
    if any(current.get(i) != row for i, row in data["now"].items()):
        raise Stays("ты уже меняла сама")
    await books.put_back(user_id, data["table"], data["changed"])
    return True
