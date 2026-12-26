#!/usr/bin/env python3
"""scripts/import_all.py — restore an archive made by scripts/export_all.py into an EMPTY database of the same migration revision.
One transaction; a database that already has owner rows is refused. Ids and timestamps are kept. Issue #386, ADR-0051.

Usage (the database is always named explicitly, never taken from the environment):
    python -m scripts.import_all ARCHIVE --database-url postgresql+psycopg2://user:pass@host/db [--dry-run] [--check]

--dry-run   do everything and roll back (checks that the archive can be restored).
--check     after the import export the data again and compare with the archive (nothing equal to a single row is a failure).
--media-dir DIR       extract the photo files of the archive into DIR, their sha256 checked. Rows keep their addresses.
--media-upload        with --media-dir: after the import upload the files of cats and Arcana to the file storage
                      (CLOUDINARY_URL) and point the rows at the new addresses.
--upload-only         with --media-dir: no import, only the upload into the already restored database. For a run whose
                      upload failed; files already uploaded are passed over.
Vectors are not archived: re-embed afterwards with scripts/migrate_memory_embeddings.py. Only numbers are printed.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _inside_repo(path: str) -> bool:
    real, root = os.path.realpath(path), os.path.realpath(ROOT)
    return real == root or real.startswith(root + os.sep)


def _upload(content: bytes, filename: str, folder: str):
    from core.cloudinary_client import cloudinary_upload
    return asyncio.run(cloudinary_upload(content, filename, folder=folder))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("archive")
    ap.add_argument("--database-url", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--media-dir")
    ap.add_argument("--media-upload", action="store_true")
    ap.add_argument("--upload-only", action="store_true")
    a = ap.parse_args(argv)
    if a.check and a.dry_run:
        print("ERROR: --check needs a real import (a dry run leaves nothing to compare)", file=sys.stderr)
        return 2
    if (a.media_upload or a.upload_only) and (a.dry_run or not a.media_dir):
        print("ERROR: the upload needs --media-dir and a real database", file=sys.stderr)
        return 2
    if a.media_upload or a.upload_only:
        from core import cloudinary_client
        if not cloudinary_client._config():                      # found before the import, not after it
            print("ERROR: the file storage is not configured (CLOUDINARY_URL)", file=sys.stderr)
            return 2
    if a.media_dir and _inside_repo(a.media_dir):
        print("ERROR: the photos are private data, do not put them inside the repository", file=sys.stderr)
        return 2

    from sqlalchemy import create_engine
    from core.data_export import ArchiveImportError, ExportError, compare_archives, export_archive, extract_media, import_archive, read_archive

    engine = create_engine(a.database_url)
    try:
        manifest, _, _ = read_archive(a.archive)
        if not a.upload_only:
            counts = import_archive(engine, a.archive, dry_run=a.dry_run)
            print(("dry run (rolled back)" if a.dry_run else "imported"), "rows per table:",
                  ", ".join(f"{t}={n}" for t, n in counts.items() if n), file=sys.stderr)
        if a.check and not a.upload_only:
            buf = io.BytesIO()
            export_archive(engine, manifest["user_id"], buf)
            buf.seek(0)
            diffs = compare_archives(a.archive, buf)
            if diffs:
                print("CHECK FAILED:", *diffs, sep="\n  ", file=sys.stderr)
                return 1
            print("check: the second export equals the archive (all tables, rows and the memory summary)", file=sys.stderr)
        if a.media_dir:
            print("photo files extracted:", extract_media(a.archive, a.media_dir), file=sys.stderr)
        if a.media_upload or a.upload_only:
            from core import export_media
            done, failed = export_media.upload_back(engine, manifest, a.media_dir, _upload)
            print(f"photos uploaded: {done}, not uploaded (rows keep the old address): {failed}", file=sys.stderr)
            if failed:
                return 1
    except (ArchiveImportError, ExportError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
