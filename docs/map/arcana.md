# Arcana: the practice

## What lives here
Clients, readings, rituals, works, grimoire, the stock of the practice. Money of a reading or ritual stays in its own row.

## Where it is

- `clients`: `name`, `request`, `notes`, `person_id`, `user_id`
- `sessions`: `occurred_at`, `question`, `client_id`, `user_id`
- `rituals`: `title`, `occurred_at`, `client_id`, `user_id`
- `works`: `title`, `deadline`, `client_id`, `user_id`
- `grimoire_entries`: `title`, `text`, `user_id`
- `client_fact_moves`: `client_id`, `memory_id`, `line`, `user_id` (for «Вернуть»)
- `practice_writes`: `kind`, `row_id`, `after`, `undone_at`, `user_id` (what the actions wrote, for undo)
- `arcana_thoughts`: `text`, `state_id`, `user_id` (a message as it came); `arcana_thought_parts`: `message_id`, `sent_at`
- Service: `arcana`. Reads: `arcana/repos/pg_sessions_repo.py`, `arcana/repos/pg_clients_repo.py`, `arcana/map_piece.py`. Writes: `arcana/repos/pg_sessions_repo.py`, `arcana/repos/pg_rituals_repo.py`, `arcana/repos/pg_works_repo.py`.
- Photos: `clients.photo_url`, `clients.object_photos`, `sessions.photo_url`, `rituals.photo_url`. They are clients' data: in
  the owner's export (`core/export_media.py`) and nowhere else, never in logs, alerts or MCP.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.
Writing: actions live in `arcana/deeds`, called through `core/arcana_gate` only (ADR-0083).

## How to look

- The agent of the bot: `look` place=arcana (a count only); `look_client` inside Nexus; a thought for it is `add_note` to=arcana.
- Code: `arcana/map_piece.py:client_side`; the agent of Arcana: `arcana/look.py` (read only, owner only, bounded).

```sql
SELECT title, occurred_at FROM rituals WHERE user_id = :owner ORDER BY occurred_at DESC NULLS LAST LIMIT 20
```

## Traps

- Names and data of clients never go to the repo, to logs or to an outside agent.
- Never leave a client record without `client_id` (an orphan).
- A client gets the client's side only; lines move between the cards by the owner's tap (`core/repos/pg_client_moves_repo.py`).
- Readings and rituals do not write to finance.

## Full spec (only to change the model)

[CLIENTS.md](../specs/CLIENTS.md), [SESSIONS.md](../specs/SESSIONS.md), [RITUALS.md](../specs/RITUALS.md), [WORKS.md](../specs/WORKS.md)
