"""core/finance_ledger.py — debts, goals and the cushion as one set of actions over their repos, with the state before."""
from __future__ import annotations

import asyncio
import re

from typing import List, Optional, Tuple

from core.repos import pg_people_repo

from core.repos.pg_cushion_repo import _repo as _cushion_repo
from core.repos.pg_debts_repo import _repo as _debt_repo
from core.repos.pg_goals_repo import _repo as _goals_repo


def _money(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") + "₽"


async def names(user_id: str, table: str, kind: str) -> List[str]:
    if table == "goals":
        return [g.name for g in await _goals_repo.list_active(user_id)]
    return [d.name for d in await _debt_repo.list_active(user_id, kind)]


async def owed(user_id: str, kind: str, name: str) -> Optional[float]:
    return next((float(d.amount) for d in await _debt_repo.list_active(user_id, kind) if d.name == name), None)


def _repo(table: str):
    return _goals_repo if table == "goals" else _debt_repo


async def state(user_id: str, table: str) -> dict:
    return await _repo(table).state(user_id)


async def put_back(user_id: str, table: str, rows: dict) -> None:
    await _repo(table).put_back(user_id, rows)


async def ledger_write(user_id: str, action: str, kind: str, name: str, amount: float, deadline: str) -> Tuple[bool, str]:
    """→ (done, what to say about it)."""
    if action in ("debt_new", "owed_new"):
        await _debt_repo.upsert(user_id, name, kind, amount=amount, deadline=deadline or None)
        return True, ("долг " if kind == "i_owe" else "мне должны ") + _money(amount) + (f" до {deadline}" if deadline else "")
    if action in ("debt_pay", "owed_return"):
        got = await _debt_repo.reduce_amount(user_id, kind, name, amount)
        if got is None:
            return False, ""
        left, _closed, over = got
        line = f"{_money(amount)} по долгу, " + (f"осталось {_money(left)}" if left else "долг закрыт")
        return True, line + (f", сверх долга {_money(over)}" if over else "")
    if action in ("debt_close", "owed_close"):
        return await _debt_repo.deactivate(user_id, kind, name), "долг закрыт"
    if action == "goal_new":
        await _goals_repo.upsert(user_id, name, target=amount)
        return True, f"цель {_money(amount)}"
    if action == "goal_save":
        saved = await _goals_repo.add_saved(user_id, name, amount)
        return saved is not None, f"отложено {_money(amount)}, всего {_money(saved or 0)}"
    done = action == "goal_done"
    return await _goals_repo.set_status(user_id, name, "achieved" if done else "dropped"), \
        "цель достигнута" if done else "цель убрана"


async def ledger_cushion_add(user_id: str, amount: float, note: str = "") -> float:
    return await _cushion_repo.add_to_balance(user_id, amount, source="manual", note=note)


async def ledger_cushion_target(user_id: str, target: Optional[float]) -> Optional[float]:
    """Sets the target and returns the one before."""
    had = await _cushion_repo.get(user_id)
    await _cushion_repo.set_target(user_id, target)
    return float(had.target) if had and had.target is not None else None


async def cushion_goal(user_id: str) -> Optional[float]:
    had = await _cushion_repo.get(user_id)
    return float(had.target) if had and had.target is not None else None


def name_key(name: str) -> str:
    return " ".join(re.findall(r"[a-zа-я0-9]+", str(name).casefold().replace("ё", "е")))


async def named_persons(user_id: str, said: str, names: List[str]) -> List[str]:
    """The debt names of the one person whose card holds `said`, the whole phrase as it is written. No stems and no
    single words: «Борисов» is not «Борис», «Марии Петровой» is not «Мария»."""
    def _find() -> List[str]:
        cards = [{name_key(c.name), *map(name_key, c.aliases)} for c in pg_people_repo.name_cards(user_id)]
        held = [keys for keys in cards if name_key(said) in keys]
        return [n for n in names if name_key(n) in held[0]] if len(held) == 1 else []

    return await asyncio.to_thread(_find)
