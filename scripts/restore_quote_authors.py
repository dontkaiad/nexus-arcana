#!/usr/bin/env python3
"""scripts/restore_quote_authors.py — the author of a quote comes back to a fact the memory cleanup made (#544).

    python -m scripts.restore_quote_authors                  dry run (default): counts only, writes nothing
    python -m scripts.restore_quote_authors --examples 5     dry run plus five facts with their texts (for the owner's eyes only)
    python -m scripts.restore_quote_authors --apply          WRITES: only after the owner's «go apply» and a dump of `memories` + `fact_sources`
    python -m scripts.restore_quote_authors --undo           puts back ONLY what the last run wrote

Which facts: made by the cleanup, not archived, with a quote and an empty `quote_author` on the fact (the column the readers use). Where
the author comes from: the fact's own source rows and the facts it was made of (`merged_into` and the accepted cleanup cards, all the way
down), and only those whose quote is the same quote and that name one author. A quote that merely reads the same on an unrelated fact is not used.
What is written: `quote_author`, `source_platform`, `source_chat_id` on the fact and on its source rows with that quote, empty fields only.
No text, date or `updated_at` changes. A platform or a chat is written only when the originals agree on one.
"""
from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List, Optional

if "__file__" in globals():                       # the file can also be piped into `python -` for a dry run
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.data_paths import data_dir  # noqa: E402

RESULT_SOURCE = "memory_cleanup"
FIELDS = {"quote_author": "quote_author", "source_platform": "platform", "source_chat_id": "chat_id"}   # memories → fact_sources


def _engine():
    from core.db import get_engine
    return get_engine()


def _norm(value: Optional[str]) -> str:
    return " ".join((value or "").split()).lower()


def plan(conn) -> dict:
    """{"changes": [{id, user_id, values, rows}], "counts": {...}}; reads only."""
    facts = {r.id: r for r in conn.execute(text(
        "SELECT id, user_id, fact_text, source, source_quote, quote_author, source_platform, source_chat_id, merged_into, "
        "is_archived FROM memories"))}
    sources: Dict[int, List] = {}
    for r in conn.execute(text("SELECT id, fact_id, quote, quote_author, platform, chat_id FROM fact_sources ORDER BY id")):
        sources.setdefault(r.fact_id, []).append(r)
    made_of: Dict[int, set] = {}
    for r in facts.values():
        if r.merged_into:
            made_of.setdefault(r.merged_into, set()).add(r.id)
    # a split card links only its first part by `merged_into`: the other parts are known from the card
    for g in conn.execute(text("SELECT fact_ids, result_id, undo_state FROM memory_cleanup_groups WHERE status = 'accepted'")):
        state = g.undo_state if isinstance(g.undo_state, dict) else {}
        results = set(state.get("created") or []) | ({g.result_id} if g.result_id else set())
        for new in results:
            made_of.setdefault(new, set()).update(i for i in g.fact_ids if i != new)

    def originals(fact_id: int) -> set:
        seen, todo = set(), [fact_id]
        while todo:
            for i in made_of.get(todo.pop(), ()):
                if i not in seen and i != fact_id and i in facts:
                    seen.add(i)
                    todo.append(i)
        return seen

    def said(fact_id: int) -> List[tuple]:
        """(quote, author, platform, chat) of everything known about one fact."""
        r = facts[fact_id]
        out = [(_norm(r.source_quote), r.quote_author, r.source_platform, r.source_chat_id)]
        out += [(_norm(s.quote), s.quote_author, s.platform, s.chat_id) for s in sources.get(fact_id, [])]
        return out

    changes, counts = [], Counter()
    for r in sorted(facts.values(), key=lambda r: r.id):
        quote = _norm(r.source_quote)
        if r.source != RESULT_SOURCE or r.is_archived or not r.fact_text or not quote or r.quote_author:
            continue
        counts["without_author"] += 1
        same = [x for i in {r.id} | originals(r.id) if facts[i].user_id == r.user_id for x in said(i) if x[0] == quote and x[1]]
        authors = {x[1] for x in same}
        if len(authors) != 1:
            counts["ambiguous" if authors else "not_restorable"] += 1
            continue
        values = {"quote_author": authors.pop()}
        for column, position in (("source_platform", 2), ("source_chat_id", 3)):
            found = {x[position] for x in same if x[position]}
            if len(found) == 1 and not getattr(r, column):
                values[column] = found.pop()
        rows = [{"id": s.id, "set": [c for c in values if not getattr(s, FIELDS[c])]}
                for s in sources.get(r.id, []) if _norm(s.quote) == quote]
        counts["restored"] += 1
        counts["author_" + values["quote_author"]] += 1
        counts["with_platform"] += "source_platform" in values
        counts["with_chat"] += "source_chat_id" in values
        counts["source_rows"] += len(rows)
        changes.append({"id": r.id, "user_id": r.user_id, "values": values, "rows": rows,
                        "fact": r.fact_text, "quote": r.source_quote})
    return {"changes": changes, "counts": dict(counts)}


