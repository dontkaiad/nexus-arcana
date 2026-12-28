# CLIENTS — data-model contract (👥 Клиенты)

Code conforms to: 0bc132e. (+ #144: user_notion_id → user_id; + #101: note
merge on fresh pending state; + #102: birthday overwrite confirm; + #154:
`resolve_self_client` auto-creates the 🌟 Self client, `list_by_client` for
the client card, self/client disambiguation dialog gated to full ambiguity.)
This spec describes the clients data model as of that commit; update it in
the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants. Enumerations point at the owning code
> constant rather than restating it.

## Purpose

👥 Клиенты is the Arcana practice CRM and the **hub entity** of the Arcana
domain: each session (расклад), ritual, and work links to a client by a
`client_id` foreign key. A client holds identity (name, type, status),
profile (contact, request, notes, birthday), and photos (avatar + object
photos).

## Schema

One table `clients` plus two seeded lookup tables. Migrations:
`alembic/versions/0857b6b83518_clients_slice_schema.py` (creates table +
`client_type`/`client_status`), `d4f5e6a7b8c9_clients_pg_native.py` (drops the
`notion_id` bridge — clients are PG-native), `e5f6a7b8c9d0_clients_add_user_id.py`
(adds `user_id`). SQLAlchemy Core mirror: `arcana/repos/clients_tables.py`.

### `clients`

| Column | Type | Constraints / default |
|---|---|---|
| `id` | BigInteger | PK, autoincrement — the cross-domain `client_id` |
| `name` | Text | NOT NULL |
| `type_id` | SmallInteger | FK → `client_type.id` |
| `status_id` | SmallInteger | FK → `client_status.id` |
| `birthday` | Date | nullable |
| `notes` | Text | nullable |
| `request` | Text | nullable |
| `contact` | Text | nullable |
| `photo_url` | Text | nullable — Cloudinary URL (avatar) |
| `object_photos` | Text | nullable — newline list of `URL | note` |
| `user_id` | Text | nullable |

Indexes (from migrations): `idx_clients_name` (name), `idx_clients_user`
(user_id). There is **no `notion_id` column** — it was dropped when the
clients slice went PG-native (`d4f5e6a7b8c9`); `client_id` is the canonical
key everywhere.

### Lookup tables (`id SMALLINT PK`, `code`, `emoji`, `label`, `sort`)

`client_type`, `client_status`. Codes are seeded in
`0857b6b83518_clients_slice_schema.py` (source of truth). Examples,
non-exhaustive — see the migration:
- `client_type`: `free` (🎁), `paid` (🤝), `self` (🌟) (examples, non-exhaustive — see migration).
- `client_status`: `closed` (⛔), `one_time` (🌙), `active` (🟢) (examples, non-exhaustive — see migration).

### Domain object

`arcana/repos/clients_repo.py:Client` (returned by `PgClientsRepo`); `id` is a
string. The "full" select adds profile/photo fields (`_row_to_client_full`).

## Operations & contract

`PgClientsRepo` (`arcana/repos/pg_clients_repo.py`, `asyncio.to_thread` over
sync SQLAlchemy). Notion-style type/status labels are mapped to codes via
`_type_code`/`_status_code`; lookup ids resolved by `_resolve_lookup`.

- **resolve / find** — the door's `find` (`arcana/deeds/clients.py`), the one that ties a record to a card: the
  whole name or a known variant (`variants`: name and other names of the linked person), in any case
  (`core/name_case.py`); the literal name wins over a variant and a variant over another case; two cards that fit give
  nothing. The repo's `find(name)` (`name ILIKE %name%`, lowest id) only reads: the dossier, «сбылось», and the
  explicit «новый клиент», which offers the card with a button. `find_by_id(pg_id)` returns the full
  profile. `find_self(user_id)` returns the `self`-type client.
- **list by client** — `list_by_client(client_id)` on `PgWorksRepo` /
  `PgRitualsRepo` / `PgSessionsRepo` return that client's rows (works: **all
  statuses**, #154 C4). Used for the client card / Mini App dossier.
- **create (with dedup guard)** — `create(name, type_code, …)` first checks
  `name ILIKE name` (case-insensitive exact) and **returns the existing id if
  found**, else inserts (default `type='paid'`, `status='active'`). This
  guard exists to prevent duplicate clients.
- **ask before create** — a reading, ritual, work, reply or client photo that names a client goes to
  `arcana/handlers/new_client.py`: the door's `find(name)` → that id; else «Завести клиента?» with similar cards
  first (`arcana/deeds/clients.py:similar`), paid, free, «Это мне», cancel. The parsed record waits in
  `arcana/pending_new_client.py` with no expiry and is written after the answer. Nothing creates a card by itself.
- **draft / preview** — `arcana/deeds/clients.py`: a new card checked (owner, name, the same or a close name) and
  the text shown before it is made; writes nothing.
- **update profile** — `update_profile(...)` sets contact/request/notes/
  birthday/photo_url/object_photos and optionally type. `get_object_photos`
  reads the raw `object_photos` text.
