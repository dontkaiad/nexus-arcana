"""ADR-0079 — a task is written through core/deeds. What still writes around it is listed here, each with its reason.

Migrations (``alembic/``) are not scanned: they change the data once, by hand.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("arcana", "core", "miniapp", "nexus", "scripts", "zarya")
SERVICE = ("core/deeds/", "core/repos/pg_tasks_repo.py", "nexus/repos/tasks_repo.py")

WRITES = {"create", "set_status", "claim_done", "claim_cancel", "claim_cycle", "reopen", "restore",
          "record_completion", "set_cat", "set_in_progress", "set_archived", "set_props", "set_repeat_fields",
          "clear_reminder", "rebase_tz"}

_SCHEDULER = "the reminder flow's own bookkeeping after it has sent or moved a ping, not a user's action"
ALLOWED = {
    ("nexus/handlers/tasks_reminders.py", "set_props"): _SCHEDULER,
    ("nexus/handlers/tasks_reminders.py", "set_in_progress"): _SCHEDULER,
    ("nexus/handlers/tasks_reminders.py", "clear_reminder"): _SCHEDULER,
    ("core/tz_change.py", "rebase_tz"): "a change of timezone moves every series of the owner at once",
    ("miniapp/backend/undo.py", "restore"): "puts back the row an assistant's write replaced, journal and all",
    ("core/care.py", "tasks.update"): "the sitter's schedule flags: not one of the five actions; owner in the WHERE",
    ("scripts/categories_move.py", "sql"): "a one-off data script, run by hand with --apply",
}

_SQL = re.compile(r"\b(UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+tasks\b", re.I)
_REPO_MODULES = ("core.repos.pg_tasks_repo", "nexus.repos.tasks_repo")
# the names the bot and the app give the tasks repo, reached through another module
_REACHED = re.compile(r"(^|\.)(_tasks_repo|_tasks_pg_repo|tasks_repo)$|^(tasks|_tasks|tm|T)\._repo$")


def writes_in(source: str) -> set:
    """What in this module writes to ``tasks``: repo method names, ``tasks.update`` and the like, ``sql``."""
    tree, found = ast.parse(source), set()
    repos, classes, tables = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                name = a.asname or a.name
                if node.module in _REPO_MODULES and a.name in ("PgTasksRepo", "TasksRepo"):
                    classes.add(name)
                elif node.module in _REPO_MODULES and a.name == "_repo":
                    repos.add(name)
                elif node.module.endswith("tasks_tables") and a.name == "tasks":
                    tables.add(name)
    for node in ast.walk(tree):                             # x = PgTasksRepo()
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and ast.unparse(node.value.func).split(".")[-1] in classes:
            repos.update(ast.unparse(t) for t in node.targets)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL.search(node.value):
            found.add("sql")
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] in ("insert", "update", "delete") \
                    and node.args and ast.unparse(node.args[0]) in tables:
                found.add(f"tasks.{ast.unparse(node.func)}")
            continue
        receiver, method = ast.unparse(node.func.value), node.func.attr
        if method in ("insert", "update", "delete"):
            if receiver in tables:
                found.add(f"tasks.{method}")
            elif node.args and ast.unparse(node.args[0]) in tables:
                found.add(f"tasks.{method}")
        elif method in WRITES and (receiver in repos or _REACHED.search(receiver)
                                   or receiver.split("(")[0] in classes):
            found.add(method)
    return found


def test_a_task_is_written_only_through_the_service():
    found = set()
    for top in SCANNED:
        for path in (ROOT / top).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(SERVICE) or "node_modules" in rel:
                continue
            found |= {(rel, what) for what in writes_in(path.read_text(encoding="utf-8"))}
    new, gone = found - set(ALLOWED), set(ALLOWED) - found
    assert not new, f"writes to tasks past core/deeds: {sorted(new)} — call an action of core.deeds"
    assert not gone, f"no longer written past core/deeds, take it off the list: {sorted(gone)}"


def test_the_guard_sees_each_way_of_writing():
    assert writes_in("from nexus.repos.tasks_repo import _repo as r\nasync def f(): await r.set_props(1, {})") == {"set_props"}
    assert writes_in("from core.repos.pg_tasks_repo import PgTasksRepo\nx = PgTasksRepo()\nx.create('', {})") == {"create"}
    assert writes_in("from core.repos.pg_tasks_repo import PgTasksRepo\nPgTasksRepo().reopen(1, 'u')") == {"reopen"}
    assert writes_in("tasks._repo.set_status(1, 'Done')") == {"set_status"}
    assert writes_in("from core.repos.tasks_tables import tasks as t\nc.execute(t.update())") == {"tasks.update"}
    assert writes_in("import sqlalchemy as sa\nfrom core.repos.tasks_tables import tasks\nsa.insert(tasks)") == {"tasks.insert"}
    assert writes_in("c.execute(text('DELETE FROM tasks WHERE id = 1'))") == {"sql"}
    assert writes_in("works_repo.set_status(1, 'done')") == set()
