# EXPORT — contract of the owner data archive

Code conforms to: `b9d3e716` (+ this change: #386, ADR-0051). Update this spec in the same PR that changes the archive format, the table
classification, or the restore rules.

> Contract, not snapshot. It describes what the archive guarantees and how a table gets into it. Which tables exist, and which are listed
> in each class, is owned by `core/data_export.py`; this document does not restate them.

## Purpose

One command makes a readable copy of everything that belongs to one owner (`user_id`), independent of the database dump tooling. A second
command restores that copy into an empty database. The archive is private data: it is never written inside the repository.

## Commands

- `python -m scripts.export_all (--user-id U | --tg-id N) (--out PATH | --stdout) [--database-url URL]` — the database is only read (one
  `REPEATABLE READ, READ ONLY` snapshot for all tables). `--out` writes `PATH.partial` with mode 600 and renames it; a path inside the
  repository is refused. `--stdout` is for `docker exec … > file` on a host. A summary with numbers only goes to stderr.
- `python -m scripts.import_all ARCHIVE --database-url URL [--dry-run] [--check]` — the database is always named explicitly, never taken from
  the environment. `--dry-run` rolls back. `--check` exports again after the import and compares with the archive.

`--media` (export) adds the original photo files; `--media-cache DIR` says where they are kept between runs (else
`EXPORT_MEDIA_CACHE`, else `/app/media_cache`, else a temporary folder). Exit code 3: the archive is written and some photos
are missing from it. `--media-dir DIR [--media-upload]` (import) extracts them and can upload them to a storage; `--upload-only` repeats a
failed upload.

## Archive

A `tar.gz` with:

| File | Content |
|---|---|
| `manifest.json` | format version, migration revision, `user_id`, export time, per table: rows, class, entity, dropped columns; excluded tables with the reason; insertion order; SHA-256 of every other file |
| `json/<entity>.json` | `{"entity": …, "tables": {table: [row, …]}}`; one file per entity (memory, people, cats, tasks, works, notes, lists, finance, arcana, booking, identity, reference, other) |
| `media/<domain>/<id>.<ext>` | only with `--media`: the original photo files of cats, Arcana and the Atelier; the manifest lists each with size, SHA-256 and rows, and the ones that could not be read ([ADR-0051](../CASES/0051-owner-data-export.md)) |
| `memory_by_person.md` | memory grouped by person, cat, or "no binding", then by review status, for reading |

A row is the `to_jsonb` of the table row, built by Postgres, so numbers keep their scale, and dates, arrays and jsonb round-trip as they are.
Rows are ordered by primary key. Memory is exported with **all** review states and with its person, cat, source and merge fields.

## Which tables are exported

The set comes from the live schema, not from a hand-kept list. Every base table falls into exactly one class (`classify` in
`core/data_export.py`); a table in none of them makes the export fail:

- **owner** — has `user_id`; rows with the owner's `user_id`. A new table with `user_id` is exported without any change.
- **child** — no `user_id`; rows reached through a parent row of the owner (`CHILDREN`: column and parent table, joined with OR).
- **shared** — reference rows with no owner (`SHARED`); only the rows the owner's rows point to are exported. Their creation stamps are not
  exported (they are the install time of a database, not owner data).
- **mixed** — has `user_id` but some rows are seeded by a migration for everyone (`MIXED`): the owner's rows plus the seeded rows that are
  referenced.
- **excluded** — `EXCLUDED` with a reason in the manifest (derived indexes, technical logs, transient state), and any table whose name ends
  in `_bak` (manual copies made outside migrations).

Columns that are derived (vectors, generated columns) are not exported and are rebuilt from the text. Secret columns (`REDACTED`) are not
exported and get a fresh value on import. A column name that looks like a secret stops the export until a person decides.

Guarantees checked on every export: no row of another `user_id`; every reference of an exported row points to an exported row (otherwise the
export fails); an owner with no rows at all is refused.

## Restore

`import_archive` accepts only an **empty** database at the **same migration revision**, in one transaction:

1. The archive files are checked against the manifest sums; the revision is compared; any owner or child table that already has rows
   refuses the import.
2. Tables are inserted parents first (`insert_order`). A reference of a table to itself is filled in a second pass.
3. Ids and timestamps are kept; sequences are advanced past the largest imported id.
4. Shared rows that already exist stay; a shared row with the same key and other values stops the import.
5. After the inserts the row counts are compared with the manifest.

Not restored: vectors (re-embed with `scripts/migrate_memory_embeddings.py`), the search index of sessions (`scripts/backfill_arcana_rag.py`),
and secret columns, which are regenerated.

## Verify against code

- `core/data_export.py` — classification, scope, export, restore, comparison
- `core/export_media.py` — photo columns, download, cache, disk space; `tests/test_export_media.py`
- `scripts/export_all.py`, `scripts/import_all.py` — commands
- `tests/test_data_export.py` — classification, isolation, secrets, round trip into a clean database, refusals, rollback, scripts
- [ADR-0051](../CASES/0051-owner-data-export.md) — why it is built this way
