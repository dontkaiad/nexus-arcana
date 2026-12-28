"""#550: a bot message names a category without its emoji; the stored value stays."""
from __future__ import annotations

import ast
import pathlib

import pytest

from core.categories import CATEGORIES, label

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("category", CATEGORIES, ids=lambda c: c.name)
def test_a_stored_value_is_shown_as_its_name(category):
    assert label(category.stored) == category.name
    assert category.name[0].isalnum()


@pytest.mark.parametrize("path", ["nexus/handlers/finance_reports.py", "nexus/nexus_bot.py", "nexus/handlers/tasks_edit.py",
                                  "arcana/handlers/lists.py"])
def test_no_bare_category_in_a_message(path):
    """The places of the report: a category goes into a text through `category_label`."""
    bare = []
    for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
        if not isinstance(node, ast.JoinedStr):
            continue
        parts = [ast.unparse(v.value) for v in node.values if isinstance(v, ast.FormattedValue)]
        text = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
        if "cat" in parts and ("₽" in text or " — " in text):
            bare.append((node.lineno, text))
    assert bare == []
