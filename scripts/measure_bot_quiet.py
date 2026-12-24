"""The #492 measurement: how much the bot writes and how reminders get answered.

Read-only and numbers only: no task title, message text or id is selected or printed. The same file gives the
«before» and, a month later, the «after» (docs/CASES/0070-bot-quiet-baseline.md).

On the server, from the repository directory:
    docker exec -i nexus-bot python - < scripts/measure_bot_quiet.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from statistics import median
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

from core.data_paths import data_dir
from core.db import get_engine

#: Every successful MCP write sends the owner one message (the routes in miniapp/backend/routes/mcp_*.py).
MCP_WRITE_TABLES = ("mcp_memory_writes", "mcp_note_writes", "nexus_lists_mcp_writes", "obraz_mcp_writes")

#: What leaves no journal today, so it cannot be counted.
NOT_RECORDED = (
    "reminders, deadline pings and missed-reminder messages sent",
    "how many sent reminders got no answer",
    "expiry, notes digest and birthday messages",
)


def _rows(conn, sql: str, **params) -> list:
    return conn.execute(text(sql), params).fetchall()


def _sqlite_rows(name: str, sql: str, params: tuple) -> Optional[list]:
    """Rows of a state file opened read-only; None when there is no file or no table."""
    path = os.path.join(data_dir(), name)
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def collect(days: int = 30) -> List[Tuple[str, object]]:
    since = time.time() - days * 86400
    since_dt = datetime.fromtimestamp(since, tz=timezone.utc)
    out: List[Tuple[str, object]] = [("window_days", days), ("window_from", since_dt.date().isoformat())]

    fired = _sqlite_rows("task_reminder_msg.db",
                         "SELECT task_id, fired_at FROM task_fired_reminder WHERE fired_at > ?", (since,))

    with get_engine().connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))

        total = 0
        for table in MCP_WRITE_TABLES:
            n, undone, minutes, first = _rows(
                conn,
                f"SELECT count(*), count(*) FILTER (WHERE undone_at IS NOT NULL), "
                f"count(DISTINCT date_trunc('minute', created_at)), min(created_at)::date "
                f"FROM {table} WHERE created_at > :since", since=since_dt)[0]
            total += n
            out += [(f"{table}.messages", n), (f"{table}.undone", undone),
                    (f"{table}.distinct_minutes", minutes), (f"{table}.first", str(first or "-"))]
        out.append(("mcp_write_messages_total", total))

        out.append(("care_overdue_messages", _rows(
            conn, "SELECT count(*) FROM care_alerts WHERE sent_at > :since", since=since_dt)[0][0]))

        for source, n in _rows(conn, "SELECT source, count(*) FROM task_completions WHERE done_at > :since "
                                     "GROUP BY source ORDER BY source", since=since_dt):
            out.append((f"task_completions.{source}", n))

        created, with_reminder, with_deadline = _rows(
            conn, "SELECT count(*), count(reminder), count(deadline) FROM tasks WHERE created_at > :since",
            since=since_dt)[0]
        out += [("tasks_created", created), ("tasks_created.with_reminder", with_reminder),
                ("tasks_created.with_deadline", with_deadline)]

        delays: List[float] = []
        answered = 0
        for task_id, fired_at in fired or []:
            if not str(task_id).isdigit():      # a row that is not a task of this database
                continue
            done = _rows(conn, "SELECT extract(epoch FROM min(done_at)) FROM task_completions "
                               "WHERE task_id = :t AND done_at >= to_timestamp(:f)",
                         t=int(task_id), f=float(fired_at))[0][0]
            if done is not None:
                answered += 1
                delays.append(float(done) - float(fired_at))

    out.append(("reminder_sample.tasks", "no journal" if fired is None else len(fired)))
    out.append(("reminder_sample.completed_after", answered))
    out.append(("reminder_sample.median_minutes", round(median(delays) / 60, 1) if delays else "-"))
    out.append(("reminder_sample.within_1h", sum(1 for d in delays if d <= 3600)))
    out.append(("reminder_sample.within_1d", sum(1 for d in delays if 3600 < d <= 86400)))
    out.append(("reminder_sample.later", sum(1 for d in delays if d > 86400)))

    calls: Optional[list] = _sqlite_rows(
        "nexus_streaks.db",
        "SELECT source, count(*) FROM streak_calls WHERE ts > ? GROUP BY source ORDER BY source",
        (since_dt.isoformat(),))
    for source, n in calls or []:
        out.append((f"streak_calls.{source}", n))
    return out


def report(rows: List[Tuple[str, object]]) -> str:
    lines = [f"{name}: {value}" for name, value in rows]
    lines += [f"not recorded: {what}" for what in NOT_RECORDED]
    return "\n".join(lines)


if __name__ == "__main__":
    args: Dict[str, str] = dict(a.lstrip("-").split("=", 1) for a in sys.argv[1:] if "=" in a)
    print(report(collect(int(args.get("days") or 30))))
