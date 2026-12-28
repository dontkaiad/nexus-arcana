"""core/day_streak.py — Streak tracking for daily task completion.

One streak per owner. The owner may write from two Telegram accounts (#202): a row is kept for each account that pressed,
and every read takes them together (`_together`), so a day closed from either counts. A row is stored as of its last day;
whether the streak still lives is decided on reading (`get_streak`): nothing runs at midnight to reset it.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

import aiosqlite

logger = logging.getLogger("nexus.streaks")

REST_DAY_RE = re.compile(
    r"(?:день\s+отдыха|передышка|отдыхаю\s+сегодня)", re.IGNORECASE
)

_DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
_DB_PATH = os.path.join(_DB_DIR, "nexus_streaks.db")

_CREATE_SQL = """\
CREATE TABLE IF NOT EXISTS streaks (
    user_id INTEGER PRIMARY KEY,
    current_streak INTEGER DEFAULT 0,
    best_streak INTEGER DEFAULT 0,
    last_activity_date TEXT,
    rest_day_date TEXT,
    rest_days_used INTEGER DEFAULT 0,
    streak_start_date TEXT,
    last_task_id TEXT,
    last_task_at TEXT
);
"""

# #56 streak_log: каждый вызов update_streak с source/task_id для последующей
# отладки ложных срабатываний. Хранится отдельно от streaks (которая хранит
# агрегат), чтобы не разбухать.
_CREATE_LOG_SQL = """\
CREATE TABLE IF NOT EXISTS streak_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    task_id TEXT,
    ts TEXT NOT NULL,
    result_change INTEGER NOT NULL DEFAULT 0
);
"""


def _ensure_columns(con) -> None:
    """Idempotent ALTER TABLE: добавить last_task_id/last_task_at если их нет."""
    cols = {row[1] for row in con.execute("PRAGMA table_info(streaks)").fetchall()}
    if "last_task_id" not in cols:
        con.execute("ALTER TABLE streaks ADD COLUMN last_task_id TEXT")
    if "last_task_at" not in cols:
        con.execute("ALTER TABLE streaks ADD COLUMN last_task_at TEXT")


def _init_db() -> None:
    """Create data directory and streaks table on module load."""
    os.makedirs(_DB_DIR, exist_ok=True)
    con = sqlite3.connect(_DB_PATH)
    try:
        con.execute(_CREATE_SQL)
        con.execute(_CREATE_LOG_SQL)
        _ensure_columns(con)
        con.commit()
    finally:
        con.close()


_init_db()


def _local_today(tz_offset: int = 3) -> str:
    """Return today's date string (YYYY-MM-DD) in the given UTC offset."""
    tz = timezone(timedelta(hours=tz_offset))
    return datetime.now(tz).strftime("%Y-%m-%d")


def _date_minus(date_str: str, days: int) -> str:
    """Subtract *days* from a YYYY-MM-DD string, return YYYY-MM-DD."""
    dt = datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=days)
    return dt.strftime("%Y-%m-%d")


_FIELDS = ("user_id", "current_streak", "best_streak", "last_activity_date", "rest_day_date", "rest_days_used",
           "streak_start_date", "last_task_id", "last_task_at")
_accounts: dict = {}         # tg id → (when read, the tg ids of its owner)


def accounts_of(tg_id: int) -> tuple:
    """The Telegram accounts of the same owner, this one included."""
    import time

    known = _accounts.get(tg_id)
    if known and time.time() - known[0] < 300:
        return known[1]
    ids = {tg_id}
    try:
        from core.config import config
        from core.repos.pg_identity_repo import _get_all_sync
        owner = {u.tg_id: u.user_id or u.notion_id for u in _get_all_sync()}
        if owner.get(tg_id):
            ids |= {i for i in config.allowed_ids if owner.get(i) == owner[tg_id]}
    except Exception as e:  # noqa: BLE001 — without the table of accounts the streak of this one is still there
        logger.warning("streak accounts: %s", type(e).__name__)
        return (tg_id,)
    _accounts[tg_id] = (time.time(), tuple(sorted(ids)))
    return _accounts[tg_id][1]


