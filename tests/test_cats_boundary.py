"""Nexus reaches the cats only through core.cats_gate (#600): their tables, repos and services are imported by the cats'
own code and by the gate, nobody else, and no SQL outside them names the table `cats`."""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# the cats' own code: it moves out with them
OWN = ("core/cats_gate/", "core/repos/pg_cats_repo.py", "core/repos/pg_cat_health_repo.py", "core/repos/cats_tables.py",
       "core/repos/pg_cats_move_repo.py",
       "core/cat_health.py", "core/cat_health_chat.py", "core/sitter_cat_care.py", "miniapp/backend/routes/cats.py",
       "miniapp/backend/routes/cat_health.py")
MODULES = ("core.repos.pg_cats_repo", "core.repos.pg_cats_move_repo", "core.repos.pg_cat_health_repo", "core.repos.cats_tables", "core.cat_health",
           "core.cat_health_chat", "core.sitter_cat_care")
# Memory and export take the cards from the gate (`cards_sql`, `hidden_ids`): nobody reads the table itself.
SQL = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO)\s+cats\b|\bcats\.c\.")


def _files():
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "core", "nexus", "arcana", "zarya", "miniapp/backend"],
                         cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return [n for n in out if n.endswith(".py") and not n.startswith(OWN) and (REPO / n).exists()]


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            yield from (f"{node.module}.{a.name}" for a in node.names)


def test_nothing_else_imports_the_cats():
    bad = []
    for name in _files():
        hit = [m for m in _imports(REPO / name) if m in MODULES]
        # the app only mounts the cats' routes
        if hit and name != "miniapp/backend/app.py":
            bad.append(f"{name}: {hit[0]}")
    assert bad == []


def test_nobody_else_reads_the_cats_table():
    found = {n for n in _files() if SQL.search((REPO / n).read_text(encoding="utf-8"))}
    assert found == set(), "`cats` is read past the gate: ask core.cats_gate instead"
