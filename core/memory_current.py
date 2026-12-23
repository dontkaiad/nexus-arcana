"""core/memory_current.py — the one definition of a current fact (ADR-0058 section 2, #423).

A fact is current when it is confirmed, not archived, still marked current, not erased, `valid_to` is empty or in the future, and no confirmed
fact replaces it. A SQL fragment, not a database view: a view over `memories` would block the `DROP COLUMN` of step 7 and of older downgrades.
The readers keep their own filters until step 7; `tests/test_memory_audience.py` pins this fragment to the rule."""
from __future__ import annotations


def current_sql(alias: str = "memories") -> str:
    """A boolean SQL expression over a row of `memories` (the table or its alias)."""
    a = alias + "." if alias else ""
    return (f"({a}review_status = 'confirmed' AND NOT {a}is_archived AND {a}is_current AND {a}fact_text <> '' "
            f"AND ({a}valid_to IS NULL OR {a}valid_to > CURRENT_DATE) "
            f"AND NOT EXISTS (SELECT 1 FROM memories n WHERE n.replaces_id = {a}id AND n.user_id = {a}user_id "
            f"AND n.review_status = 'confirmed' AND NOT n.is_archived))")