def _together(con, tg_id: int) -> Optional[dict]:
    """The rows of all accounts of the owner as one: the newest day, the best of all. None: nothing was ever done."""
    ids = accounts_of(tg_id)
    marks = ",".join("?" * len(ids))
    rows = [dict(zip(_FIELDS, r)) for r in con.execute(
        f"SELECT {', '.join(_FIELDS)} FROM streaks WHERE user_id IN ({marks})", ids)]
    if not rows:
        return None
    one = dict(max(rows, key=lambda r: (r["last_activity_date"] or "", r["current_streak"] or 0)))
    one["best_streak"] = max(r["best_streak"] or 0 for r in rows)
    rests = {r["rest_day_date"] for r in rows if r["rest_day_date"]}
    one["rest_day_date"] = max(rests, default=None)
    if len(rows) > 1 and one["last_activity_date"]:
        # the days were split between the accounts: count them again by the log of both
        days = {r[0] for r in con.execute(f"SELECT DISTINCT substr(ts, 1, 10) FROM streak_calls WHERE user_id IN ({marks})", ids)}
        day, first, run = one["last_activity_date"], one["last_activity_date"], 0
        while day in days:
            first, run, day = day, run + 1, _date_minus(day, 1)
            if day not in days and day in rests:
                day = _date_minus(day, 1)
        if run > (one["current_streak"] or 0):
            one.update(current_streak=run, streak_start_date=first, best_streak=max(one["best_streak"], run))
    return one


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def update_streak(
    user_id: int,
    tz_offset: int = 3,
    *,
    source: str = "unknown",
    task_id: Optional[str] = None,
) -> Optional[dict]:
    """Call after task completion.

    Returns ``{"streak": int, "best": int, "is_new_best": bool}`` when the
    streak counter changed, or ``None`` if the user already checked in today.

    #55: ``task_id`` пишется в `streaks.last_task_id` + `streaks.last_task_at`,
    Mini App показывает «✓ <название> · <время>» в стрик-шите.
    #56: каждый вызов логируется в таблицу `streak_calls` с source/task_id,
    чтобы отлаживать ложные срабатывания (см. issue #54).
    """
    today = _local_today(tz_offset)
    yesterday = _date_minus(today, 1)
    day_before = _date_minus(today, 2)
    now_iso = datetime.now(timezone(timedelta(hours=tz_offset))).isoformat(timespec="seconds")

    result_change = 0
    result: Optional[dict] = None

    with sqlite3.connect(_DB_PATH) as con:
        row = _together(con, user_id)
    con.close()

    async with aiosqlite.connect(_DB_PATH) as db:
        if row is None:
            # first ever activity
            await db.execute(
                "INSERT INTO streaks "
                "(user_id, current_streak, best_streak, last_activity_date, "
                "rest_days_used, streak_start_date, last_task_id, last_task_at) "
                "VALUES (?, 1, 1, ?, 0, ?, ?, ?)",
                (user_id, today, today, task_id, now_iso),
            )
            result_change = 1
            result = {"streak": 1, "best": 1, "is_new_best": True}
        else:
            current, best = row["current_streak"], row["best_streak"]
            last_date, rest_date, start_date = row["last_activity_date"], row["rest_day_date"], row["streak_start_date"]

            if last_date == today:
                # already counted today — но last_task всё равно перезапишем,
                # если пришёл новый task_id (последняя засчитанная сегодня задача).
                if task_id:
                    await db.execute(
                        "UPDATE streaks SET last_task_id = ?, last_task_at = ? "
                        "WHERE user_id = ?",
                        (task_id, now_iso, row["user_id"]),
                    )
                result_change = 0
                result = None
            else:
                if last_date == yesterday:
                    new_streak = current + 1
                    new_start = start_date or today
                elif last_date == day_before and rest_date == yesterday:
                    new_streak = current + 1
                    new_start = start_date or today
                else:
                    new_streak = 1
                    new_start = today

                new_best = max(best, new_streak)
                is_new_best = new_best > best

                await db.execute(
                    "INSERT INTO streaks (user_id, current_streak, best_streak, last_activity_date, streak_start_date, "
                    "last_task_id, last_task_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (user_id) DO UPDATE SET current_streak = excluded.current_streak, "
                    "best_streak = excluded.best_streak, last_activity_date = excluded.last_activity_date, "
                    "streak_start_date = excluded.streak_start_date, last_task_id = excluded.last_task_id, "
                    "last_task_at = excluded.last_task_at",
                    (user_id, new_streak, new_best, today, new_start, task_id, now_iso),
                )
                result_change = 1
                result = {"streak": new_streak, "best": new_best, "is_new_best": is_new_best}

        # #56: лог-таблица всегда пишется (даже если result_change=0 —
        # нужна для расследования ложных вызовов).
        await db.execute(
            "INSERT INTO streak_calls (user_id, source, task_id, ts, result_change) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, source, task_id, now_iso, result_change),
        )
        await db.commit()

    logger.info(
        "update_streak: user=%s source=%s task=%s change=%s",
        user_id, source, (task_id or "")[:8], result_change,
    )
    return result


