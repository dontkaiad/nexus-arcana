"""A limit of a category, a one-off spending and the fixed lines of the budget by the agent. The sum is read by code; an
unknown category is asked. A fixed line is never written as a spending."""
from __future__ import annotations

import re
from datetime import timedelta, timezone
from typing import Any, Dict, List

from core import budget_lines
from core.budget import LIMIT_DISPLAY, display_limit_name
from core.config import EXPENSE_CATEGORIES
from core.repos import row_snapshot
from core.ru_morph import strip_case_ending
from nexus.agent import money
from nexus.agent.act import Stays
from nexus.agent.changes import NO, Outcome, _esc, _keep
from nexus.handlers.finance import _cat_link


_FILLER = {"на", "в", "и", "по", "мой", "мои", "траты", "трат", "расходы", "расход", "расходов", "месяц"}


def category_of(words: str) -> str:
    """«кафе», «привычки» → the category of the closed list, «импульсивные траты» → her own limit line beside the list.
    '' when any of her words is left unexplained or they name more than one. For a limit only."""
    hits = set()
    for word in re.findall(r"[a-zа-яё]+", words.casefold()):
        if word in _FILLER:
            continue
        known = display_limit_name(word)
        if known in EXPENSE_CATEGORIES or known in LIMIT_DISPLAY.values():
            hits.add(known)
            continue
        found = [c for c in EXPENSE_CATEGORIES
                 if strip_case_ending(word) in {strip_case_ending(w) for w in re.findall(r"[а-яё]+", c.casefold())}]
        if len(found) != 1:
            return ""
        hits.add(found[0])
    return hits.pop() if len(hits) == 1 else ""


def _todo(ctx, args: Dict[str, Any]) -> dict:
    name = " ".join(str(args.get("name") or "").split())[:100]
    zone = timezone(timedelta(hours=ctx.tz_offset))
    op, guess = str(args.get("action")), str(args.get("category") or "")
    todo = {"what": "plan", "op": op, "name": name, "category": guess,
            "date": ctx.spoken_at.astimezone(zone).date().isoformat() if ctx.spoken_at else None}
    if op.startswith("fixed"):
        todo["guess"] = guess
    if op == "limit":          # a limit goes only where her words lead; the model's guess is a button, not a write
        said = f"{ctx.text} {ctx.heard}".casefold()
        hers = all(w[:max(3, len(w) - 2)] in said for w in re.findall(r"[a-zа-яё]{3,}", name.casefold()))
        todo["category"], todo["guess"] = category_of(name) if hers else "", guess
    return todo


async def apply(ctx, msg, calls: List[Dict[str, Any]]) -> Outcome:
    """One record per thought: with two sums each button keeps the name standing beside its sum."""
    text = ctx.heard if money.sums(ctx.heard) else ctx.text
    amounts = money.found(text)
    if calls[0].get("action") == "fixed_off":
        return await run(ctx, msg, _todo(ctx, calls[0]))
    if not amounts:
        return Outcome(question="Какая сумма? Ответь числом.", choices={NO: None})
    named = [{**c, "what": c.get("name") or ""} for c in calls]
    spoken = text if text == ctx.text else f"{ctx.text}\n{ctx.heard}"         # «какая сумма?» is answered with the sum alone
    if len(amounts) > 1:
        choices = {}
        for at, (value, _place) in enumerate(amounts[:3]):
            one = _as_fixed(_todo(ctx, money._call_of(named, text, amounts, at)), spoken, value)
            choices[f"{one['name'][:20]} {money.shown(value)}"] = {**one, "amount": value}
        return Outcome(question="Тут не одна сумма. Какую взять? Остальное пришли отдельно.",
                       choices={**choices, NO: None})
    one = _as_fixed(_todo(ctx, money._call_of(named, text, amounts, 0)), spoken, amounts[0][0])
    return await run(ctx, msg, {**one, "amount": amounts[0][0]})


def _as_fixed(todo: dict, text: str, amount: float) -> dict:
    """A «one-off» for words about a fixed line is the fixed line, whatever the model picked."""
    if todo["op"] == "one_off" and budget_lines.fixed_part(text, amount, todo["name"]):
        return {**todo, "op": "fixed_set"}
    return todo


def _stems(words: str) -> set:
    return {strip_case_ending(w) for w in re.findall(r"[a-zа-яё]{2,}", words.casefold()) if w not in _FILLER}


def _choices(lines, todo: dict) -> Dict[str, dict]:
    """A button per line, told apart by its category when two look alike."""
    out: Dict[str, dict] = {}
    for ln in lines:
        label = f"{ln.name[:24]} {money.shown(ln.amount)}"
        if sum(f"{o.name[:24]} {money.shown(o.amount)}" == label for o in lines) > 1:
            label = f"{ln.name[:16]} · {_cat_link(ln.category or 'без категории')[:12]} {money.shown(ln.amount)}"
        while label in out:
            label += " ·"
        out[label] = {**todo, "slug": ln.slug}
    return out


