"""The #492 measurement script runs on the real schema and prints numbers, never a title."""
from __future__ import annotations

import sqlite3
import time

from sqlalchemy import text

from core import task_reminder_msg
from core.db import get_engine
from scripts.measure_bot_quiet import collect, report


def _add_task(title: str) -> int:
    with get_engine().begin() as conn:
        status = conn.execute(text("SELECT id FROM task_status ORDER BY id LIMIT 1")).scalar_one()
        return conn.execute(text(
            "INSERT INTO tasks (title, status_id, user_id) VALUES (:t, :s, 'measure-test') RETURNING id"),
            {"t": title, "s": status}).scalar_one()


def test_counts_only():
    with sqlite3.connect(task_reminder_msg.DB_PATH) as db:            # a row left by something else
        db.execute("CREATE TABLE IF NOT EXISTS task_fired_reminder (task_id TEXT PRIMARY KEY, reminder_iso TEXT, fired_at REAL)")
        db.execute("INSERT OR REPLACE INTO task_fired_reminder VALUES ('t-1', '2026-01-01T09:00', ?)", (time.time(),))
    task_id = _add_task("купить корм для Пончика")
    try:
        before = dict(collect(30))
        with get_engine().begin() as conn:
            conn.execute(text("INSERT INTO task_completions (task_id, source) VALUES (:t, 'bot')"), {"t": task_id})
        rows = collect(30)
        after = dict(rows)
        assert after["task_completions.bot"] == before.get("task_completions.bot", 0) + 1
        assert after["tasks_created"] >= 1
        out = report(rows)
        assert "Пончик" not in out
        assert "not recorded: reminders" in out
    finally:
        with get_engine().begin() as conn:
            conn.execute(text("DELETE FROM tasks WHERE id = :t"), {"t": task_id})
