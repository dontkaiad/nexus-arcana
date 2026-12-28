# NOTES — data-model contract (💡 Заметки)

Code conforms to: `b9d3e716` (+ this change: #385 — ideas are not counted by the weekly digest). Earlier: #384 — the MCP idea path and the journal `mcp_note_writes`, ADR-0050. Update this spec in
the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of each operation, and the invariants. Enumerations point at the
> owning code constant or migration rather than restating them.

## Purpose

💡 Заметки holds the owner's short free-form notes (ideas, thoughts, things to try). A note has a one-line title, an optional date, and any
number of tags from a lookup table. A note has no deadline and no reminder of its own.

## Schema

- `note_tags(id, code)` — the lookup of tag names (`code` unique, usually with an emoji). Seeded by the migration of the notes tables
  (`alembic/versions/i9d0e1f2g3h4_nexus_notes_pg.py`); more tags appear through the bot's tag picker. The tag whose name is «идея» (matched
  without the emoji, case-insensitive) is what makes a note an idea.
- `notes(id, title, date, user_id, is_archived, created_at, updated_at)` — `title` is the note text; `date` is the owner's local day at
  creation; `is_archived` is how a note is deleted or undone (rows are not removed).
- `note_tag_map(note_id, tag_id)` — many-to-many, both foreign keys `ON DELETE CASCADE`.
- `mcp_note_writes(id, user_id, note_id, created_at, undone_at)` — a journal row for every idea written through the MCP notes token
  (ADR-0050); `note_id` is `ON DELETE CASCADE`.

All four tables are defined in `nexus/repos/notes_tables.py`.

## Layers

`handler → NotesRepo (nexus/repos/notes_repo.py) → PgNotesRepo (nexus/repos/pg_notes_repo.py) → tables`. The MCP path
(`core/mcp_ideas.py`) calls `PgNotesRepo` directly, as `core/deleter.py` does.

## How notes are written

- **From a message (the bot).** The classifier returns a `note` item; `nexus/note_tags.py:pick_tags` (one for `handle_note` and the agent's `add_note`) picks tags with a Haiku call
  (role `parse`) from the existing tags and takes a new one without asking (#693). A new tag is created through `_get_or_create_tag_sync`.
- **Tags changed.** In the Mini App: `POST /api/notes/{id}/tags`, the owner's note only, at least one tag. Under the agent's record in the
  chat: «Изменить» turns a tag on or off (`update_tags(hers=False)`: the undo of the record still works).
- **From MCP (ideas, ADR-0050).** No model, no follow-up question, no new tag: `PgNotesRepo.add_idea` writes the note, the idea tag, the
  optional other tags (existing only, matched by name exactly, without the emoji) and the journal row in one transaction. A missing idea
  tag or an unknown tag writes nothing.
- **Undo of a note** an assistant wrote (an idea, or a note of the bot agent) leaves it when it was changed after the write: one
  check in `pg_notes_repo._take_back`.
- **Undo of an idea** archives the note, only through a journal row of the same owner, not undone, younger than seven days. A second undo
  changes nothing. A note changed after the write (`updated_at` later than the journal row; a change of tags counts) stays:
  the outcome is `changed`, 409 on the route. The route and the bot button call `core.mcp_ideas.undo_idea`.

## How notes are read

- The bot: `/notes` and the note search (`handle_note_search`), listing non-archived notes.
- MCP: `PgNotesRepo.list_ideas` returns the last non-archived notes of the owner carrying the idea tag, newest first (`id`, `text`, `date`,
  `tags`).
- The Mini App has no notes route: notes and ideas are not shown there.

## No digest

The bot sends nothing about notes on its own (#492). `PgNotesRepo.find_older_than_days` still answers which notes are old;
ideas are not counted among them (issue #385).

## MCP access

Three routes under a separate token (`MCP_NOTES_TOKEN`), all in the body: `POST /api/mcp/notes/idea`, `/ideas`, `/idea/undo`; the
rules, the limits and the messages are in [ADR-0050](../CASES/0050-mcp-observations-and-ideas.md).

## Verify against code

- `nexus/repos/notes_tables.py`, `alembic/versions/i9d0e1f2g3h4_nexus_notes_pg.py`, `alembic/versions/a7c9e1f3b5d2_mcp_note_writes.py` — schema
- `nexus/repos/pg_notes_repo.py` (`_idea_add_sync`, `_ideas_list_sync`, `_idea_undo_sync`, `_find_older_than_days_sync`), `nexus/repos/notes_repo.py` — repository
- `nexus/handlers/notes.py` (`handle_note`, `cb_mcp_idea_undo`) — bot paths
- `core/mcp_ideas.py`, `miniapp/backend/routes/mcp_notes.py`, `miniapp/backend/mcp_notes_auth.py` — MCP ideas
- `tests/test_mcp_ideas.py` — idea rules, undo, tokens, digest behaviour
