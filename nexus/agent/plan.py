"""A limit of a category and a one-off spending by the agent. The sum is read by code; an unknown category is asked."""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Any, Dict

from core import budget_lines
from core.budget import display_limit_name
from core.config import EXPENSE_CATEGORIES
from nexus.agent import money
from nexus.agent.changes import NO, Outcome, _esc, _keep
from nexus.handlers.finance import _cat_link


def category_of(word: str) -> str:
    """«кафе», «привычки» → the category of the closed list; '' when her word names none or more than one."""
    known = display_limit_name(word.strip())
    if known in EXPENSE_CATEGORIES:
        return known
    stem = word.strip().casefold()[:4]
    hits = [c for c in EXPENSE_CATEGORIES if len(stem) > 2 and stem in c.casefold()]
    return hits[0] if len(hits) == 1 else ""


async def apply(ctx, msg, args: Dict[str, Any]) -> Outcome:
    action = str(args.get("action"))
    name = " ".join(str(args.get("name") or "").split())[:100]
    found = money.sums(ctx.heard) or money.sums(ctx.text)
    zone = timezone(timedelta(hours=ctx.tz_offset))
    todo = {"what": "plan", "op": action, "name": name, "category": category_of(name) or str(args.get("category") or ""),
            "date": ctx.spoken_at.astimezone(zone).date().isoformat() if ctx.spoken_at else None}
    if not found:
        return Outcome(question="Какая сумма? Ответь числом.", choices={NO: None})
    if len(found) > 1:
        return Outcome(question="Тут не одна сумма. Какую взять?",
                       choices={**{f"Только {money.shown(v)}": {**todo, "amount": v} for v in found[:3]}, NO: None})
    return await run(ctx, msg, {**todo, "amount": found[0]})


async def run(ctx, msg, todo: Dict[str, Any]) -> Outcome:
    amount, category = float(todo["amount"]), todo["category"]
    if category not in EXPENSE_CATEGORIES:
        return Outcome(question=f"Какая категория у «{todo['name']}»?",
                       choices={**{c: {**todo, "category": c} for c in money.ASKED["expense"][:3]}, NO: None})
    if todo["op"] == "one_off":                 # an ordinary expense with no remarks under it, as the old command
        return await money.run(ctx, msg, {"op": "expense", "amount": amount, "title": todo["name"] or "разовый расход",
                                          "category": category, "source": "💳 Карта", "quiet": True,
                                          "date": todo.get("date")})
    before = await budget_lines.state(ctx.user_id)
    saved = await budget_lines.save_from_fact(ctx.user_id, f"лимит_{_cat_link(category)}",
                                              f"лимит: {category} — {int(amount)}₽/мес [ручной]")
    if saved is None:
        return Outcome(f"Не записал лимит: {_esc(category)}.", failed=True)
    await _keep(ctx, {"what": "plan", "op": "limit", "id": "",
                      "changed": await budget_lines.changed(ctx.user_id, before)},
                f"лимит {category} — {money.shown(amount)}₽")
    return Outcome(f"<b>{_esc(category)}</b>\nлимит {money.shown(amount)}₽ в месяц")


async def take_back(user_id: str, data: dict) -> bool:
    await budget_lines.put_back(user_id, data["changed"])
    return True
