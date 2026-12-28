"""core/finance_ledger.py — debts, goals and the cushion as one set of actions over their repos, with the state before."""
from __future__ import annotations

from typing import List, Optional, Tuple

from core.repos import row_snapshot
from core.repos.pg_cushion_repo import _repo as cushion
from core.repos.pg_debts_repo import _repo as debts
from core.repos.pg_goals_repo import _repo as goals


def _money(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") + "₽"


async def names(user_id: str, table: str, kind: str) -> List[str]:
    if table == "goals":
        return [g.name for g in await goals.list_active(user_id)]
    return [d.name for d in await debts.list_active(user_id, kind)]


async def owed(user_id: str, kind: str, name: str) -> Optional[float]:
    return next((float(d.amount) for d in await debts.list_active(user_id, kind) if d.name == name), None)


def _repo(table: str):
    return goals if table == "goals" else debts


async def state(user_id: str, table: str) -> dict:
    return await _repo(table).state(user_id)


async def changed(user_id: str, table: str, before: dict) -> dict:
    return row_snapshot.differs(before, await state(user_id, table))


async def put_back(user_id: str, table: str, rows: dict) -> None:
    await _repo(table).put_back(user_id, rows)


async def write(user_id: str, action: str, kind: str, name: str, amount: float, deadline: str) -> Tuple[bool, str]:
    """→ (done, what to say about it)."""
    if action in ("debt_new", "owed_new"):
        await debts.upsert(user_id, name, kind, amount=amount, deadline=deadline or None)
        return True, ("долг " if kind == "i_owe" else "мне должны ") + _money(amount) + (f" до {deadline}" if deadline else "")
    if action in ("debt_pay", "owed_return"):
        got = await debts.reduce_amount(user_id, kind, name, amount)
        if got is None:
            return False, ""
        left, _closed, over = got
        line = f"{_money(amount)} по долгу, " + (f"осталось {_money(left)}" if left else "долг закрыт")
        return True, line + (f", сверх долга {_money(over)}" if over else "")
    if action in ("debt_close", "owed_close"):
        return await debts.deactivate(user_id, kind, name), "долг закрыт"
    if action == "goal_new":
        await goals.upsert(user_id, name, target=amount)
        return True, f"цель {_money(amount)}"
    if action == "goal_save":
        saved = await goals.add_saved(user_id, name, amount)
        return saved is not None, f"отложено {_money(amount)}, всего {_money(saved or 0)}"
    done = action == "goal_done"
    return await goals.set_status(user_id, name, "achieved" if done else "dropped"), \
        "цель достигнута" if done else "цель убрана"


async def cushion_add(user_id: str, amount: float, note: str = "") -> float:
    return await cushion.add_to_balance(user_id, amount, source="manual", note=note)


async def cushion_target(user_id: str, target: Optional[float]) -> Optional[float]:
    """Sets the target and returns the one before."""
    had = await cushion.get(user_id)
    await cushion.set_target(user_id, target)
    return float(had.target) if had and had.target is not None else None
