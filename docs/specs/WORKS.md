# WORKS — data-model contract (🔮 Работы)

Code conforms to: 0bc132e. (+ #144: user_notion_id → user_id; + #10: Mini App
`/api/arcana/works` serializes `reminder`/`reminder_time`, parity with Nexus
tasks; + #8/#10: planned-practice badge + `from_work` reverse-link shown on
the event card; + #95: `_TERMINAL_STATUS` excludes archived from open-work
reads; + #203: Mini App create endpoint; + #153: `?filter=` status tabs
(active/overdue/done/all); + #154: `link_practice_record` creates+closes a
Work for every performed event, `list_by_client` for the client card.)
(+ #241, 24cb626: `duration_min` column.) (+ #26x: `work_preview.get_effective_tz`
— explicit zone/city mention in free text overrides stored `tz_{tg_id}` for a
single parse, sister to `nexus/handlers/tasks.py:_get_effective_tz`, see
`docs/specs/TASKS.md`.) (+ #300, `e1f2a3b4c5d6_works_add_notes.py`: `notes`
column — free-form details (расходники/карты/пожелания клиента/context) that
don't fit title/category/priority/client; Kai reported a detailed "работа"
saving only title+date, root cause was there was nowhere structural to put
the rest.) (+ #375: "done" on a recurring work shifts the series, one code path for bot and Mini App.) (+ #378: recording a ritual/spread against a recurring work shifts it too; the shared function moved to `arcana/work_cycle.py`.) (+ 845279d: the work↔event link is stated as many-to-one, matching
`link_practice_record`.) This
spec describes the works data model as of that commit; update it in the same
PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants. Enumerations point at the owning code
> constant rather than restating it.

## Purpose

🔮 Работы are practice work items — a task-like backlog for the Arcana
practice (a planned reading, ritual, or other job), each with a priority,
status, optional deadline/reminder, and optional client attribution. Works is
its **own entity**, not an aggregator over session/ritual rows (see
Invariants).

## Schema

