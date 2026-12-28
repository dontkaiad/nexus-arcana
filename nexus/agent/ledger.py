"""Debts, goals and the cushion by the agent. The sum is read by code (nexus/agent/money), whose debt or goal is meant is
found by code, closing and dropping are asked about, and «Вернуть» gives the rows back as they were."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from core import finance_ledger as books
from nexus.agent.changes import NO, YES, Outcome, _esc, _keep
from nexus.agent.money import shown, sums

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


def _same(said: str, name: str) -> bool:
    a, b = _stem(said).split(), _stem(name).split()
    return bool(a) and all(any(x == y for y in b) for x in a)


async def apply(ctx, msg, args: Dict[str, Any]) -> Outcome:
    action = str(args.get("action"))
    table, kind = ACTIONS[action]
    name = " ".join(str(args.get("name") or "").split())[:100]
    todo = {"what": "ledger", "op": action, "name": name, "deadline": str(args.get("deadline_words") or "")}
    if action not in NO_SUM:
        found = sums(ctx.heard) or sums(ctx.text)
        if not found:
            return Outcome(question="Какая сумма? Ответь числом.", choices={NO: None})
        if len(found) > 1:
            return Outcome(question="Тут не одна сумма. Какую записать?",
                           choices={**{f"Только {shown(v)}": {**todo, "amount": v} for v in found[:3]}, NO: None})
        todo["amount"] = found[0]
    if table == "cushion":
        return await run(ctx, msg, todo)
    if not name:
        return Outcome("Не понял, о ком или о чём это. Ничего не записал.", failed=True)
    names = await books.names(ctx.user_id, table, kind)
    hits = [n for n in names if _same(name, n)]
    if action in NEW:
        hits = hits[:1] or [name]                       # the same name again is a correction of that row, as before
    if not hits:
        return Outcome(f"Не нашёл: {_esc(name)}. Ничего не записал.", failed=True)
    if len(hits) > 1:
        return Outcome(question="Что именно?", choices={**{h[:40]: {**todo, "name": h} for h in hits[:3]}, NO: None})
    return await run(ctx, msg, {**todo, "name": hits[0]})


async def run(ctx, msg, todo: Dict[str, Any], *, sure: bool = False) -> Outcome:
    action, name, amount = todo["op"], todo["name"], float(todo.get("amount") or 0)
    table, kind = ACTIONS[action]
    if table == "cushion":
        return await _cushion(ctx, action, amount)
    left = await books.owed(ctx.user_id, kind, name) if action in ("debt_pay", "owed_return") else None
    closes = action in ASKED_FIRST or (left is not None and amount >= left)
    if closes and not sure:
        said = f"Убрать цель «{name}»?" if action == "goal_drop" else f"Закрыть долг «{name}»?"
        return Outcome(question=said, choices={YES: {**todo, "sure": True}, NO: None})
    before = await books.state(ctx.user_id, table)
    ok, line = await books.write(ctx.user_id, action, kind, name, amount, todo.get("deadline") or "")
    if not ok:
        return Outcome(f"Не нашёл: {_esc(name)}. Ничего не записал.", failed=True)
    changed = await books.changed(ctx.user_id, table, before)
    await _keep(ctx, {"what": "ledger", "op": action, "id": "", "table": table, "changed": changed},
                f"«{name}» — {line}")
    return Outcome(f"<b>{_esc(name)}</b>\n{_esc(line)}")


async def _cushion(ctx, action: str, amount: float) -> Outcome:
    if action == "cushion_add":
        balance = await books.cushion_add(ctx.user_id, amount)
        data, line = {"amount": amount}, f"+{shown(amount)}₽, теперь {shown(balance)}₽"
    else:
        data = {"target": await books.cushion_target(ctx.user_id, amount)}
        line = f"цель {shown(amount)}₽"
    await _keep(ctx, {"what": "ledger", "op": action, "id": "", **data}, f"подушка — {line}")
    return Outcome(f"<b>Подушка</b>\n{line}")


async def take_back(user_id: str, data: dict) -> bool:
    if data["op"] == "cushion_add":
        await books.cushion_add(user_id, -data["amount"], note="возврат")
    elif data["op"] == "cushion_target":
        await books.cushion_target(user_id, data["target"])
    else:
        await books.put_back(user_id, data["table"], data["changed"])
    return True