def _manifest_dir() -> str:
    return data_dir()


def _write_manifest(changes: List[dict]) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"restore_quote_authors_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump([{k: c[k] for k in ("id", "values", "rows")} for c in changes], fh)       # no text of a fact on disk
    return path


def apply() -> dict:
    manifest = None
    try:
        with _engine().begin() as conn:
            p = plan(conn)
            for change in p["changes"]:
                for column, value in change["values"].items():
                    conn.execute(text(f"UPDATE memories SET {column} = :v WHERE id = :i AND user_id = :u AND {column} IS NULL"),
                                 {"v": value, "i": change["id"], "u": change["user_id"]})
                for row in change["rows"]:
                    for column in row["set"]:
                        conn.execute(text(f"UPDATE fact_sources SET {FIELDS[column]} = :v WHERE id = :i AND {FIELDS[column]} IS NULL"),
                                     {"v": change["values"][column], "i": row["id"]})
            manifest = _write_manifest(p["changes"]) if p["changes"] else None          # before the commit: no manifest, no change
    except Exception:
        if manifest and os.path.exists(manifest):
            os.remove(manifest)
        raise
    p["manifest"] = manifest
    return p


def verify(changes: List[dict]) -> tuple:
    """Every planned fact read back: (matched, not matched). A fact matches when its columns and its source rows hold what was planned."""
    same = diff = 0
    with _engine().connect() as conn:
        for change in changes:
            fact = conn.execute(text("SELECT quote_author, source_platform, source_chat_id FROM memories WHERE id = :i"),
                                {"i": change["id"]}).first()
            ok = fact is not None and all(getattr(fact, c) == v for c, v in change["values"].items())
            for row in change["rows"]:
                got = conn.execute(text("SELECT quote_author, platform, chat_id FROM fact_sources WHERE id = :i"), {"i": row["id"]}).first()
                ok = ok and got is not None and all(getattr(got, FIELDS[c]) == change["values"][c] for c in row["set"])
            same, diff = same + ok, diff + (not ok)
    return same, diff


def undo() -> int:
    files = sorted(glob.glob(os.path.join(_manifest_dir(), "restore_quote_authors_*.json")))
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    with open(files[-1], encoding="utf-8") as fh:
        changes = json.load(fh)
    with _engine().begin() as conn:
        for change in changes:
            for column, value in change["values"].items():        # a value edited since then stays
                conn.execute(text(f"UPDATE memories SET {column} = NULL WHERE id = :i AND {column} = :v"), {"i": change["id"], "v": value})
            for row in change["rows"]:
                for column in row["set"]:
                    conn.execute(text(f"UPDATE fact_sources SET {FIELDS[column]} = NULL WHERE id = :i AND {FIELDS[column]} = :v"),
                                 {"i": row["id"], "v": change["values"][column]})
    os.rename(files[-1], files[-1] + ".undone")
    return len(changes)


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Restore the authors of quotes on facts made by the memory cleanup.")
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="put back what the last run wrote")
    ap.add_argument("--examples", type=int, default=0, help="print N facts with their texts (dry run only)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    if a.undo:
        print(f"откачено фактов: {undo()}")
        return 0
    if a.apply:
        p = apply()
    else:
        with _engine().connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            p = plan(conn)
    print(" ".join(f"{k}={v}" for k, v in sorted(p["counts"].items())))
    if a.apply:
        print(f"манифест для отката: {os.path.basename(p['manifest'] or '') or 'не нужен'}")
        same, diff = verify(p["changes"])
        print(f"сверка после записи: совпало {same}, не совпало {diff}")
        return 1 if diff else 0
    else:
        print("пробный прогон: ничего не записано")
        step = max(1, len(p["changes"]) // max(1, a.examples))
        for c in p["changes"][::step][:a.examples]:
            print(f"#{c['id']} [{c['values']['quote_author']}, {c['values'].get('source_platform', '—')}] {c['fact']} || «{c['quote']}»")
    return 0


if __name__ == "__main__":
    sys.exit(main())
