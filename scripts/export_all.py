#!/usr/bin/env python3
"""scripts/export_all.py — one archive (tar.gz) with all data of one owner: JSON per entity, a manifest with row counts,
a Markdown summary of memory by person. The database is only read. Issue #386, ADR-0051, spec docs/specs/EXPORT.md.

Usage (one of --user-id / --tg-id; DATABASE_URL from the environment or --database-url):
    python -m scripts.export_all --tg-id 123 --out ~/backups/nexus_export/nexus_export_2026-12-18.tar.gz
    python -m scripts.export_all --user-id U --stdout > archive.tar.gz        # for a pipe (docker exec ... > file on the host)

The archive holds private data: the file is created with mode 600 and a path inside the repository is refused. A summary with
numbers only goes to stderr.
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _inside_repo(path: str) -> bool:
    real, root = os.path.realpath(path), os.path.realpath(ROOT)
    return real == root or real.startswith(root + os.sep)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    out = ap.add_mutually_exclusive_group(required=True)
    out.add_argument("--out", help="archive path (mode 600; not inside the repository)")
    out.add_argument("--stdout", action="store_true", help="write the archive to stdout")
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    a = ap.parse_args(argv)
    if not a.database_url:
        print("ERROR: no DATABASE_URL", file=sys.stderr)
        return 2
    if a.out and _inside_repo(a.out):
        print("ERROR: the archive holds private data, do not write it inside the repository", file=sys.stderr)
        return 2
    if a.stdout and sys.stdout.isatty():
        print("ERROR: refusing to write a binary archive to a terminal", file=sys.stderr)
        return 2

    from sqlalchemy import create_engine
    from core.data_export import ExportError, export_archive, resolve_user_id

    engine = create_engine(a.database_url, pool_pre_ping=True)
    try:
        uid = a.user_id
        if a.tg_id is not None:
            with engine.connect() as conn:
                uid = resolve_user_id(conn, a.tg_id)
        if a.stdout:
            summary = export_archive(engine, uid, sys.stdout.buffer)
            sys.stdout.buffer.flush()
        else:
            os.umask(0o077)
            tmp = a.out + ".partial"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    summary = export_archive(engine, uid, f)
                os.chmod(tmp, 0o600)
                os.replace(tmp, a.out)
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
    except ExportError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print("rows per entity:", ", ".join(f"{e}={n}" for e, n in sorted(summary["entities"].items())), file=sys.stderr)
    print("rows per table:", ", ".join(f"{t}={n}" for t, n in summary["tables"].items() if n), file=sys.stderr)
    print("not exported (reason in the manifest):", ", ".join(sorted(summary["excluded"])), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
