"""Nexus reaches the cats only through core.cats_gate (#600): their tables, repos and services are imported by the cats'
own code and by the gate, nobody else. SQL that joins `cats` from outside is listed by name and may not grow."""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# the cats' own code: it moves out with them
OWN = ("core/cats_gate/", "core/repos/pg_cats_repo.py", "core/repos/pg_cat_health_repo.py", "core/repos/cats_tables.py",
       "core/cat_health.py", "core/cat_health_chat.py", "core/sitter_cat_care.py", "miniapp/backend/routes/cats.py",
       "miniapp/backend/routes/cat_health.py")
MODULES = ("core.repos.pg_cats_repo", "core.repos.pg_cat_health_repo", "core.repos.cats_tables", "core.cat_health",
           "core.cat_health_chat", "core.sitter_cat_care")
# Memory and export read the table next to their own rows. At the move each of these needs an answer of its own.
JOINS = {"core/data_export.py", "core/memory_cleanup.py", "core/memory_look.py", "core/memory_rag.py", "core/memory_search.py",
         "core/memory_shelf.py", "core/repos/pg_memory_import_repo.py", "core/repos/pg_memory_repeats_repo.py",
         "core/repos/pg_memory_repo.py", "core/repos/pg_subjects_repo.py", "core/sitter_search.py", "miniapp/backend/routes/memory.py"}
SQL = re.compile(r"\b(?:FROM|JOIN)\s+cats\b|\bcats\.c\.")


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
        # the app only mounts the cats' routes; the Memory repo takes the table for one condition (in JOINS)
        if hit and name not in ("miniapp/backend/app.py", "core/repos/pg_memory_repo.py"):
            bad.append(f"{name}: {hit[0]}")
    assert bad == []


def test_no_new_place_joins_the_cats_table():
    found = {n for n in _files() if SQL.search((REPO / n).read_text(encoding="utf-8"))}
    assert found - JOINS == set(), "a new place reads `cats` itself: ask core.cats_gate instead"
    assert JOINS - found == set(), "these no longer read `cats`: take them off the list"
