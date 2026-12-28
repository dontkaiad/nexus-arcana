"""The actions of the practice are reached through core/arcana_gate only (ADR-0083): at the move the door changes."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_nothing_goes_around_the_door():
    found = []
    for top in ("arcana", "core", "miniapp/backend", "nexus"):
        for path in (ROOT / top).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(("arcana/deeds/", "core/arcana_gate/")):
                continue
            source = path.read_text(encoding="utf-8")
            if re.search(r"^\s*(from arcana\.deeds|import arcana\.deeds|from arcana import .*\bdeeds\b)", source, re.M) \
                    or ("GrimoireRepo" in source and re.search(r"_repo\.(add|record|search|list_by_category|list_all|find_by_id)\(", source)
                        and rel != "arcana/repos/grimoire_repo.py"):
                found.append(rel)
    assert found == []