def get_streak(user_id: int, today: Optional[str] = None) -> dict:
    """The owner's streak as it stands on `today` (their date): a missed day makes it 0, the best stays."""
    con = sqlite3.connect(_DB_PATH)
    try:
        row = _together(con, user_id) or dict.fromkeys(_FIELDS)
    finally:
        con.close()
    today = today or _local_today()
    last, yesterday = row["last_activity_date"] or "", _date_minus(today, 1)
    alive = last >= yesterday or (last == _date_minus(today, 2) and row["rest_day_date"] == yesterday)
    return {
        "streak": (row["current_streak"] or 0) if alive else 0,
        "best": row["best_streak"] or 0,
        **{k: row[k] for k in ("last_activity_date", "rest_day_date", "streak_start_date", "last_task_id", "last_task_at")},
        "rest_days_used": row["rest_days_used"] or 0,
    }


def _plural_days(n: int) -> str:
    """Русское склонение 'день/дня/дней' для числа n."""
    if 11 <= n % 100 <= 14:
        return "дней"
    r = n % 10
    if r == 1:
        return "день"
    if 2 <= r <= 4:
        return "дня"
    return "дней"


def format_streak_msg(streak: int, best: int, is_new_best: bool = False) -> str:
    """Return a praise message based on streak length (Russian)."""
    msg = ""
    if streak < 3:
        msg = ""
    elif streak == 3:
        msg = "\U0001f525 3 \u0434\u043d\u044f \u043f\u043e\u0434\u0440\u044f\u0434! \u0420\u0430\u0437\u0433\u043e\u043d\u044f\u0435\u0448\u044c\u0441\u044f!"
    elif 4 <= streak <= 6:
        msg = "\U0001f525{} \u041e\u0433\u043e\u043d\u044c, \u043d\u0435 \u043e\u0441\u0442\u0430\u043d\u0430\u0432\u043b\u0438\u0432\u0430\u0439\u0441\u044f!".format(streak)
    elif streak == 7:
        msg = "\U0001f525\U0001f525 \u041d\u0435\u0434\u0435\u043b\u044f! \u0422\u044b \u043c\u0430\u0448\u0438\u043d\u0430!"
    elif 8 <= streak <= 13:
        msg = "\U0001f525\U0001f525{} \u0434\u043d\u0435\u0439! \u0421\u0438\u043b\u0430 \u043f\u0440\u0438\u0432\u044b\u0447\u043a\u0438!".format(streak)
    elif streak == 14:
        msg = "\U0001f525\U0001f525\U0001f525 2 \u043d\u0435\u0434\u0435\u043b\u0438! \u042d\u0442\u043e \u0443\u0436\u0435 \u043f\u0440\u0438\u0432\u044b\u0447\u043a\u0430!"
    elif 15 <= streak <= 29:
        msg = "\U0001f525\U0001f525\U0001f525{} \u2014 \u043b\u0435\u0433\u0435\u043d\u0434\u0430!".format(streak)
    elif streak == 30:
        msg = "\u2b50\U0001f525 \u041c\u0415\u0421\u042f\u0426! \u041b\u0435\u0433\u0435\u043d\u0434\u0430\u0440\u043d\u043e!"
    elif streak > 30:
        msg = "\u2b50\U0001f525{} \u2014 \u044d\u043b\u0438\u0442\u043d\u044b\u0439 \u043a\u043b\u0443\u0431!".format(streak)

    if is_new_best and best > 0:
        record = "\U0001f3c6 \u041d\u043e\u0432\u044b\u0439 \u0440\u0435\u043a\u043e\u0440\u0434: {} {}!".format(best, _plural_days(best))
        if msg:
            msg = "{}\n{}".format(msg, record)
        else:
            msg = record

    return msg


