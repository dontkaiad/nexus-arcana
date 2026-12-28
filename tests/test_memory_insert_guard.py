"""#422: a fact enters `memories` only through the places listed here. A new place that inserts a fact has to be added to the list on purpose:
a fact written around the write path has no section, no sources in `fact_sources` and no card in «На решении». The list is the debt, shrink it.

The write path (the functions that also write sources and make the cards): `core/repos/pg_memory_repo.py` (add / upsert), `core/memory_import.py`
(import), the cards that make a summary (`pg_memory_cleanup_repo`, `pg_memory_consolidate_repo`), the agent's guess
(`pg_mcp_memory_repo`). No script inserts a fact."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATTERN = re.compile(r"INSERT\s+INTO\s+memories\b|\binsert\(\s*memories\s*\)|\bmemories\.insert\(|pg_insert\(\s*memories\b", re.I)
ALLOWED = {
    "core/memory_import.py",
    "core/repos/pg_client_moves_repo.py",      # one transaction with its journal row (#561)
    "core/repos/pg_mcp_memory_repo.py",
    "core/repos/pg_memory_cleanup_repo.py",
    "core/repos/pg_memory_consolidate_repo.py",
    "core/repos/pg_memory_repo.py",
    # synthetic data of the offline evals
    "evals/synthetic/memory_world.py",
}
PLACES = ("core", "nexus", "arcana", "miniapp", "zarya", "scripts", "tools", "evals")


def found() -> set[str]:
    out = set()
    for top in PLACES:
        for path in (ROOT / top).rglob("*.py"):
            if "node_modules" in path.parts or ".venv" in "".join(path.parts):
                continue
            if PATTERN.search(path.read_text(encoding="utf-8", errors="ignore")):
                out.add(str(path.relative_to(ROOT)))
    return out


def test_a_fact_is_inserted_only_in_the_known_places():
    new = found() - ALLOWED
    assert not new, f"a new place inserts into memories: {sorted(new)} — use core/repos/pg_memory_repo.py or add it to ALLOWED on purpose"


def test_the_list_has_no_dead_entries():
    gone = ALLOWED - found()
    assert not gone, f"does not insert into memories any more, remove from ALLOWED: {sorted(gone)}"
