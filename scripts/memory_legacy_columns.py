"""Counts the places in the code that touch the OLD columns of `memories` (ADR-0058 section 7, #425). Read only.

The old columns stay until the last step of the memory model. Until then the number of places that use them must not grow:
`tests/test_memory_legacy_columns_guard.py` compares this count, file by file, with `tests/memory_legacy_columns_baseline.json`.
A new place that reads or writes an old column fails the test with a hint about what to use instead.

  python -m scripts.memory_legacy_columns            print the count per column and file (numbers only)
  python -m scripts.memory_legacy_columns --write    rewrite the baseline from the code as it is now. Do this only when a place
                                                     went away (the baseline goes down); a baseline that goes UP needs a reason in the PR.

What counts, per file of the code (not tests, not migrations); the generic column names only in a file that mentions memory at all (the text
`memor` anywhere: an import, a name), the names no other table has (`UNGATED`: the flags, `cat_block`, the marks, the mention columns) in every file:
  • `memories.c.<col>` and `memories.<col>`;
  • an SQL statement (one that starts with FROM, JOIN, UPDATE or an insert, on the table of facts) that names the column, from its `SELECT` list to the end: one per statement and column;
  • an attribute `.<col>` (a row or a `Memory` object) not already counted above;
  • a keyword `col=` (`.values(is_archived=True)`, `add(person_id=3)`) and the name as a quoted literal anywhere: `row["category"]`,
    `.get("scope")`, `getattr(m, "review_status", None)`, `{"cat_id": 1}`, a tuple of names, `_direct_rows("person_id", 3)`.
Not seen: a column named by a variable (`getattr(m, name)`), a `SELECT *`, and a statement built from pieces in several places.
`key_name` and `related_to` are not counted: what replaces them is decided later (#425). The count is a ratchet, not a proof: a word such
as `category` of another table in a file that also mentions `memories` is in the baseline from day one, and only growth fails.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Dict, Iterator, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE_DIRS = ("core", "nexus", "arcana", "miniapp/backend", "scripts", "tools", "zarya", "evals")
BASELINE = os.path.join(ROOT, "tests", "memory_legacy_columns_baseline.json")
# the two tools of this check name the old columns on purpose (one counts them, one reconciles them with the new ones); both go with the columns
EXEMPT = ("scripts/memory_legacy_columns.py", "scripts/memory_reconcile.py")

# column → what to read or write instead (shown by the guard when a new place appears)
INSTEAD: Dict[str, str] = {
    "review_status": "`status_id` / the status lookup; a current fact is `core.memory_current.current_sql()`",
    "is_current": "`core.memory_current.current_sql()`: one definition of a current fact (status, replacement, `valid_to`)",
    "is_archived": "`status_id` (code `archived`) / `core.memory_current.current_sql()`",
    "person_id": "`subject_id` (the subject of a person; `subjects`, ADR-0058 section 1)",
    "cat_id": "`subject_id` (the subject of a cat)",
    "related_person_id": "`related_subject_id`",
    "category": "`section_id` → section → topic (`memory_sections`, `memory_topics`)",
    "scope": "the reader's key (ADR-0058 section 4) and the topic of the section; a fact has no scope any more",
    "cat_block": "`section_id` of the cat topics (`cat_care`, `cat_health`, …) and `core.cat_blocks` for the sitter",
    "source_quote": "`fact_sources.quote`",
    "source_chat_id": "`fact_sources.chat_id`",
    "source_message_date": "`fact_sources.message_date`",
    "source_platform": "`fact_sources.platform`",
    "quote_author": "`fact_sources.quote_author`",
    "import_sources": "`fact_sources.import_batch`",
    "mention_count": "the number of `fact_sources` rows of the fact",
    "first_mention_date": "the earliest `fact_sources.message_date` of the fact",
    "last_mention_date": "the latest `fact_sources.message_date` of the fact",
    "merged_into": "`replaces_id` / a decided card of `memory_proposals`",
    "similar_to": "a card of `memory_proposals` (kind `similar`)",
    "cleanup_mark": "a card of `memory_proposals` (kind `cleanup`)",
}
COLUMNS = tuple(INSTEAD)
# a file that deals with memory at all: the word anywhere (an import of `core.memory`, `pg_memory_repo`, a path, a name); a file that reads
# facts through a repo never says `memories`, yet it reads `r.category` or `row["person_id"]`
_MEM = re.compile(r"memor", re.IGNORECASE)
# columns that mean `memories` wherever they appear (no other table has them): counted in EVERY file, memory-word or not. A card reader that
# takes `f["review_status"]` from a repo list never says `memor`. The generic words (`category`, `scope`, `person_id`, `cat_id`, `source_*`)
# belong to other tables too and are counted only in files that mention memory.
UNGATED = frozenset({"review_status", "is_current", "is_archived", "cat_block", "merged_into", "similar_to", "cleanup_mark",
                     "import_sources", "mention_count", "first_mention_date", "last_mention_date"})
_START = re.compile(r"(?:FROM|JOIN|UPDATE|INSERT\s+INTO)\s+(?:memories\b|\{TABLE_MEMORIES\})")
_ALT = "|".join(COLUMNS)
_QUALIFIED = re.compile(rf"\bmemories\.(?:c\.)?({_ALT})\b")
_ATTR = re.compile(rf"\.({_ALT})\b")
# `col=` (a keyword: `.values(is_archived=True)`) and the name as a quoted literal anywhere: `row["category"]`, `.get("scope")`,
# `getattr(m, "review_status", None)`, `{"cat_id": 1}`, a tuple of names, `_direct_rows("person_id", 3)`
_KEYED = re.compile(rf"""(?<![\w.])({_ALT})\s*=(?!=)|["']({_ALT})["']""")
_WORD = {c: re.compile(rf"\b{c}\b") for c in COLUMNS}


def code_files() -> Iterator[str]:
    for d in CODE_DIRS:
        for base, dirs, files in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x not in ("__pycache__", "node_modules", ".venv", ".venv312")]
            for f in files:
                path = os.path.join(base, f)
                if f.endswith(".py") and os.path.relpath(path, ROOT).replace(os.sep, "/") not in EXEMPT:
                    yield path


