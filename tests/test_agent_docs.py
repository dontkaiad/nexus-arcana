"""The table of contents for coding agents (#570): the root stays short, every pointer leads somewhere, and a card of
`docs/map/` names only tables, columns, files, functions, places and queries that exist."""
from __future__ import annotations

import ast
import pathlib
import re

import pytest
from sqlalchemy import text

from core import module_map
from core.db import get_engine

REPO = pathlib.Path(__file__).resolve().parents[1]
CARDS = sorted((REPO / "docs/map").glob("*.md"))
DOCS = [REPO / "AGENTS.md", REPO / "CLAUDE.md", REPO / "arcana/AGENTS.md", REPO / "miniapp/frontend/AGENTS.md",
        *sorted((REPO / "docs/agents").glob("*.md")), *CARDS]
EXTERNAL = {"atelier"}            # the data is another service's: its card names no table and has no query
PLACES = ("memory", "tasks", "lists", "notes", "people", "atelier", "cats", "booking", "arcana", "finance")


def _schema() -> dict:
    with get_engine().connect() as c:
        rows = c.execute(text("SELECT table_name, column_name FROM information_schema.columns "
                              "WHERE table_schema = 'public'")).all()
    out: dict = {}
    for table, column in rows:
        out.setdefault(table, set()).add(column)
    return out


def test_the_root_is_short():
    assert len((REPO / "AGENTS.md").read_text(encoding="utf-8").splitlines()) <= 100


def test_every_place_has_a_short_card():
    assert {c.stem for c in CARDS} == set(PLACES)
    assert all(len(c.read_text(encoding="utf-8").splitlines()) <= 40 for c in CARDS)


@pytest.mark.parametrize("doc", DOCS, ids=lambda d: str(d.relative_to(REPO)))
def test_every_pointer_leads_to_a_file(doc):
    links = re.findall(r"\]\((?!https?://|#)([^)#\s]+)", doc.read_text(encoding="utf-8"))
    assert [x for x in links if not (doc.parent / x).exists()] == []


@pytest.mark.parametrize("card", CARDS, ids=lambda c: c.stem)
def test_a_card_names_what_exists(card):
    body = card.read_text(encoding="utf-8")
    for path, func in re.findall(r"`([\w/]+\.py)(?::(\w+))?`", body):
        assert (REPO / path).is_file(), path
        if func:
            tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
            assert func in {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}, func
    for code in re.findall(r"place=(\w+)", body):
        assert code in {p.code for p in module_map.places()}, code
    if card.stem in EXTERNAL:
        assert "```sql" not in body
        return
    schema = _schema()
    where = body.split("## Where it is")[1].split("- Service:")[0]
    for line in where.strip().splitlines():
        head, _, tail = line[2:].partition(":")
        tables = re.findall(r"`(\w+)`", head)
        assert tables and all(t in schema for t in tables), line
        for part in tail.split(";"):                                  # «`table`: columns» may follow on the same line
            named = re.match(r"\s*`(\w+)`:(.*)", part)
            owners = [named.group(1)] if named else tables
            for column in re.findall(r"`(\w+)`", named.group(2) if named else part):
                assert any(column in schema[t] for t in owners), f"{owners}.{column}"


@pytest.mark.parametrize("card", [c for c in CARDS if c.stem not in EXTERNAL], ids=lambda c: c.stem)
def test_the_ready_query_of_a_card_runs_and_only_reads(card):
    query = re.search(r"```sql\n(.*?)\n```", card.read_text(encoding="utf-8"), re.S).group(1)
    assert query.lstrip().upper().startswith("SELECT")
    with get_engine().connect() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))
        c.execute(text(query), {"owner": "nobody"}).all()
