"""tests/test_memory_legacy_columns_guard.py — the number of places that touch the OLD columns of `memories` does not grow (#425).

The old columns stay until the last step of the memory model (ADR-0058 section 7). Today's places are in
`tests/memory_legacy_columns_baseline.json` (file → column → count). A NEW place fails this test with a hint about what to use instead.
The counter and its rules: `scripts/memory_legacy_columns.py`. No database."""
from __future__ import annotations

import pytest

from scripts import memory_legacy_columns as g


def _message(grew) -> str:
    lines = ["a new place touches an old column of `memories` (the count went up against tests/memory_legacy_columns_baseline.json):"]
    for f, c, now, base in grew:
        lines.append(f"  {f}: `{c}` {base} → {now}.  Use instead: {g.INSTEAD[c]}")
    lines.append("If the word is NOT the column of `memories` (another table), say so in the PR and regenerate the baseline with "
                 "`python -m scripts.memory_legacy_columns --write`; a baseline that goes up needs a reason in the PR.")
    return "\n".join(lines)


def test_no_new_place_touches_an_old_column():
    grew = g.growth(g.count_all(), g.load_baseline())
    assert not grew, _message(grew)


def test_the_baseline_has_no_unknown_column_and_is_sorted_json():
    base = g.load_baseline()
    assert base and all(set(cols) <= set(g.COLUMNS) for cols in base.values())
    assert all(n > 0 for cols in base.values() for n in cols.values())


def test_a_new_file_and_a_new_column_in_an_old_file_both_fail_with_the_hint():
    base = {"core/old.py": {"category": 2}}
    now = {"core/old.py": {"category": 2, "is_archived": 1}, "core/new.py": {"person_id": 3}, "core/gone.py": {}}
    grew = g.growth(now, base)
    assert grew == [("core/new.py", "person_id", 3, 0), ("core/old.py", "is_archived", 1, 0)]
    text = _message(grew)
    assert "subject_id" in text and "current_sql" in text and "core/new.py" in text
    assert g.growth({"core/old.py": {"category": 1}}, base) == []          # a place that went away is not a failure


@pytest.mark.parametrize("src,want", [
    ("from x import memories\nq = select(memories.c.category).where(memories.c.is_archived.is_(False))",
     {"category": 1, "is_archived": 1}),
    ('sa.text("SELECT id FROM memories WHERE review_status = \'confirmed\' AND person_id = 1")\n',
     {"review_status": 1, "person_id": 1}),
    ("def f(m: Memory):\n    return m.category, m.scope, row.cat_id\n", {"category": 1, "scope": 1, "cat_id": 1}),
    ("x = other.category   # an unrelated file\n", {}),
    # a card reader that takes the flags from a repo list says nothing about memory, and is still a reader of the old flags
    ('ok = [f for f in facts if f["review_status"] == "confirmed" and f["is_current"] is not False and f.get("category")]\n',
     {"review_status": 1, "is_current": 1}),
    ("from core.repos import pg_memory_repo\nrows = pg_memory_repo.load()\nx = [r.category for r in rows if r.person_id]\n",
     {"category": 1, "person_id": 1}),                                          # a file that reads facts through a repo never says `memories`
    ("memories = 1\nx = key_name + related_to\n", {}),                       # undecided columns are not counted
    # the forms a writer uses: keywords, dict keys, a SELECT list before FROM
    ("memories.update().values(is_archived=True, cat_block='x')\n", {"is_archived": 1, "cat_block": 1}),
    ("add_memory(text, person_id=3, category='c', review_status='pending')  # Memory\n",
     {"person_id": 1, "category": 1, "review_status": 1}),
    ("row = r[\"category\"]; v = d.get('scope'); e = {\"cat_id\": 1}  # Memory\n", {"category": 1, "scope": 1, "cat_id": 1}),
    ('sa.text("SELECT id, category, person_id FROM memories WHERE user_id = :u")\n', {"category": 1, "person_id": 1}),
    # a name as a literal in getattr: the row converter of the memory repo does exactly this
    ('ok = getattr(m, "review_status", "confirmed") != "rejected" and not getattr(m, "is_archived", False)\n',
     {"review_status": 1, "is_archived": 1}),
    ('_COLS = ("category", "scope", "cat_block")  # Memory\n', {"category": 1, "scope": 1, "cat_block": 1}),
    ('rows = _direct_rows("person_id", 3)  # Memory\n', {"person_id": 1}),
    ('q = f"SELECT id, category FROM {TABLE_MEMORIES} WHERE x = 1"\n', {"category": 1}),     # the table named by a constant
    ('a = sa.text("SELECT id FROM people")\nb = sa.text("SELECT id FROM memories WHERE x = 1")\n', {}),   # not the other statement's list
    ('a = text("SELECT category FROM people")\nb = text("SELECT id FROM memories")\n', {}),
    ('x = a == b\nmemories\nif person_id == 3: pass\n', {}),                    # a comparison is not a keyword
])
def test_the_counter_sees_the_three_ways_a_column_is_touched(src, want):
    assert g.count_text(src) == want