def count_text(text: str) -> Dict[str, int]:
    """{column: places} in one file's text."""
    if not _MEM.search(text):
        return {c: n for c, n in _count(text).items() if c in UNGATED}
    return _count(text)


def _count(text: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for m in _QUALIFIED.finditer(text):
        out[m.group(1)] = out.get(m.group(1), 0) + 1
    blanked = _QUALIFIED.sub(lambda m: " " * len(m.group(0)), text)
    spans = []
    for m in _START.finditer(text):
        ends = [x for x in (text.find('"""', m.end()), text.find('")', m.end())) if x != -1]
        head = text[max(0, m.start() - 800): m.start()]
        for cut in ('"""', '")'):                       # the SELECT list of THIS statement, not of the one before it
            if cut in head:
                head = head[head.rfind(cut) + len(cut):]
        sel = head.rfind("SELECT")
        start = m.start() - (len(head) - sel) if sel != -1 else m.start()
        window = text[start: (min(ends) if ends else m.start() + 1500)][:3300]
        spans.append((start, start + len(window)))
        for c, rx in _WORD.items():
            if rx.search(window):
                out[c] = out.get(c, 0) + 1
    for m in _ATTR.finditer(blanked):
        out[m.group(1)] = out.get(m.group(1), 0) + 1
    for a, b in spans:                                   # a comparison inside an SQL statement is that statement's count, not a keyword
        blanked = blanked[:a] + " " * (b - a) + blanked[b:]
    for m in _KEYED.finditer(blanked):
        col = next(g for g in m.groups() if g)
        out[col] = out.get(col, 0) + 1
    return out


def count_all() -> Dict[str, Dict[str, int]]:
    res: Dict[str, Dict[str, int]] = {}
    for path in sorted(code_files()):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            c = count_text(fh.read())
        if c:
            res[os.path.relpath(path, ROOT).replace(os.sep, "/")] = dict(sorted(c.items()))
    return res


def load_baseline() -> Dict[str, Dict[str, int]]:
    with open(BASELINE, encoding="utf-8") as fh:
        return json.load(fh)


def growth(now: Dict[str, Dict[str, int]], base: Dict[str, Dict[str, int]]) -> List[Tuple[str, str, int, int]]:
    """[(file, column, now, baseline)] for every place where the count went UP (a new file counts from 0)."""
    return [(f, c, n, base.get(f, {}).get(c, 0)) for f, cols in sorted(now.items()) for c, n in sorted(cols.items())
            if n > base.get(f, {}).get(c, 0)]


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="rewrite the baseline from the code as it is now")
    a = ap.parse_args(argv)
    now = count_all()
    if a.write:
        with open(BASELINE, "w", encoding="utf-8") as fh:
            json.dump(now, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        print(f"baseline written: {len(now)} files, {sum(sum(c.values()) for c in now.values())} places")
        return 0
    totals: Dict[str, int] = {}
    for cols in now.values():
        for c, n in cols.items():
            totals[c] = totals.get(c, 0) + n
    for c in COLUMNS:
        print(f"{c}: {totals.get(c, 0)} places in {sum(1 for v in now.values() if c in v)} files")
    grew = growth(now, load_baseline())
    print(f"grown against the baseline: {len(grew)}")
    return 1 if grew else 0


if __name__ == "__main__":
    sys.exit(main())
