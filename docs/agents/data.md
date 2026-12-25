# Data (PostgreSQL)

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Data (PostgreSQL)

- SQLAlchemy Core (not ORM), a sync engine used through `asyncio.to_thread`.
- Statuses, priorities and types are lookup tables with foreign keys, not enums and not strings
  ([ADR-0008](../CASES/0008-lookup-tables.md)). A new category is a row in a migration.
- Every schema change is an Alembic migration.
- JSON from an LLM: `data.get("key") or default`, not `data.get("key", default)`.