async def _fixed(ctx, todo: Dict[str, Any]) -> Outcome:
    """Add, change or remove one fixed line. Her words find the line; the model's category only offers one as a button."""
    op, name = todo["op"], todo["name"]
    have = await budget_lines.lines(ctx.user_id, "fixed")
    said = _stems(name)
    if todo.get("slug"):                                                    # a button under the question named it
        found = [ln for ln in have if ln.slug == todo["slug"]]
    else:               # without a question only the line of exactly this name: «подписки» is not «интернет» in them
        found = [ln for ln in have if said and said == _stems(ln.name)]
    line = found[0] if len(found) == 1 and not todo.get("new") else None
    if line is None and not todo.get("new"):
        near = found or [ln for ln in have if said and said <= _stems(f"{ln.name} {ln.category}")
                         or todo.get("guess") and todo["guess"] in (ln.name, ln.category)]
        if op == "fixed_off" or near:                                       # nothing near: a new line, no question
            near = near or have
            if not near:
                return Outcome(f"Постоянных расходов нет, убирать нечего: {_esc(name)}.", failed=True)
            choices = _choices(near[:8], todo)
            if op == "fixed_set":
                choices["Новая строка"] = {**todo, "new": True}
            return Outcome(question=f"Какая постоянная строка — «{name}»?", choices={**choices, NO: None})
    before = await budget_lines.state(ctx.user_id)
    if op == "fixed_off":
        await budget_lines.switch_off(ctx.user_id, line)
        said_line = f"<b>{_esc(line.name)}</b>\nубрал из постоянных, было {money.shown(line.amount)}₽ в месяц"
        label = f"постоянный расход {line.name} убран"
    else:
        amount = float(todo["amount"])
        title = line.name if line else name or "постоянный расход"
        category = line.category if line else category_of(name) or todo.get("guess", "")
        slug = line.slug if line else budget_lines.slug_for("fixed", title, category)
        while not line and any(ln.slug == slug for ln in have):              # a new line never writes over another
            slug += "_2"
        await budget_lines.save(ctx.user_id, "fixed", title, amount, category=category,
                                manual=line.manual if line else False, slug=slug)
        was = f", было {money.shown(line.amount)}₽" if line else ""
        said_line = f"<b>{_esc(title)}</b>\nпостоянный расход {money.shown(amount)}₽ в месяц{was}"
        label = f"постоянный расход {title} — {money.shown(amount)}₽"
    after = await budget_lines.state(ctx.user_id)
    changed = row_snapshot.differs(before, after)
    await _keep(ctx, {"what": "plan", "op": op, "id": "", "changed": changed,
                      "now": {i: after[i] for i in changed}}, label)
    return Outcome(said_line)


async def run(ctx, msg, todo: Dict[str, Any]) -> Outcome:
    if todo["op"] in ("fixed_set", "fixed_off"):
        return await _fixed(ctx, todo)
    amount, category = float(todo["amount"]), todo["category"]
    if category not in EXPENSE_CATEGORIES and not (todo["op"] == "limit" and category in LIMIT_DISPLAY.values()):
        offered = [c for c in (todo.get("guess"), *money.ASKED["expense"]) if c in EXPENSE_CATEGORIES]
        return Outcome(question=f"Какая категория у «{todo['name']}»?",
                       choices={**{c: {**todo, "category": c} for c in list(dict.fromkeys(offered))[:3]}, NO: None})
    if todo["op"] == "one_off":                 # an ordinary expense with no remarks under it, as the old command
        return await money.run(ctx, msg, {"op": "expense", "amount": amount, "title": todo["name"] or "разовый расход",
                                          "category": category, "source": "💳 Карта", "quiet": True,
                                          "date": todo.get("date")})
    before = await budget_lines.state(ctx.user_id)
    saved = await budget_lines.save_from_fact(ctx.user_id, f"лимит_{_cat_link(category)}",
                                              f"лимит: {category} — {int(amount)}₽/мес [ручной]")
    if saved is None:
        return Outcome(f"Не записал лимит: {_esc(category)}.", failed=True)
    after = await budget_lines.state(ctx.user_id)
    changed = row_snapshot.differs(before, after)
    await _keep(ctx, {"what": "plan", "op": "limit", "id": "", "changed": changed,
                      "now": {i: after[i] for i in changed}},
                f"лимит {category} — {money.shown(amount)}₽")
    return Outcome(f"<b>{_esc(category)}</b>\nлимит {money.shown(amount)}₽ в месяц")


async def take_back(user_id: str, data: dict) -> bool:
    current = await budget_lines.state(user_id)
    if any(current.get(i) != row for i, row in data["now"].items()):
        raise Stays("ты уже меняла сама")
    await budget_lines.put_back(user_id, data["changed"])
    return True