- **list** — `list_all(user_id)` returns full client rows (scoped by
  user when provided).

## Invariants

- **Client resolution is by name, not by id, on the write path.** Records are
  attached to a client resolved from the extracted `client_name` by the door's
  `find` above, never by a part of a name. The create-time `ILIKE name` guard
  prevents a second card with the same name.
- **`client_id` is the single cross-domain key** (`str(clients.id)`). Sessions,
  rituals, and works each carry a `client_id` FK → `clients.id` (see those
  specs). Clients do not back-reference them.
- **Type/status are FK-constrained** to `client_type` / `client_status`.
- **`self`-type client is special**: the practitioner's own client
  («Кай»), found by `find_self`; excluded from P&L (see
  `core/cash_register.py`, FINANCE.md). Since #154 `resolve_self_client`
  **creates it on first use** (`create(name="Кай", type_code="self")`,
  process-cached) instead of returning `None` — so a reading/ritual with no
  named заказчик is grouped to it rather than left orphaned. The self/client
  disambiguation dialog fires only at full ambiguity — see SESSIONS.md /
  RITUALS.md invariants (#154 stage 4).
- **`object_photos` is a serialized text field**, one `URL | note` per line
  (parsed by `core/client_object_photos.py`); photos upload via
  `core/cloudinary_client.py`.
- **`birthday` is write-once-then-confirm.** A vision-extracted birthday from
  a client screenshot (`handle_client_photo_input`) is written directly only
  when the field is empty; an equal value is a no-op; a *different* value is
  stashed as `birthday_new` and the practitioner is asked
  `[✅ Обновить] / [↩️ Оставить]` (`client_bday_yes` / `client_bday_no`) — a
  bad OCR on a later screenshot can't silently clobber a correct date (#102).

## Lifecycle / status model

```
create → status active ──┐
                          ├─▶ one_time / closed  (client_status codes)
```

Status is an attribute (`client_status`), not a hard lifecycle; there is no
delete/archive method in `PgClientsRepo` — a client persists once created.

## Callers

- Bots — `arcana/handlers/clients.py` (CRM), `arcana/handlers/client_photo.py`
  (avatar + object photos), `arcana/handlers/new_client.py` (used by
  sessions/rituals/work_preview and the client photo).
- Cross-domain — sessions/rituals/works handlers resolve a client on create;
  `core/cash_register.py` (self-client exclusion).
- Mini App — `miniapp/backend/routes/arcana_clients.py`
  (`GET /api/arcana/clients`, `GET /api/arcana/clients/{client_id}` — the
  dossier returns `works[]` + `stats.works_active`, #154 C4).
  `arcana/ClientDetail.jsx:ClientDetail` renders a `🔮 Работы` section with
  Активные/Завершённые tabs.

## Model routing (from code)

Client-text parsing (name/type/profile extraction) is Haiku-only
(`claude-haiku-4-5-20251001`, `arcana/handlers/clients.py`). No Sonnet/Opus.
Reads/writes are pure SQL.

## Verify against code

- `alembic/versions/0857b6b83518_clients_slice_schema.py` — table + lookups
- `alembic/versions/d4f5e6a7b8c9_clients_pg_native.py` — notion_id dropped, rituals FK
- `alembic/versions/e5f6a7b8c9d0_clients_add_user_notion_id.py` — owner column (later renamed to `user_id` by `df56a1b2c3d4`, #144)
- `arcana/repos/clients_tables.py` — SQLAlchemy Core mirror
- `arcana/repos/pg_clients_repo.py` — `PgClientsRepo`, find/create dedup guard, profile
- `arcana/repos/clients_repo.py` — seam + `Client` object
- `arcana/handlers/new_client.py` — the question about a new name;
- `core/client_resolve.py` — `resolve_self_client` (creates 🌟 Self on first use, #154)
- `arcana/handlers/intent_resolve.py` — `is_self_marked`,
  `ask_ritual_self_or_client` / `_resolve_dialog_kb` (self/client dialog, #154 stage 4)
- `arcana/repos/pg_works_repo.py` — `list_by_client` (all statuses, #154 C4)
- `core/client_resolve.py` — `client_find`; `core/name_case.py` — the same name in another case
- `core/client_object_photos.py` — `URL | note` serialization
- `core/cloudinary_client.py` — photo upload
- `arcana/handlers/clients.py`, `arcana/handlers/client_photo.py` — handlers
  (`handle_client_photo_input` birthday confirm flow — #102;
  `arcana/pending_clients.py:update_pending_client` merges note fragments on
  fresh state — #101)
- `miniapp/backend/routes/arcana_clients.py` — client endpoints

## Actions behind the door (ADR-0083)

`arcana/deeds/clients` through `core/arcana_gate/clients`: **find**, **create** (the bot, the App and the automatic card
of a reading or ritual), **change** (bot, App, a reply to a card). Owner required, one card per name, `practice_writes`
keeps each write. «↩️ Вернуть» under the bot's reply takes it back for 7 days; a new card with readings, rituals or
works is not removed.