One table `works` plus two seeded lookup tables. Migrations:
`alembic/versions/b2f3e4d5c6a7_works_slice_schema.py` (table +
`work_priority`/`work_status`), `g7b8c9d0e1f2_works_add_reminder.py` (adds
`reminder`), `o5h6i7j8k9l0_works_add_archived_status.py` (adds the `archived`
status code), `d4e5f6a7b8c9_booking_tables.py` (adds `scheduled_at`, #23),
`e1f2a3b4c5d6_works_add_notes.py` (adds `notes`, #300).
SQLAlchemy Core mirror: `arcana/repos/works_tables.py`.

### `works`

| Column | Type | Notes |
|---|---|---|
| `id` | BigInteger | PK, autoincrement |
| `title` | Text | NOT NULL |
| `deadline` | TIMESTAMP(tz) | nullable |
| `category` | Text | free-text label (see Invariants) |
| `notes` | Text | nullable — free-form details the Haiku parser (`PARSE_WORK_SYSTEM`, `arcana/handlers/works.py`) lifts out when they don't fit any other field (consumables, cards/deck, client wishes, context); shown in the preview card and the "Работа создана" confirmation (#300) |
| `priority_id` | SmallInteger | FK → `work_priority.id` |
| `status_id` | SmallInteger | FK → `work_status.id` |
| `client_id` | BigInteger | FK → `clients.id` |
| `reminder` | TIMESTAMP(tz) | nullable |
| `scheduled_at` | TIMESTAMP(tz) | nullable — forward-looking appointment time for an esoteric booking (#23 / ADR-0026); `works` is otherwise retrospective |
| `duration_min` | Integer | nullable — overrides the default 1h busy-interval length used by `core/booking/busy.py` when `scheduled_at` is set (#241); no NL setter yet, column + busy-calculator only |
| `tz_offset` | SmallInteger | nullable — zone (whole hours from UTC) in which `reminder` / `deadline` were set; see [TIMEZONE.md](TIMEZONE.md) (#387) |
| `user_id` | Text | owner |
| `created_at` / `updated_at` | TIMESTAMP(tz) | default `now()` |

Indexes: `idx_works_status_id`, `idx_works_deadline`, `idx_works_client_id`.
No `notion_id` column.

### Enumerated lookups & category

Owned by the migrations (source of truth). Examples, non-exhaustive:
- `work_priority`: `urgent` (🔴), `important` (🟡), `later` (🟢) (examples, non-exhaustive — see migration).
- `work_status`: `open` (🔵), `done` (✅), `archived` (🗄️, added in `o5h6i7j8k9l0`) (examples, non-exhaustive — see migrations).
- `category` is a **free Text label** (not an FK), e.g. `🃏 Расклад`,
  `✨ Ритуал` (examples, non-exhaustive — owned by the handlers). It
  categorizes the work; it does not point at a session/ritual row.

### Domain object

`arcana/repos/works_repo.py:Work` (returned by `PgWorksRepo`).

## Operations & contract

`PgWorksRepo` (`arcana/repos/pg_works_repo.py`):

- **create** — inserts a work; client (if any) resolved beforehand via
  `core/client_resolve.py` and passed as `client_id`.
- **read** — `list_open(user_id)`, `find_by_id`, `list_all`. Every
  "open work" query (list + title-search) excludes a single
  `_TERMINAL_STATUS = ("done", "archived")` constant — a new terminal code is
  hidden everywhere by adding it there (#95; before, only `!= "done"` was
  filtered and archived works leaked into `/works`). `list_by_client(id)` is
  the exception — it returns the client's works of **all** statuses (client
  card / dossier, #154 C4).
- **status** — `set_status(id, code)`, `mark_done(id)` (status → `done`).
- **schedule** — `set_deadline(id, …)`; `reminder` drives APScheduler jobs
  (the shared reminder flow, `core/reminder_scheduler.py`).

## Invariants

- **Work↔event link is a PG FK on the event, many-to-one (#151).** `sessions`
  and `rituals` each carry a nullable `work_id` → `works.id` (`ON DELETE SET
  NULL`, indexed; migration `s9t0u1v2w3x4`). `works` itself holds no
  session/ritual reference — the link is owned by the event row, not the work.
  An event row belongs to at most one Work; one Work may be referenced by
  several rows (a reading with several triplets stamps the same `work_id` on
  each). Saving a performed session/ritual finds the client's open Work of that
  category (or creates one), stamps `work_id`, and closes the Work — in PG, via
  `core/work_relation.py`. A junction table was rejected because the
  relationship is not many-to-many (see ARCHITECTURE.md).
  So an **open** Work of category `🃏 Расклад` / `✨ Ритуал` *is* the planned
  form of that practice (Mini App marks it `🔵 запланирован`); once performed
  it closes and the event card shows the reverse link (`from_work` — see
  SESSIONS.md / RITUALS.md).
- **Every performed event has a Work (#154 stage 5).**
  `core/work_relation.link_practice_record` is the entry point: it finds the
  client's open Work of the right category **or creates one**, links every
  passed record id, and closes it Done. A done-in-one-pass reading/rite
  therefore still produces a Work row (needed for the client card and RAG),
  not just the event. The bot distinguishes «🔮 Работа заведена и закрыта»
  (created) from «✅ Связанная Работа закрыта» (reused).
- **`engagement_type` (client/personal) is NOT on works.** That lookup lives
  on `sessions`/`rituals` (`type_id`). A work carries only `priority`/`status`
  plus a `category` label; client attribution is via `client_id` only.
- **Client link is an FK** (`client_id` → `clients.id`); resolved by name on
  create (see CLIENTS.md).
- **Lists reference works loosely.** `nexus_lists`/`arcana_inventory` store a
  `works_id` page-id **string** (Notion-era id), not a PG FK (see LISTS.md).
- **Priority/status are FK-constrained** to `work_priority` / `work_status`.

## Lifecycle / status model

```
create → status open ──mark_done──▶ done
                     └──set_status──▶ archived
```

Status is FK-backed (`work_status`); `archived` is a status code (added in
`o5h6i7j8k9l0`), not a separate boolean. `deadline`/`reminder` are scheduling
attributes; reminder jobs are derived from the columns, not stored.

### Recurring works

A work with a `repeat` code other than "Нет" is a series: "done" never moves
it to `done`. `arcana.work_cycle.complete_recurring_work` is the
single implementation, used by the ✅ reminder button, the text "сделала …",
finishing a checklist whose parent is the work, the Mini App
`POST …/works/{id}/done` (#375), and saving a ritual or spread linked to the
work (`core.work_relation.close_work_as_done`, #378: one-shot → `done`,
recurring → next cycle; a shift error leaves the work untouched and does not
fail saving the record; the `work_id` link on the record is always kept).
The owner is resolved from the owner key (`get_tg_ids_for_user`) or passed
explicitly as `tg_id` — never read from `message.from_user` of a message that
carries an inline button, which is the bot itself (`core.utils.message_as_actor`
fixes that for handlers that take only a message). The shift-or-mark decision is
`core.reminder_scheduler.plan_done_shift`, shared with Nexus tasks (see
TASKS.md): anchor = reminder, else deadline; an anchor on a later day only
marks, otherwise the next cycle lands strictly after today and the work stays
`open` (`reschedule_cycle`). A second "done" the same day therefore writes
nothing. No streaks for works (ADR-0023). In the Mini App process the Arcana
reminder flow is not initialised; the periodic re-arm of the Arcana process
sets the jobs (≤90 s). One-shot works are closed by `mark_done` as before.

## Callers

- Bot — `arcana/handlers/works.py`, `arcana/handlers/work_preview.py`
  (preview-then-save flow), `arcana/handlers/work_kb.py` (inline keyboards).
- Cross-domain — `core/client_resolve.py` (client),
  `core/work_relation.py` (PG auto-relation + find-or-create + auto-close;
  #151 / #154), `core/reminder_scheduler.py` (reminders).
- Mini App — reads via Arcana today/aggregate routes; client dossier
  `works[]` (`arcana_clients.py`, #154 C4)
  (`miniapp/backend/routes/arcana_today.py`). `GET /api/arcana/works?filter=`
  takes `active` (default — open, not overdue) / `overdue` (open, past
  deadline) / `done` (done + archived, last 40) / `all` (all open), the
  direct analog of `/api/tasks?filter=` (#153); it returns `{works, total,
  filter, counts:{active,overdue,done}}`. Each work serializes
  `deadline`/`deadline_label`, `is_overdue`, and — since #10 — `reminder`
  (ISO) plus `reminder_time` (viewer-local `HH:MM`), mirroring the Nexus
  tasks payload; the `ArWork` card has the four filter pills, renders a 🔔
  chip and a `🔵 запланирован` badge for open practice-category works (#8),
  and shows done/archived rows struck-through. Create via `POST /api/arcana/works`
  (`miniapp/backend/routes/writes.py`, #203) — a structural form (title /
  category / priority / deadline / reminder / client), **no Haiku** (unlike
  the bot's preview flow); if a reminder is given it is written to
  `works.reminder` and best-effort scheduled (startup restore is the
  backstop). Status transitions: `POST …/works/{id}/done` / `/cancel` /
  `/postpone`.

## Model routing (from code)

Work-text parsing is Haiku-only (`claude-haiku-4-5-20251001`,
`arcana/handlers/works.py`, `arcana/handlers/work_preview.py`). No Sonnet/Opus.
Reads/writes are pure SQL.

## Verify against code

- `alembic/versions/b2f3e4d5c6a7_works_slice_schema.py` — table + lookups
- `alembic/versions/g7b8c9d0e1f2_works_add_reminder.py` — `reminder`
- `alembic/versions/o5h6i7j8k9l0_works_add_archived_status.py` — `archived` status
- `alembic/versions/b1c2d3e4f5a6_task_duration_and_shared.py` — `duration_min` (#241)
- `alembic/versions/e1f2a3b4c5d6_works_add_notes.py` — `notes` (#300)
- `core/booking/busy.py` — busy-interval length honors `duration_min` (#241)
- `arcana/repos/works_tables.py` — SQLAlchemy Core mirror
- `arcana/repos/pg_works_repo.py` — `PgWorksRepo` (create/status/deadline/mark_done; «работа выполнена» — только `arcana/work_cycle.finish_work`, она же закрывает бронь),
  `list_by_client` (all statuses, #154 C4)
- `arcana/repos/works_repo.py` — seam + `Work` object
- `arcana/work_cycle.py` — `complete_recurring_work` (#375, #378)
- `core/work_relation.py` — `close_work_as_done`, `link_practice_record` (#378)
- `core/utils.py` — `message_as_actor` (#378)
- `tests/test_work_close_recurring_and_actor.py` — records vs recurring works, owner id on the button (#378)
- `core/reminder_scheduler.py` — `plan_done_shift`
- `tests/test_arcana_work_done_entries.py` — bot and Mini App end in the same state (#375)
- `arcana/handlers/works.py`, `arcana/handlers/work_preview.py` — Haiku parse + preview;
  `work_preview.get_effective_tz` (#26x)
- `core/location.py` — `resolve_offset`, `get_user_tz` (#26x)
- `core/work_relation.py` — PG session/ritual → work relation (#151);
  `link_practice_record` finds-or-creates + closes a Work (#154 stage 5)
- `miniapp/backend/routes/arcana_clients.py` — client dossier `works[]` (#154 C4)
- `arcana/repos/sessions_tables.py`, `arcana/repos/rituals_tables.py` — confirm no `works_id`
- `core/client_resolve.py` — client resolution on create
- `miniapp/backend/routes/arcana_today.py` — `/api/arcana/works` `?filter=` (active/overdue/done/all), counts, serialization (#10, #153)
- `miniapp/backend/routes/writes.py` — `POST /api/arcana/works` + status transitions (#203)
- `miniapp/backend/routes/categories.py` — `?type=work` category list
