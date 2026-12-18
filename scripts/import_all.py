#!/usr/bin/env python3
"""scripts/import_all.py — restore an archive made by scripts/export_all.py into an EMPTY database of the same migration revision.
One transaction; a database that already has owner rows is refused. Ids and timestamps are kept. Issue #386, ADR-0051.

Usage (the database is always named explicitly, never taken from the environment):
    python -m scripts.import_all ARCHIVE --database-url postgresql+psycopg2://user:pass@host/db [--dry-run] [--check]

--dry-run   do everything and roll back (checks that the archive can be restored).
--check     after the import export the data again and compare with the archive (nothing equal to a single row is a failure).
Vectors are not archived: re-embed afterwards with scripts/migrate_memory_embeddings.py. Only numbers are printed.
"""
from __future__ import annotations

import argparse
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("archive")
    ap.add_argument("--database-url", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if a.check and a.dry_run:
        print("ERROR: --check needs a real import (a dry run leaves nothing to compare)", file=sys.stderr)
        return 2

    from sqlalchemy import create_engine
    from core.data_export import ArchiveImportError, ExportError, compare_archives, export_archive, import_archive, read_archive

    engine = create_engine(a.database_url)
    try:
        manifest, _, _ = read_archive(a.archive)
        counts = import_archive(engine, a.archive, dry_run=a.dry_run)
        print(("dry run (rolled back)" if a.dry_run else "imported"), "rows per table:",
              ", ".join(f"{t}={n}" for t, n in counts.items() if n), file=sys.stderr)
        if a.check:
            buf = io.BytesIO()
            export_archive(engine, manifest["user_id"], buf)
            buf.seek(0)
            diffs = compare_archives(a.archive, buf)
            if diffs:
                print("CHECK FAILED:", *diffs, sep="\n  ", file=sys.stderr)
                return 1
            print("check: the second export equals the archive (all tables, rows and the memory summary)", file=sys.stderr)
    except (ArchiveImportError, ExportError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
