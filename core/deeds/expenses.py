"""core/deeds/expenses.py — which expense the «done» of a task wrote, so that one cycle spends once and undo takes it back.

A small SQLite file in the data volume, like the streaks: (task, cycle) → the finance row.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Optional

from core.data_paths import data_db_path

ONCE = "once"          # the cycle of a one-off task


def _db_path() -> str:
    return data_db_path("task_expenses.db")


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(_db_path())
    con.execute("CREATE TABLE IF NOT EXISTS task_expenses (task_id TEXT NOT NULL, cycle TEXT NOT NULL, "
                "finance_id TEXT, PRIMARY KEY (task_id, cycle))")
    return con


def claim(task_id: str, cycle: str) -> bool:
    """True for the first caller of this cycle only."""
    with closing(_connect()) as con, con:
        return con.execute("INSERT OR IGNORE INTO task_expenses (task_id, cycle) VALUES (?, ?)",
                           (str(task_id), cycle)).rowcount == 1


def record(task_id: str, cycle: str, finance_id: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("UPDATE task_expenses SET finance_id = ? WHERE task_id = ? AND cycle = ?",
                    (str(finance_id), str(task_id), cycle))


def release(task_id: str, cycle: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("DELETE FROM task_expenses WHERE task_id = ? AND cycle = ?", (str(task_id), cycle))


def of_cycle(task_id: str, cycle: str) -> Optional[str]:
    with closing(_connect()) as con:
        row = con.execute("SELECT finance_id FROM task_expenses WHERE task_id = ? AND cycle = ?",
                          (str(task_id), cycle)).fetchone()
    return row[0] if row else None


def release_finance(task_id: str, finance_id: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("DELETE FROM task_expenses WHERE task_id = ? AND finance_id = ?", (str(task_id), str(finance_id)))
