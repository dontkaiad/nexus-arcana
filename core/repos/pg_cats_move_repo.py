"""Reads and the few writes of the move of the cats to their app (ADR-0080, step 5): for scripts/cats_move.py only.
The cats' own code: it leaves with them."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List

from sqlalchemy import text

from core.db import get_engine
from core.owner import require_owner
from core.repos import pg_cats_repo

CATEGORY = pg_cats_repo.CATS_CATEGORY
# A fact of the cats: it names a cat, or lies under their category about nobody or about the owner herself.
# The same rule as `cat_facts` of the cat app (cats_module/exchange.py).
_FACTS = ("SELECT * FROM memories WHERE user_id = :u AND (cat_id IS NOT NULL OR (category = :c AND (person_id IS NULL OR person_id IN "
          "(SELECT id FROM people WHERE user_id = :u AND is_self))))")
TABLES = ("cats", "cat_weights", "cat_vet_visits", "cat_medications")
_LIVE = "SELECT t.id, t.title, t.cat_id FROM tasks t JOIN task_status s ON s.id = t.status_id WHERE t.user_id = :u AND s.code NOT IN ('Done', 'Archived')"


def owners() -> List[str]:
    with get_engine().connect() as c:
        return list(c.execute(text("SELECT DISTINCT user_id FROM cats ORDER BY 1")).scalars())


def dump(user_id: str) -> Dict[str, Any]:
    """The rows as jsonb, in one snapshot: the shape `python -m cats_module load` reads. `nexus`: the tasks, which do not move."""
    args = {"u": require_owner(user_id), "c": CATEGORY}
    with get_engine().connect().execution_options(isolation_level="REPEATABLE READ") as c, c.begin():
        def rows(sql: str) -> List[Dict[str, Any]]:
            return [json.loads(j) for j in c.execute(text(sql), args).scalars()]

        out: Dict[str, Any] = {t: rows("SELECT to_jsonb(t)::text FROM %s t WHERE t.user_id = :u ORDER BY t.id" % t) for t in TABLES}
        out["memories"] = rows("WITH f AS (%s) SELECT (to_jsonb(f) - 'fts')::text FROM f ORDER BY f.id" % _FACTS)
        out["fact_sources"] = rows("WITH f AS (%s) SELECT to_jsonb(s)::text FROM fact_sources s WHERE s.fact_id IN (SELECT id FROM f) ORDER BY s.id" % _FACTS)
        total, highest = c.execute(text("SELECT count(*), COALESCE(max(id), 0) FROM tasks WHERE user_id = :u"), args).one()
        out["nexus"] = {"tasks": int(total), "max_task_id": int(highest)}
    return out


def reminder_keys(user_id: str) -> List[Dict[str, Any]]:
    """What the cat app will call each reminder that is live now: a row for `cat_reminders` per visit and course with an open task.
    A done visit reminds about its next date (`visit:<id>:next`), a planned one about itself."""
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(text(
            "WITH live AS (" + _LIVE + ") "
            "SELECT 'visit:' || v.id || CASE WHEN v.status = 'done' THEN '\\:next' ELSE '' END AS key, v.cat_id, l.title, l.id AS task_id, "
            "CAST(NULL AS date) AS ends_on FROM cat_vet_visits v JOIN live l ON l.id = v.task_id WHERE v.user_id = :u "
            "UNION ALL SELECT 'course:' || m.id, m.cat_id, l.title, l.id, m.ends_on FROM cat_medications m JOIN live l ON l.id = m.task_id "
            "WHERE m.user_id = :u ORDER BY 1"), {"u": require_owner(user_id)})]


def keys_held(user_id: str) -> Dict[str, Any]:
    with get_engine().connect() as c:
        return {r.key: r.task_id for r in c.execute(text("SELECT key, task_id FROM cat_reminders WHERE user_id = :u"), {"u": require_owner(user_id)})}


def add_reminder_keys(user_id: str, rows: List[Dict[str, Any]]) -> int:
    """A key that is there is left alone: after the switch it is the cat app that says what it holds. No fingerprint: the first
    request of the app for the key closes this task and makes its own."""
    written = 0
    with get_engine().begin() as c:
        for row in rows:
            written += c.execute(text(
                "INSERT INTO cat_reminders (user_id, key, fingerprint, cat_id, title, task_id, ends_on) "
                "VALUES (:u, :key, '', :cat_id, :title, :task_id, :ends_on) ON CONFLICT (user_id, key) DO NOTHING"),
                {**row, "u": require_owner(user_id)}).rowcount
    return written


def courses_without_one_task(user_id: str, today: date) -> int:
    """Courses going on that do not have exactly one open task of their cat (none, two, or the one they name is not it)."""
    with get_engine().connect() as c:
        return int(c.execute(text(
            "WITH live AS (" + _LIVE + ") SELECT count(*) FROM cat_medications m WHERE m.user_id = :u AND m.status = 'active' "
            "AND (m.ends_on IS NULL OR m.ends_on >= :d) AND ("
            "NOT EXISTS (SELECT 1 FROM live l WHERE l.id = m.task_id AND l.cat_id = m.cat_id) OR "
            "(SELECT count(*) FROM live l WHERE l.cat_id = m.cat_id AND l.title = (SELECT title FROM live WHERE id = m.task_id)) <> 1)"),
            {"u": require_owner(user_id), "d": today}).scalar_one())


def stale_word_forms(user_id: str, *, fix: bool) -> int:
    """Cards whose `aliases_norm` (how a message finds the cat) does not match the names: the cat app cannot make the forms,
    so a card renamed or born there comes back without them."""
    stale = 0
    with get_engine().begin() as c:
        for r in c.execute(text("SELECT id, name, aliases, aliases_norm FROM cats WHERE user_id = :u"), {"u": require_owner(user_id)}).all():
            if sorted(r.aliases_norm or []) != sorted(pg_cats_repo.aliases_norm_for(r.name, r.aliases or [])):
                stale += 1
                if fix:
                    pg_cats_repo.sync_norm(c, r.id)
    return stale
