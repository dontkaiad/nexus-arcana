#!/usr/bin/env python3
"""scripts/export_all.py — one archive (tar.gz) with all data of one owner: JSON per entity, a manifest with row counts,
a Markdown summary of memory by person. The database is only read. Issue #386, ADR-0051, spec docs/specs/EXPORT.md.

Usage (one of --user-id / --tg-id; DATABASE_URL from the environment or --database-url):
    python -m scripts.export_all --tg-id 123 --out ~/backups/nexus_export/nexus_export_2026-12-18.tar.gz
    python -m scripts.export_all --user-id U --stdout > archive.tar.gz        # for a pipe (docker exec ... > file on the host)

--media  also put the original photo files into the archive (core/export_media.py). Off by default: it reads every photo
         from the storage the first time. --media-cache keeps them between runs (default: EXPORT_MEDIA_CACHE, else
         /app/media_cache when it exists, else a temporary folder). Exit code 3: the archive is written, some photos are
         missing from it (listed in its manifest, one alert with the number).

The archive holds private data: the file is created with mode 600 and a path inside the repository is refused. A summary with
numbers only goes to stderr.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _inside_repo(path: str) -> bool:
    real, root = os.path.realpath(path), os.path.realpath(ROOT)
    return real == root or real.startswith(root + os.sep)


MISSING_EXIT = 3
DEFAULT_CACHE = "/app/media_cache"


def _alert(missing: int) -> None:
    """One ops alert with a number. No names, no ids: among the photos are those of clients."""
    try:
        from core import ops_alert
        asyncio.run(ops_alert.send_alert("nexus", "🟡", "выгрузка", "Не все фото попали в архив",
                                         f"Не прочитано фото: {missing}. Список в манифесте архива."))
    except Exception as e:  # noqa: BLE001 — the archive is written; an alert that fails changes nothing
        logging.getLogger("export_all").warning("export alert failed: %s", type(e).__name__)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--user-id")
    who.add_argument("--tg-id", type=int)
    out = ap.add_mutually_exclusive_group(required=True)
    out.add_argument("--out", help="archive path (mode 600; not inside the repository)")
    out.add_argument("--stdout", action="store_true", help="write the archive to stdout")
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    ap.add_argument("--media", action="store_true", help="put the original photo files into the archive")
    ap.add_argument("--media-cache", help="folder that keeps the downloaded photos between runs")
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

    logging.getLogger("httpx").setLevel(logging.WARNING)          # its request lines carry photo addresses
    scratch = None
    media = {}
    if a.media:
        cache = a.media_cache or os.environ.get("EXPORT_MEDIA_CACHE") or (DEFAULT_CACHE if os.path.isdir(DEFAULT_CACHE) else "")
        if cache and _inside_repo(cache) and not cache.startswith(DEFAULT_CACHE):
            print("ERROR: the photos are private data, do not keep them inside the repository", file=sys.stderr)
            return 2
        if not cache:
            scratch = tempfile.TemporaryDirectory(prefix="export_media_")
            cache = scratch.name
        media = {"media_cache": cache}
        if a.out:
            media["archive_dir"] = os.path.dirname(os.path.abspath(a.out))
    engine = create_engine(a.database_url, pool_pre_ping=True)
    try:
        uid = a.user_id
        if a.tg_id is not None:
            with engine.connect() as conn:
                uid = resolve_user_id(conn, a.tg_id)
        if a.stdout:
            summary = export_archive(engine, uid, sys.stdout.buffer, **media)
            sys.stdout.buffer.flush()
        else:
            os.umask(0o077)
            tmp = a.out + ".partial"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    summary = export_archive(engine, uid, f, **media)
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
        if scratch:
            scratch.cleanup()
    print("rows per entity:", ", ".join(f"{e}={n}" for e, n in sorted(summary["entities"].items())), file=sys.stderr)
    print("rows per table:", ", ".join(f"{t}={n}" for t, n in summary["tables"].items() if n), file=sys.stderr)
    print("not exported (reason in the manifest):", ", ".join(sorted(summary["excluded"])), file=sys.stderr)
    if a.media:
        m = summary["media"]
        print("photos:", ", ".join(f"{d}={v['files']} ({v['bytes'] / 2**20:.1f} MB)" for d, v in sorted(m["domains"].items())) or "none",
              f"| missing: {m['missing']}", file=sys.stderr)
        if m["missing"]:
            _alert(m["missing"])
            return MISSING_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
