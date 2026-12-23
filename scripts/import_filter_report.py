"""scripts/import_filter_report.py — how many facts already imported from chats the filter of #489 would have refused. READ ONLY.

It never writes, never prints a text, a quote, a name or an id: only numbers, by group, by status and by reason
(`core/import_filters.py`). Nothing is deleted or changed; the owner decides from the numbers.

  docker exec nexus-bot python -m scripts.import_filter_report [--user-id ID]

Groups: `exports` (Claude, ChatGPT, document imports: `core.memory_import.SOURCES`) and `people_chats` (the facts of the people
import from Telegram / VK chats: `source = 'auto'` with a platform on the first source row). Archived facts are not counted.
The quote is the first source row of the fact, the one the import saw. A fact whose first source has no quote is counted as `no_quote`.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core import import_filters  # noqa: E402
from core.memory_import import SOURCES  # noqa: E402

_SQL = """
SELECT CASE WHEN m.source = ANY(:sources) THEN 'exports' ELSE 'people_chats' END AS grp,
       COALESCE(st.code, '?') AS status, m.fact_text AS fact,
       (SELECT fs.quote FROM fact_sources fs WHERE fs.fact_id = m.id ORDER BY fs.id LIMIT 1) AS quote
FROM memories m LEFT JOIN memory_statuses st ON st.id = m.status_id
WHERE COALESCE(st.code, '') <> 'archived' AND m.fact_text <> ''
  AND (:uid IS NULL OR m.user_id = :uid)
  AND (m.source = ANY(:sources)
       OR (m.source = 'auto' AND (SELECT fs.platform FROM fact_sources fs WHERE fs.fact_id = m.id ORDER BY fs.id LIMIT 1) IS NOT NULL))
"""


def count(conn, user_id: Optional[str] = None) -> Dict[str, Dict[str, Counter]]:
    """{group: {status: Counter(total, <reason>…)}} — numbers only."""
    out: Dict[str, Dict[str, Counter]] = {}
    for r in conn.execute(text(_SQL), {"sources": list(SOURCES), "uid": user_id}):
        c = out.setdefault(r.grp, {}).setdefault(r.status, Counter())
        c["total"] += 1
        reason = import_filters.drop_reason(r.fact, r.quote or "")
        if reason:
            c[reason] += 1
    return out


def render(data: Dict[str, Dict[str, Counter]]) -> List[str]:
    lines: List[str] = []
    grand: Counter = Counter()
    for grp in sorted(data):
        lines.append(f"{grp}:")
        for status in sorted(data[grp]):
            c = data[grp][status]
            grand.update(c)
            lines.append(f"  {status}: всего {c['total']}, фильтр отсёк бы {sum(c[r] for r in import_filters.REASONS)} ("
                         + ", ".join(f"{r}: {c[r]}" for r in import_filters.REASONS) + ")")
    lines.append(f"итого: всего {grand['total']}, фильтр отсёк бы {sum(grand[r] for r in import_filters.REASONS)} ("
                 + ", ".join(f"{r}: {grand[r]}" for r in import_filters.REASONS) + ")")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user-id", help="one owner; by default all")
    a = ap.parse_args(argv)
    from core.db import get_engine

    with get_engine().connect() as conn:
        print("\n".join(render(count(conn, a.user_id))))
    print("READ ONLY: ничего не записано и не удалено.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