async def request_rest_day(user_id: int, tz_offset: int = 3) -> str:
    """Request a rest day. Limit: 1 per 5 days.

    Returns a message string to send to the user.
    """
    today = _local_today(tz_offset)

    with sqlite3.connect(_DB_PATH) as con:
        row = _together(con, user_id)
    con.close()

    async with aiosqlite.connect(_DB_PATH) as db:
        if row is None:
            return "\u0423 \u0442\u0435\u0431\u044f \u043f\u043e\u043a\u0430 \u043d\u0435\u0442 \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0433\u043e \u0441\u0442\u0440\u0438\u043a\u0430. \u041d\u0430\u0447\u043d\u0438 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u0442\u044c \u0437\u0430\u0434\u0430\u0447\u0438!"  # No active streak

        current, last_rest = get_streak(user_id, today)["streak"], row["rest_day_date"]

        if current < 1:
            return "\u0421\u0442\u0440\u0438\u043a \u0435\u0449\u0451 \u043d\u0435 \u043d\u0430\u0447\u0430\u043b\u0441\u044f \u2014 \u043f\u0435\u0440\u0435\u0434\u044b\u0448\u043a\u0430 \u043d\u0435 \u043d\u0443\u0436\u043d\u0430."  # Streak not started

        # Check cooldown: 1 rest day per 5 days
        if last_rest is not None:
            last_rest_dt = datetime.strptime(last_rest, "%Y-%m-%d")
            today_dt = datetime.strptime(today, "%Y-%m-%d")
            days_since = (today_dt - last_rest_dt).days
            if days_since < 5:
                remaining = 5 - days_since
                return (
                    "\u23f3 \u041f\u0435\u0440\u0435\u0434\u044b\u0448\u043a\u0443 \u043c\u043e\u0436\u043d\u043e \u0431\u0440\u0430\u0442\u044c \u0440\u0430\u0437 \u0432 5 \u0434\u043d\u0435\u0439. "
                    "\u0421\u043b\u0435\u0434\u0443\u044e\u0449\u0430\u044f \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430 \u0447\u0435\u0440\u0435\u0437 {} \u0434\u043d.".format(remaining)
                )

        await db.execute(
            "UPDATE streaks SET rest_day_date = ?, rest_days_used = rest_days_used + 1 "
            "WHERE user_id = ?",
            (today, row["user_id"]),
        )
        await db.commit()

    return (
        "\U0001f33f \u041f\u0435\u0440\u0435\u0434\u044b\u0448\u043a\u0430 \u0432\u0437\u044f\u0442\u0430! "
        "\u0421\u0442\u0440\u0438\u043a \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u0441\u044f, \u0435\u0441\u043b\u0438 \u0437\u0430\u0432\u0442\u0440\u0430 \u0432\u0435\u0440\u043d\u0451\u0448\u044c\u0441\u044f. \u041e\u0442\u0434\u044b\u0445\u0430\u0439 \U0001f60c"
    )



def _rest_days_in_window(user_id: int) -> int:
    """Return how many rest days were used in the last 5 days (0 or 1)."""
    data = get_streak(user_id)
    rest_date = data.get("rest_day_date")
    if rest_date is None:
        return 0
    today_str = _local_today()
    last_rest_dt = datetime.strptime(rest_date, "%Y-%m-%d")
    today_dt = datetime.strptime(today_str, "%Y-%m-%d")
    if (today_dt - last_rest_dt).days < 5:
        return 1
    return 0


def is_rest_day_available(user_id: int) -> bool:
    """True если пользователь может взять день отдыха (лимит: 1 раз в 5 дней)."""
    return _rest_days_in_window(user_id) == 0


def snapshot_streak(user_id: int) -> dict:
    """The whole row of the daily streak, {} when there is none: what an undo goes back to."""
    con = sqlite3.connect(_DB_PATH)
    try:
        cur = con.execute("SELECT * FROM streaks WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        return dict(zip([c[0] for c in cur.description], row)) if row else {}
    finally:
        con.close()


def restore_streak(user_id: int, row: dict, task_id: Optional[str] = None) -> None:
    """`task_id`: the thing whose «done» is taken back; its day leaves the log too, or it would count as closed."""
    con = sqlite3.connect(_DB_PATH)
    try:
        con.execute("DELETE FROM streaks WHERE user_id = ?", (user_id,))
        if row:
            con.execute(f"INSERT INTO streaks ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        if task_id:
            con.execute("DELETE FROM streak_calls WHERE id = (SELECT max(id) FROM streak_calls WHERE user_id = ? AND task_id = ?)",
                        (user_id, task_id))
        con.commit()
    finally:
        con.close()
