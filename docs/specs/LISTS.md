# LISTS — data-model contract (🗒️ Списки)

Code conforms to: b9d3367 (+ this change: #149 — notion_id column dropped). (+ #144: user_notion_id → user_id; + #45: Mini App `PATCH /api/lists/{id}` edit; + #45/C: Arcana 🛒 Покупки + 📋 Чеклисты surfaced in the Ритуалы / Работы tabs.) (+ #242, 24cb626: `nexus_lists.shared` column.) (+ #429: `nexus_lists_mcp_writes` journal, inventory over MCP; + #461: shopping over MCP.) (+ care goes to the Atelier, migration `b3d5f7a9c1e6`.) This spec describes the lists data model as of
that commit; update it in the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants. Enumerations point at the owning code
> constant rather than restating it.

## Purpose

🗒️ Списки holds the user's list items: shopping items, checklists, and
inventory. The domain is split by bot into two PostgreSQL tables —
`nexus_lists` (Nexus: shopping / checklist / inventory) and
`arcana_inventory` (Arcana: practice consumables + barter checklists). Items
can be linked to a parent ✅ Задача (`task_id`) or 🔮 Работа (`works_id`),
and a purchase can post an expense to 💰 Финансы.

## What Nexus answers (#693)

One action, one message. A written purchase, checklist, subtask list or inventory item is a record card
(`core/record_card.py`): the names in bold, under them only what is set. Nexus asks nothing after it: no expiry
question, no «remind me to buy again», no «add to inventory?», no «close the task?». «↩️ Вернуть» archives what
was written, for its owner only. The question about the price of a checked-out purchase takes the place of the
list, and the record takes the place of the question. Budget remarks and crossed-off purchases are lines under
the same card.

## Schema

Two tables. Migration:
`alembic/versions/k1d2e3f4g5h6_nexus_lists_arcana_inventory_pg.py` (revision
`k1d2e3f4g5h6`, down_revision `j0c1d2e3f4g5`). SQLAlchemy Core mirror:
`core/repos/lists_table.py` (column-for-column).

### `nexus_lists`

| Column | Type | Constraints / default |
|---|---|---|
| `id` | BigInteger | PK, autoincrement |
| `name` | Text | NOT NULL, default `''` |
| `list_type` | Text | NOT NULL, default `'покупки'` |
| `status` | Text | NOT NULL, default `'not_started'` |
| `category` | Text | NOT NULL, default `''` |
| `quantity` | Numeric | nullable |
| `note` | Text | NOT NULL, default `''` |
| `price_actual` | Numeric | nullable (Notion «Цена») |
| `price_plan` | Numeric | nullable (Notion «Цена план») |
| `store` | Text | NOT NULL, default `''` |
| `priority` | Text | NOT NULL, default `''` |
| `group_name` | Text | NOT NULL, default `''` |
| `is_recurring` | Boolean | NOT NULL, default `false` |
| `remind_days` | BigInteger | nullable |
| `expires_at` | Date | nullable |
| `stage` | BigInteger | nullable |
| `task_id` | Text | NOT NULL, default `''` — ✅ Задачи page_id |
| `works_id` | Text | NOT NULL, default `''` — 🔮 Работы page_id |
| `shared` | Boolean | NOT NULL, default `false` — visible to friends via Zarya's chat context (#242, `nexus_lists` only, see `docs/specs/BOOKING.md` § Shared items). No NL setter yet — column only. |
| `user_id` | Text | NOT NULL, default `''` |
| `created_at` | TIMESTAMP(tz) | default `now()` |
| `updated_at` | TIMESTAMP(tz) | default `now()` |

Indexes: `ix_nexus_lists_list_type`, `ix_nexus_lists_status`,
`ix_nexus_lists_category`, `ix_nexus_lists_group_name`, `ix_nexus_lists_user`,
`ix_nexus_lists_is_recurring`, `ix_nexus_lists_expires_at`.

### `arcana_inventory`

Same shape minus the shopping-specific columns (`price_actual`, `price_plan`,
`store`, `priority`, `stage`, `task_id`); `list_type` defaults to
`'инвентарь'`. Columns: `id`, `name`,
`list_type`, `status`, `category`, `quantity`, `note`, `group_name`
(barter: session/ritual title), `is_recurring`, `remind_days`, `expires_at`,
`works_id`, `user_id`, `created_at`, `updated_at`. Indexes:
`ix_arcana_inventory_list_type`, `…_status`, `…_category`, `…_user`,
`…_expires_at`.

### `nexus_lists_mcp_writes` (#429, ADR-0061)

Journal of inventory additions an agent made over the MCP lists token (migration
`c7e9a1b3d5f2_nexus_lists_mcp_writes.py`). Columns: `id`, `user_id`, `action`
(CHECK, the actions in the latest migration that widens it, e.g. `inventory_add`, `shopping_add`; non-exhaustive), `item_ids` (BIGINT[], the `nexus_lists`
rows the addition created), `undone_at`, `created_at`, `updated_at`. Index
`ix_nexus_lists_mcp_writes_user (user_id, id)`.

### Enumerated string fields (no FK; PG stores canonical lowercased codes)

The owning maps are in `core/repos/pg_nexus_lists_repo.py`
(`NOTION_TYPE_TO_PG`, `NOTION_STATUS_TO_PG`, `NOTION_PRIORITY_TO_PG`) and the
table column comments in `core/repos/lists_table.py`. Examples below are
non-exhaustive — see those constants for the full set:
- `list_type`: `покупки`, `чеклист`, `инвентарь` (examples, non-exhaustive — see code constants).
- `status`: `not_started`, `in_progress`, `done`, `archived` (examples, non-exhaustive — see code constants).
- `priority` (nexus_lists): `''`, `можно_потом`, `важно`, `срочно` (examples, non-exhaustive — see code constants).
- `category`: free Text; Notion-style emoji codes, e.g. `🕯️ Расходники`, `🔄 Бартер` (examples, non-exhaustive — owned by handlers/`list_manager`).

### Domain objects

`core/repos/pg_nexus_lists_repo.py:ListItem` (nexus_lists) and `InventoryItem`
(arcana_inventory), both `@dataclass`. They surface PG codes directly;
`quantity`/`price_*` as `float|None`, `expires_at`/`date` as `YYYY-MM-DD`
strings (`date`←`created_at[:10]`).

## Operations & contract

Two async repos, `PgNexusListsRepo` and `PgArcanaInventoryRepo`
(`asyncio.to_thread` over sync SQLAlchemy). Public API accepts Notion-style
labels (e.g. `"📦 Инвентарь"`, `"Not started"`) and maps them to PG codes via
the `_pg_type`/`_pg_status`/`_pg_priority` helpers. A higher-level facade
`core/list_manager.py` (and the seam `core/repos/lists_repo.py`) orchestrates
multi-step flows; handlers call the facade, not the repos directly.

- **add** — `add_item(...)` inserts a row and returns the domain object.
  Inputs normalized to PG codes; unknown labels fall back to defaults
  (`покупки` / `not_started`). `PgArcanaInventoryRepo` is the barter store.
- **read** — `get_list(list_type/category, status, user_id)` and
  `search(query, …)` (`name ILIKE %query%`); both default to excluding
  `archived`. Scoped by `user_id` when provided; ordered
  `created_at desc`.
- **update / status** — `update(id, **fields)` and `update_status(id, code)`
  stamp `updated_at = now()`; return `False` if the id resolves to no row.
- **check / purchase** — via `list_manager`/`lists_repo`: `check_items`
  marks items done and, for a shopping purchase, posts one `💸 Расход` to
  💰 Финансы through `FinanceRepo` (`record_purchase`, category mapped by
  `CATEGORY_TO_FINANCE`). `buy_mark_done_by_id(id, price)` sets
  `price_actual` + status done + finance write; `mark_item_done(id)` marks
  done WITHOUT a finance write.
- **relations** — `get_items_for_task(task_id)` /
  `get_items_for_works(works_ids)` fetch children linked by `task_id` /
  `works_id` (used to render subtasks under a task/work). The
  "📋 Подзадачи" flow (`core/subtasks_handler.py`) writes child items here
  with the parent relation set.
- **recurring / expiry** — `get_recurring_all_owners()` returns `done` +
  `is_recurring` items (re-cloned by `list_manager.clone_recurring`);
  `get_expiry_due(today, user_id)` returns inventory rows with `expires_at` set.
- **barter (Arcana)** — `get_open_barter(user_id)` returns
  `arcana_inventory` rows with `category = '🔄 Бартер'` not yet done/archived.

- **inventory over MCP (#429, ADR-0061)** — `core/repos/pg_nexus_lists_mcp_repo.py`:
  `inventory(user_id, query, limit)` reads the live inventory; `add_inventory(user_id, items)`
  inserts only new names (case and spaces ignored) with `list_type = 'инвентарь'`,
  `status = 'not_started'` and one journal row, in one transaction; `undo(user_id, write_id)`
  removes the rows of one addition within 7 days, except rows whose `updated_at` moved since.
  #461: `shopping(user_id, query, limit)` reads the open shopping list (not `done`, not archived);
  `add_shopping(user_id, items)` inserts only names not already open, `list_type = 'покупки'`, journal action `shopping_add`.
  No update or delete of an existing row. Entry points: `miniapp/backend/routes/mcp_lists.py`
  (`POST /api/mcp/lists/…`) and the «↩️ Отменить» button in `nexus/handlers/lists.py`.

- **care goes to the Atelier** — a shopping or inventory item of the Nexus lists whose category means care
  (`core/categories.py:is_care`: «Уход», and «Бьюти» of old rows and open screens) is not inserted here:
  `core/atelier/care_list.py:place` writes it to the Atelier's wishlist (`have=False`) or things. The bot, the agent and
  `POST /api/lists` do so; `add_items` returns such an item with the id `atelier-<undo id>`, which `archive_items` takes
  back. Already there: nothing is written. Refused or silent: the item stays here as «💳 Прочее» and the answer says so.
  The MCP lists token refuses the category (422). `CATEGORY_TO_FINANCE` still pays both names as «💅 Бьюти».

## Invariants

- **Barter category is Arcana-only.** `'🔄 Бартер'` (`BARTER_CATEGORY`) is
  written only to `arcana_inventory`; `barter_prompt.py` routes there, never
  to `nexus_lists`. Enforced by routing, asserted in the table comment.
- **Status set** is `not_started` / `in_progress` / `done` / `archived`
  (owned by `NOTION_STATUS_TO_PG`).
- **Archived rows are excluded from default reads** (`search`, `get_list`,
  summary, group/relation queries all filter `status != 'archived'` unless an
  explicit status is requested).
- **Item↔task/work link is by stored page_id string** (`task_id` /
  `works_id`), not an FK; relation reads also include rows with empty
  `user_id` (shared/legacy).
- **`group_name` groups items** within a list_type (checklist groups; for
  barter it carries the session/ritual title).

## Lifecycle / status model

```
add → not_started ──update_status──▶ in_progress ──▶ done ──▶ archived
done + is_recurring ──clone_recurring──▶ new not_started item (next cycle)
```

`done` is terminal for a one-off item; recurring items are re-cloned rather
than reopened. `archived` hides an item from all default reads.

## Callers

- Facade/seam — `core/list_manager.py`, `core/repos/lists_repo.py`
  (re-exports + PG writes sealed from handlers).
- Bots — `nexus/handlers/lists.py`, `arcana/handlers/lists.py`,
  `arcana/handlers/barter_prompt.py` (barter), `arcana/handlers/ritual_writeoff.py`
  (inventory write-off), `core/subtasks_handler.py` (checklist children).
- Cross-domain — `core/cash_register.py` (open-barter count),
  `nexus/handlers/finance.py` (purchase → expense), `core/classifier.py`.
- Mini App —
  - **Nexus Списки**: `miniapp/backend/routes/lists.py` (`GET /api/lists`,
    `nexus_lists` only, `?type=buy|check|inv`).
  - **Arcana**: the three list_types are surfaced by view, all reading
    `arcana_inventory` (#45/C):
    - `arcana_inventory.py` — `GET /api/arcana/inventory` (📦, segment in the
      Ритуалы tab), `GET /api/arcana/purchases` (🛒, `list_type='покупки'`,
      Ритуалы tab), `GET /api/arcana/checklists` (📋, `list_type='чеклист'`
      **without `works_id`, non-barter**, `Работы` tab — checklist-per-work
      subtasks stay on the work card via `arcana_today.py`).
    - `arcana_barter.py` — `🔄 Бартер` checklists (Клиенты tab).
  - **writes** (`writes.py`, both stores): `POST /api/lists` (`bot=arcana`
    routes to `arcana_inventory`), `…/{id}/done|checkout|delete`, and — since
    #45 — `PATCH /api/lists/{id}` (table auto-resolved; edits name / category
    / note / qty / expires / recurring, plus store / price_plan / priority
    for `nexus_lists` only since `arcana_inventory` lacks those columns;
    barter category kept arcana-only).
  - `categories.py`, `arcana_today.py`.

## Model routing (from code)

Lists parsing is Haiku-only (`claude-haiku-4-5-20251001`):
`core/lists_parser.py:parse_buy_text`, `nexus/handlers/lists.py`,
`arcana/handlers/lists.py` (extracting items/quantities/categories from free
text). No Sonnet, no Opus. Reads/writes/status are pure SQL.

## Verify against code

- `alembic/versions/k1d2e3f4g5h6_nexus_lists_arcana_inventory_pg.py` — tables + indexes
- `alembic/versions/cd34ef56a1b2_drop_dead_notion_id_columns.py` — notion_id dropped (#149)
- `alembic/versions/df56a1b2c3d4_rename_user_notion_id_to_user_id.py` — user_notion_id → user_id (#144)
- `alembic/versions/b1c2d3e4f5a6_task_duration_and_shared.py` — `nexus_lists.shared` (#242)
- `core/repos/lists_table.py` — SQLAlchemy Core definitions + column comments
- `core/shared_items.py` — reads `nexus_lists.shared` for Zarya's friend-chat
  context alongside `tasks.shared` (#242, see `docs/specs/BOOKING.md`)
- `core/repos/pg_nexus_lists_repo.py` — `ListItem`/`InventoryItem`, value maps,
  sync helpers (`_nl_update_sync` / `_ai_update_sync` — generic column
  update), `PgNexusListsRepo`/`PgArcanaInventoryRepo`, barter guard
- `miniapp/backend/routes/writes.py` — `list_patch` (`PATCH /api/lists/{id}`, #45),
  `list_create` / `list_done` / `list_checkout` / `list_delete`
  (`list_create` idempotency-guarded — offline write queue, #189 / ADR-0025)
- `core/repos/lists_repo.py` — seam (`ListsRepo`, `record_purchase`, PG writes)
- `core/list_manager.py` — add/check/checklist/inventory/recurring/expiry flows
- `core/lists_parser.py` — Haiku buy-text parser
- `nexus/handlers/lists.py`, `arcana/handlers/lists.py` — bot handlers
- `alembic/versions/c7e9a1b3d5f2_nexus_lists_mcp_writes.py`, `core/repos/pg_nexus_lists_mcp_repo.py`,
  `core/mcp_lists.py`, `miniapp/backend/routes/mcp_lists.py` — inventory over MCP (#429)
- `arcana/handlers/barter_prompt.py`, `arcana/handlers/ritual_writeoff.py`
- `core/subtasks_handler.py` — checklist children (task/works relation)
- `core/cash_register.py` — open-barter count
- `miniapp/backend/routes/lists.py` (Nexus), `arcana_inventory.py`
  (`/api/arcana/{inventory,purchases,checklists}` — #45/C), `arcana_barter.py`
