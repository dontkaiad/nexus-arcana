# GRIMOIRE — data-model contract (📖 Гримуар)

Code conforms to: 0bc132e (+ #144: user_notion_id → user_id; + #9: fixed the
cartesian product in `_list_by_category_sync`; + #203: Mini App create
endpoint). This spec describes the
grimoire data model; update it in the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants. Enumerations point at the owning code
> constant rather than restating it.

## Purpose

📖 Гримуар is the practice's **domain knowledge base**: spells, recipes,
combinations, and notes. It is a reference library about the *craft* — not
about the user. Per the memory boundary (MEMORY.md / ADR-0005), domain
knowledge like the grimoire lives in its own table and is explicitly **not**
personal memory.

## Schema

One table `grimoire_entries` plus one seeded lookup table. Migration:
`alembic/versions/c3f4e5d6a7b8_grimoire_slice_schema.py`. SQLAlchemy Core
mirror: `arcana/repos/grimoire_tables.py`.

### `grimoire_entries`

| Column | Type | Notes |
|---|---|---|
| `id` | BigInteger | PK, autoincrement |
| `title` | Text | NOT NULL |
| `category_id` | SmallInteger | FK → `grimoire_category.id` |
| `themes` | Text | comma-separated display labels (free text) |
| `verified` | Boolean | default false |
| `text` | Text | the entry body |
| `source` | Text | provenance |
| `user_id` | Text | owner |
| `created_at` | TIMESTAMP(tz) | default `now()` |

Indexes: `idx_grimoire_category_id`, `idx_grimoire_user`. No `notion_id`
column. There is **no `updated_at`** column on this table.

### Enumerated lookup & themes

Owned by `c3f4e5d6a7b8_grimoire_slice_schema.py` (source of truth). Examples,
non-exhaustive:
- `grimoire_category`: `spell` (📿), `recipe` (🧴), `combo` (✨), `note` (📝) (examples, non-exhaustive — see migration).
- `themes` is **free comma-separated text** (display labels), not an FK or a
  relation table.

### Domain object

`arcana/repos/grimoire_repo.py:GrimoireEntry` (returned by `PgGrimoireRepo`).

## Operations & contract

`PgGrimoireRepo` (`arcana/repos/pg_grimoire_repo.py`):

- **record** — the one write (`arcana/deeds/grimoire.record`, through `core/arcana_gate`; ADR-0083): needs an owner,
  does not write the same entry twice (title, text, category, themes, source), and journals the row in `practice_writes` in the same transaction.
- **undo** — «↩️ Вернуть» under the bot's reply removes the entry it has just written: the owner only, within 7 days,
  not an entry changed since (`practice_writes`).
- **find** and **get** — the reads of the bot and the Mini App, through the same door (`arcana/deeds/grimoire`).
- **add** — `add(title, category, themes, text, source, …)` inserts an entry with no journal (tests and imports).
- **read** — `list_by_category(category)` (resolves the category code → id
  and filters `grimoire_entries.category_id`; #9 — it used to `.where` on
  the un-aliased `grimoire_category` while `_select_grimoire` already joins
  the `gc` alias, producing a cartesian product), `search(query, theme)`
  (`_search_sync`: ILIKE over title + text for `query`, a separate ILIKE on
  `themes` for the optional `theme` arg), `list_all`, `find_by_id(id)`.
  The Mini App's `?q=` is a separate in-route contains match over
  title + text + themes joined (`arcana_grimoire.py`, over `list_all()`), not
  this repo method (#9).

There is no update; the only delete is the undo of a recorded write. Otherwise an
entry is append-and-read.

## Invariants

- **Grimoire is domain knowledge, not memory.** It is a standalone reference
  table with no FK to clients, sessions, rituals, or works; it is the natural
  RAG source for domain knowledge, not the personal-memory store (MEMORY.md).
- **Category is FK-constrained** to `grimoire_category`; `themes` is free
  comma-separated text.
- **`verified` is a quality flag** on the entry (default false), independent
  of any lifecycle.
- **Scoped by `user_id`** for ownership; reads filter by it when
  provided.

## Lifecycle / status model

No status lifecycle. An entry is created (`add`) and read; `verified` may be
set as a quality marker. The only delete is the undo of a recorded write.

## Callers

- Bot — `arcana/handlers/grimoire.py` (parse + save + browse).
- Mini App — reads via `miniapp/backend/routes/arcana_grimoire.py`
  (`GET /api/arcana/grimoire`, `GET …/{entry_id}`; `q` matches title + text +
  themes). Create via `POST /api/arcana/grimoire`
  (`miniapp/backend/routes/writes.py`, #203) — a structural form (title /
  category / themes / text / source), **no Haiku** (unlike the bot's
  free-text parse). No update/delete endpoint (append-and-read, as in the repo).

## Model routing (from code)

Grimoire-text parsing is Haiku-only (`claude-haiku-4-5-20251001`,
`arcana/handlers/grimoire.py`). No Sonnet/Opus. Reads/writes are pure SQL.

## Verify against code

- `alembic/versions/c3f4e5d6a7b8_grimoire_slice_schema.py` — table + `grimoire_category`
- `arcana/repos/grimoire_tables.py` — SQLAlchemy Core mirror
- `arcana/repos/pg_grimoire_repo.py` — `PgGrimoireRepo` (add/list/search/find)
- `arcana/repos/grimoire_repo.py` — seam + `GrimoireEntry` object
- `arcana/handlers/grimoire.py` — Haiku parse + save/browse
- `miniapp/backend/routes/arcana_grimoire.py` — grimoire read endpoints
- `miniapp/backend/routes/writes.py` — `POST /api/arcana/grimoire` (#203)
- `miniapp/backend/routes/categories.py` — `?type=grimoire` category list
- `docs/specs/MEMORY.md` / `docs/CASES/0005-memory-store.md` — domain-knowledge-vs-memory boundary
