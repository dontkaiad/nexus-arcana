"""core/deeds/expenses.py — which expense the «done» of a task wrote, so that one cycle spends once and undo takes it back.

A small SQLite file in the data volume, like the streaks: (task, cycle) → the finance row. A question «записать расход?» that waits for its answer is an offer.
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
                "finance_id TEXT, made_on TEXT NOT NULL DEFAULT '', PRIMARY KEY (task_id, cycle))")
    con.execute("CREATE TABLE IF NOT EXISTS task_expense_offers (task_id TEXT NOT NULL, cycle TEXT NOT NULL, "
                "made_on TEXT NOT NULL DEFAULT '', PRIMARY KEY (task_id, cycle))")
    return con


def claim(task_id: str, cycle: str, made_on: str) -> bool:
    """True for the first «done» of this cycle only. ``made_on`` — the owner's day of that «done»."""
    with closing(_connect()) as con, con:
        return con.execute("INSERT OR IGNORE INTO task_expenses (task_id, cycle, made_on) VALUES (?, ?, ?)",
                           (str(task_id), cycle, made_on)).rowcount == 1


def record(task_id: str, cycle: str, finance_id: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("UPDATE task_expenses SET finance_id = ? WHERE task_id = ? AND cycle = ?",
                    (str(finance_id), str(task_id), cycle))


def release(task_id: str, cycle: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("DELETE FROM task_expenses WHERE task_id = ? AND cycle = ?", (str(task_id), cycle))


def made_by(task_id: str, made_on: str) -> list:
    """(cycle, finance_id) that the «done» of that day took; a one-off's claim whatever the day."""
    with closing(_connect()) as con:
        return con.execute("SELECT cycle, finance_id FROM task_expenses WHERE task_id = ? AND (cycle = ? OR made_on = ?)",
                           (str(task_id), ONCE, made_on)).fetchall()


def offer(task_id: str, cycle: str, made_on: str) -> bool:
    """A question for this cycle; False when the cycle has spent already."""
    with closing(_connect()) as con, con:
        if con.execute("SELECT 1 FROM task_expenses WHERE task_id = ? AND cycle = ?",
                       (str(task_id), cycle)).fetchone():
            return False
        con.execute("INSERT OR REPLACE INTO task_expense_offers (task_id, cycle, made_on) VALUES (?, ?, ?)",
                    (str(task_id), cycle, made_on))
        return True


def take_offer(task_id: str, cycle: str) -> Optional[str]:
    """The day of the «done» that asked, once: the second answer finds nothing."""
    with closing(_connect()) as con, con:
        row = con.execute("SELECT made_on FROM task_expense_offers WHERE task_id = ? AND cycle = ?",
                          (str(task_id), cycle)).fetchone()
        gone = con.execute("DELETE FROM task_expense_offers WHERE task_id = ? AND cycle = ?",
                           (str(task_id), cycle)).rowcount
        return row[0] if row and gone == 1 else None


def drop_offers(task_id: str, made_on: str) -> None:
    """The «done» of that day is taken back: its question is not answered any more."""
    with closing(_connect()) as con, con:
        con.execute("DELETE FROM task_expense_offers WHERE task_id = ? AND (cycle = ? OR made_on = ?)",
                    (str(task_id), ONCE, made_on))


def of_cycle(task_id: str, cycle: str) -> list:
    with closing(_connect()) as con:
        return con.execute("SELECT cycle, finance_id FROM task_expenses WHERE task_id = ? AND cycle = ?",
                           (str(task_id), cycle)).fetchall()


def release_finance(task_id: str, finance_id: str) -> None:
    with closing(_connect()) as con, con:
        con.execute("DELETE FROM task_expenses WHERE task_id = ? AND finance_id = ?", (str(task_id), str(finance_id)))
