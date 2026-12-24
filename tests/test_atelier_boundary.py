"""Nexus reaches the Atelier only through core.atelier: its tables and repos are imported by the old Atelier code and by
the local executor, nobody else (#415)."""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from core.atelier import vocab
from core.repos import obraz_tables

REPO = Path(__file__).resolve().parent.parent
OLD = ("core/obraz_", "core/repos/obraz_", "core/repos/pg_obraz_", "miniapp/backend/routes/obraz.py",
       "miniapp/backend/routes/mcp_obraz", "miniapp/backend/mcp_obraz", "miniapp/backend/atelier_", "scripts/obraz_import.py")
ALLOWED = ("core/atelier/local.py",)


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            yield from (f"{node.module}.{a.name}" for a in node.names)


def test_nothing_else_imports_the_atelier_code():
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.py"], cwd=REPO, capture_output=True,
                           text=True, check=True).stdout.split()
    bad = []
    for name in files:
        if name.startswith(("tests/", "alembic/") + OLD) or name in ALLOWED or not (REPO / name).exists():
            continue
        hit = [m for m in _imports(REPO / name)
               if m.startswith(("core.obraz_", "core.repos.obraz_", "core.repos.pg_obraz_"))]
        # the app only mounts the old routes; they leave together
        if hit and name != "miniapp/backend/app.py":
            bad.append(f"{name}: {hit[0]}")
    assert bad == []


def test_the_words_nexus_keeps_are_the_tables_words():
    assert vocab.ITEM_TYPES == obraz_tables.ITEM_TYPES
    assert vocab.SEASONS == obraz_tables.SEASONS
    assert vocab.PROFILE_LABELS == obraz_tables.PROFILE_LABELS
