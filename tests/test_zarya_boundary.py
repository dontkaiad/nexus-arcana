"""Zarya and booking reach the owner's tables only through their one door (#602).

A table of Nexus or Arcana imported anywhere else in `zarya/` or `core/booking/` fails here. What is still allowed beside
the door is listed below with the dependency it stands for; the list only gets shorter."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOOR = "core/booking/owner_deeds.py"
# not through a door yet: writing a task or a work for a booking
STILL_OPEN = {"core/booking/linkage.py": {"arcana.repos.works_tables"}}
FOREIGN = ("arcana.", "nexus.", "core.repos.")


def _foreign(path: Path) -> set:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module + "." + a.name if node.module in ("core", "core.repos", "arcana", "arcana.repos") else node.module
                     for a in node.names]
        else:
            continue
        found |= {n for n in names if n.startswith(FOREIGN)}
    return found


def test_the_owners_tables_are_reached_through_one_door():
    seen = {}
    for path in [*ROOT.glob("zarya/**/*.py"), *ROOT.glob("core/booking/**/*.py")]:
        rel = path.relative_to(ROOT).as_posix()
        if rel != DOOR and _foreign(path):
            seen[rel] = _foreign(path)
    assert seen == STILL_OPEN
