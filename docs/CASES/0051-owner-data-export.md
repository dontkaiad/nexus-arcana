# ADR-0051 — One archive with all of the owner's data, and a restore into an empty database

- **Issue:** #386 (epic #377)
- **Status:** Accepted
- **Date:** 2026-12-18
- **Relates to:** ADR-0005 (memory storage), ADR-0008 (lookup tables), ADR-0014 (deploy and the database dump), ADR-0045 and ADR-0046 (Atelier tables)
- **Code conforms to:** `core/data_export.py`, `scripts/export_all.py`, `scripts/import_all.py`, `tests/test_data_export.py`
- Update this ADR in the same PR that changes how the set of exported tables is chosen or how a restore treats existing rows.

## Context

The only copy of the owner's data outside the live database is the nightly `pg_dump`. A dump restores a whole database, needs the same
Postgres major version and extension set, and is unreadable without it. The owner wants a copy she can open, search and keep in plain
files, and wants proof that the copy is complete, not a promise.

## Decision

A library `core/data_export.py` with two thin commands. The archive is a `tar.gz`: a JSON file per entity, a manifest, a Markdown summary of
memory by person. Restore goes into an empty database in one transaction, keeping ids and timestamps.

### How a table gets in

By classification of the **live schema**, never by a hand-kept list of "tables we export". Every base table is exactly one of: owner
(`user_id`), child (scoped through a parent), shared reference (only referenced rows), mixed (owner rows plus migration-seeded rows),
excluded (with a reason). A table in none of them makes the export fail with its name. A new table with `user_id` is exported with no code
change; a new table without it fails a test until someone classifies it. This turns "we forgot the new table" from a silent loss into a red
build.

### Postgres builds the JSON

Export is `to_jsonb(row)` aggregated by Postgres; import is `jsonb_populate_recordset` back into the table type. Types never pass through
Python: numeric scale, timestamptz with offset, `time`, arrays and nested jsonb round-trip as stored. The reading side parses numbers as
`Decimal` and writes them back with its own small serializer, so a number is never a float.

### Ids are kept

Restore keeps primary keys and timestamps, so foreign keys need no remapping and a second export of the restored database is byte-equal in
content to the first. That equality is the proof of completeness: the test and the `--check` flag compare every table row by row. Sequences
are advanced after the inserts.

### Safety

- Export runs in a read-only snapshot transaction; it cannot write.
- No row of another `user_id`; references are checked to be closed inside the export, otherwise it fails (a restore of such an archive
  could not work).
- Secrets: a column name that looks like a secret stops the export; a known one (`booking.token`, a guest's key to cancel a booking) is
  not exported and gets a fresh random value on import. Secrets inside free text are not detected.
- The file is created with mode 600 through a `.partial` name; a path inside the repository is refused; `--stdout` refuses a terminal.
- Import names its database explicitly (no environment fallback), refuses a non-empty database or another migration revision, and rolls
  back on any error.

## Alternatives rejected

- **Extend `pg_dump`:** it already exists and stays; it cannot be read, filtered by owner, or compared row by row.
- **A hand-kept list of tables:** drifts silently; the first forgotten table is lost data nobody notices.
- **ORM or SQLAlchemy models for the dump:** there is no single metadata object (tables are declared per domain), and typed Python rows
  would need a converter for every column type.
- **Renumber ids on import:** needs a remapping pass over every foreign key and breaks the equality proof; ids of an empty target are free
  anyway.
- **Export vectors:** large and derived from the text; rebuilt by the existing scripts.
- **Wire the nightly job here:** the nightly backup lives in the infrastructure repository and runs on the server; changing it is a
  separate change there. The archive is produced by `--stdout`, which fits its unit contract (`<unit>/<unit>_YYYY-MM-DD.tar.gz`).

## Consequences

- A restore needs a database at the same migration revision (run `alembic upgrade head` on the target first). A different revision is
  refused, not guessed.
- Pending, rejected and archived memory rows are in the archive and the summary, so it is a complete record, not only "what is visible".
- Derived data (vectors, the search index of sessions) is rebuilt after a restore by existing scripts.
- Rows with an empty or unknown `user_id` are not the owner's by definition and are not exported.
