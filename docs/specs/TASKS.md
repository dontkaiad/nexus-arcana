# TASKS — data-model contract (Nexus ✅ Задачи)

Code conforms to: b9d3367 (+ this change: #149 — notion_id column dropped). (+ #144: user_notion_id → user_id.) (+ #241/#242, 24cb626: `duration_min`, `shared` columns.) (+ #26x: per-message timezone override for deadline/reminder parsing; duration
parseable at creation time, not just via later edit.) (+ #370: periodic pass 2 moves an unanswered recurring series.) (+ #372: tasks-only calendar feed.) (+ #374: one shared completion path for recurring tasks, bot and Mini App.) (+ #373: reminder kept when a task is created from a button or from the Mini App form.) (+ #376: every "done" entry shares the recurring path; the shift rule lives in `plan_done_shift`.) This spec describes the tasks data model as of
that commit; update it in the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants — the things that should not drift with
> ordinary commits. Enumerations point at the code constant that owns them
> rather than restating it. Every claim is verifiable from the files in
> "Verify against code".

## Purpose

Nexus tasks ("✅ Задачи") — the user's actionable to-do items: title, status,
priority, category, optional deadline/reminder, and optional repetition.
Storage is PostgreSQL (`tasks` table + five normalized lookup tables).
Reminders are scheduled jobs (APScheduler), not a column; streaks are tracked
in a separate SQLite store. Tasks belong to a user via `user_id`.

## Schema

One owning table `tasks` plus five seeded lookup tables. Migration:
`alembic/versions/h8c9d0e1f2a3_nexus_tasks_pg.py` (revision `h8c9d0e1f2a3`,
down_revision `g7b8c9d0e1f2`). SQLAlchemy Core mirror:
`core/repos/tasks_tables.py` (column-for-column).

### `tasks`

| Column | Type | Constraints / default |
|---|---|---|
| `id` | BigInteger | PK, autoincrement |
| `title` | Text | NOT NULL |
| `status_id` | SmallInteger | NOT NULL, FK → `task_status.id` |
| `repeat_id` | SmallInteger | FK → `task_repeat.id` (nullable) |
| `day_of_week_id` | SmallInteger | FK → `task_day_of_week.id` (nullable) |
| `priority_id` | SmallInteger | FK → `task_priority.id` (nullable) |
| `category_id` | SmallInteger | FK → `task_category.id` (nullable) |
| `deadline` | TIMESTAMP(tz) | nullable |
| `reminder` | TIMESTAMP(tz) | nullable |
| `completed_at` | TIMESTAMP(tz) | nullable |
| `repeat_time` | Text | nullable — free-form repeat spec (see Recurring) |
| `note` | Text | nullable — raw money/other detail that is neither deadline nor priority (see Deferred expense) |
| `parent_task_id` | BigInteger | self-FK → `tasks.id` `ON DELETE SET NULL` |
| `duration_min` | Integer | nullable — overrides the default 1h busy-interval length used by `core/booking/busy.py` when this task has a deadline (#241); `None` → default |
| `shared` | Boolean | NOT NULL, default `false` — visible to friends via Zarya's chat context (#242, see `docs/specs/BOOKING.md` § Shared items) |
| `user_id` | Text | NOT NULL, default `''` |
| `created_at` | TIMESTAMP(tz) | NOT NULL, default `now()` |
| `updated_at` | TIMESTAMP(tz) | NOT NULL, default `now()` |

Indexes: `idx_tasks_user_id` (user_id),
`idx_tasks_status_id` (status_id).

### Lookup tables (`id SMALLINT PK`, `code TEXT UNIQUE`)

`task_status`, `task_repeat`, `task_day_of_week`, `task_priority`,
`task_category`. The code set is owned and seeded by the migration
`upgrade()` (the source of truth) and cached once per process
(`pg_tasks_repo._load_lookups_sync`) — do not restate it in full here.
Examples below are non-exhaustive; see the migration for the full seeded set:
- `task_status`: `Not started`, `In progress`, `Done`, `Archived` (examples, non-exhaustive — see migration for the full seeded set).
- `task_repeat`: `Нет`, `Ежедневно`, `Еженедельно`, `Ежемесячно` (examples, non-exhaustive — see migration for the full seeded set).
- `task_priority`: `🟡 Важно`, `🔴 Срочно` (examples, non-exhaustive — see migration for the full seeded set).
- `task_category`: `👥 Люди`, `💳 Прочее`, `🐾 Коты` (examples, non-exhaustive — see migration for the full seeded set).

### Domain object

`core/repos/pg_tasks_repo.py:Task` (`@dataclass`) exposes lookup **codes**,
not ids: `status`, `priority`, `category`, `repeat`, `day_of_week` are mapped
from `*_id` via the cache (`_to_task`). Datetime columns are surfaced as ISO
strings (`deadline`, `reminder`, `completed_at`, `created_at`,
`last_edited`←`updated_at`); empty string when null.

## Operations & contract

All writes go through `PgTasksRepo` (async facade over `asyncio.to_thread`
sync helpers). Lookup resolution is fuzzy: `_match` tries exact code, then
case-insensitive substring either direction, then a default
(`pg_tasks_repo._match`). Callers pass Notion-shaped `props` dicts; the repo
extracts/normalizes them — a leftover of the Notion-era interface.

- **who writes** — a user's action writes a task only through `core/deeds`;
  `tests/test_tasks_write_guard.py` fails on any other writer and lists the
  exceptions with their reasons (the reminder flow's bookkeeping, a timezone
  change, the undo of an assistant's write, the sitter flags, a one-off script).
- **create** — `core/deeds.create` (ADR-0079), the one way a task appears: the
  bot, the Mini App form, the agent, MCP, the budget checklist, list reminders,
  birthdays, cat health, Arcana's «в Nexus», bookings and trips. No owner, no
  task. A dated task with no reminder gets its deadline ping when the entry has
  somebody to send to, otherwise from the periodic re-arm; `ping=False` for a
  birthday, which is pushed separately. A reminder is added by the entry, never
  by the service. A scheduler failure keeps the record. Priority and category
  default to «Важно» and «Прочее».
- **the write itself** — `create(_db_id, props)`. Extracts `Задача`/`Статус`/
  `Приоритет`/`Категория`/`Дедлайн`/`Напоминание`/`Длительность` and the
  owning user from the `🪪 Пользователи` relation. Guarantees: `status`
  defaults to `Not started`, `priority` to `🟡 Важно`, `category` to
  `💳 Прочее` when unresolved; dates parsed via `_parse_iso` (naive → UTC).
  Returns the new id as `str`, or `None`. `repeat_*`/`parent_task_id` are NOT
  set on create. `duration_min` at creation was a gap fixed by #26x — the
  classifier's task schema now has a `duration` field
  (raw text, e.g. "2 часа") that `handle_task_parsed`
  (`core.duration.parse_duration_minutes`) converts to minutes and threads
  through to `create()`'s `props["Длительность"]`; before that, duration
  mentioned in the same message as task creation was silently dropped
  (only settable afterward via the `_apply_edit` `field == "duration"`
  edit command).
- **create from text (button)** (#373) — the «Задача» buttons of the unknown-text
  and Arcana-or-task questions go through `create_task_from_text` and then the
  normal `_do_save_task`, never straight to the repo. Dates come from
  `core.date_extract.parse_when` (no LLM; a time-of-day word shifts the hour via
  `apply_daypart`). A phrase with «напомни» sets only the reminder; any other
  dated phrase sets the deadline (all-day when no time) plus the default
  reminder. The title loses only the recognised date tail (`strip_when_text`).
  Nothing is saved silently wrong: reminder with a date but no time → ask the
  time; reminder with no understood date, or a time already past → ask when.
  The acting user is `query.from_user`, not `query.message.from_user` (the bot).
- **create from the Mini App** (#373) — `POST /api/tasks` takes `reminder_min`
  (minutes before the task's date+time, 0 = at that moment): the reminder is
  stored in `tasks.reminder` and the job is armed at once. A reminder needs both
  date and time of the task and must still be in the future; otherwise the
  response is 400 and nothing is created.
- **subtasks** — the "📋 Подзадачи" button (`core/subtasks_handler.py`,
  one factory router shared by both bots) writes child items into 🗒️ Списки
  with a relation back to the parent task/work. It does NOT create `tasks`
  rows and does NOT populate `parent_task_id`. Contract consequence:
  `parent_task_id` is a self-FK present in the schema but not written by the
  task-creation/subtask flow.
- **status change** — `set_status(id, code)` (fuzzy-matched),
  `set_in_progress`, `set_archived`. All stamp `updated_at = now()`. A code
  that matches nothing → no-op `False` (status never silently corrupted).
- **field edit** — `set_props(id, props)` maps Notion fields
  (`Задача`/`Статус`/`Приоритет`/`Категория`/`Повтор`/`День недели`/
  `Время повтора`/`Дедлайн`/`Напоминание`/`Время завершения`/`Заметка`) onto
  columns; no-op if nothing but `updated_at` resolves.
- **repeat fields** — `set_repeat_fields(id, repeat, day_of_week,
  repeat_time)` sets `repeat_id`/`day_of_week_id`/`repeat_time`.
- **done / reopen** — actions of `core/deeds` (ADR-0079), never a status write.
  Every entry calls them; see "Done and reopen" below.
- **reschedule** — reminders are APScheduler jobs keyed `reminder_{id}` /
  `deadline_{id}`, rebuilt (not stored) from the `reminder`/`deadline`
  columns. A timezone change keeps the moment of one-off tasks and re-reads
  recurring ones by the local clock (`core/tz_change.py`, see
  [TIMEZONE.md](TIMEZONE.md)); "⏳ Отложить" reschedules a single task.
- **move** — `core/deeds.move` (ADR-0079), the one way a user changes a date:
  the words and the reply in the bot, «⏳ Отложить», the Mini App postpone and
  edit, MCP, a booking moved by the friend or the admin. A date with no time
  keeps the task's time of day. A moved deadline takes the reminder by the same
  delta unless one is given; if that lands in the past it is not set, and said.
  A given reminder in the past is refused. Postponing a reminder (snooze, the
  answer to «когда напомнить?», a reply to the reminder, «напомни …») takes the
  deadline along; editing the reminder field does not. A task with a standing
  meeting (or one that could not be looked up) is the exception: only the
  reminder moves, the deadline and the meeting stay, nothing goes to the friend,
  and the answer names the meeting's time and says if the reminder is after it.
  The meeting moves only when the task itself is moved: a deadline in the bot, a
  date in the app. A linked meeting: the bot moves it and tells the
  friend; the app asks first (409 `meeting`, resent with `meeting: true`) and
  refuses a taken slot; MCP refuses such a task. Jobs are set again: the
  reminder, else the deadline ping. The scheduler's own moves (quiet hours, an
  unanswered cycle, a time-zone change) are not this action.
- **cancel** — `core/deeds.cancel` (ADR-0079), the one way to «Archived»: the
  words and the answer «отмени», the card, the reminder menu, the Mini App,
  `/delete`, the agent's «Вернуть», the cats, a cancelled booking, block or
  trip. Jobs and the reminder message go. A standing meeting ahead: where there
  are buttons the entry asks «Отменить и встречу?» and «нет» changes nothing;
  without buttons (`/delete`, the agent) the meeting stays and the answer says
  so. A failed cancel of the meeting keeps the task. The reminder menu's «вернуть»
  is `deeds.restore`.
- **edit** — `core/deeds.edit` (ADR-0079): title, category, priority, duration,
  «visible to friends», a note (appended), the cat, «in progress». The words in
  the bot, the reply to the card, the correction after creating, the Mini App,
  a booking renaming its task. An unknown category or priority is refused and
  said (the app refuses the whole request), never replaced or half matched. A
  cancelled task is not edited. A new title reaches the scheduled job at once.
  Dates are «move», a status that closes or opens is «done», «cancel»,
  «reopen». The sitter's flags (`core/care.py`) stay their own writer.
- **recurring** — `repeat_time` (free text, parsed by
  `tasks._parse_repeat_time`) drives the next-run time and interval; the
  `repeat` code drives the period. Reminders advance per cycle rather than
  the task reaching a terminal state.

## Deferred expense (`note`)

A task whose text mentions money that will be spent *at the deadline*, not now
("прийти к нотариусу в среду, оплата 1250"), is classified as a single `task`
item with the raw mention in `note` — the classifier does **not** emit a
separate `expense` (see `core/classifier.build_system`). On completion of a
non-recurring task, `tasks._expense_from_note_on_done` →
`finance.expense_from_task_note` parses an amount from `note`
(`_parse_user_amount`) and, if found, writes a real `💸 Расход` transaction
dated today (reusing `_write_one_time_expense`) with a Haiku-picked category
(`_ONE_TIME_PARSE_SYSTEM`, default `💳 Прочее`) and posts "📤 Записал расход".
No amount in `note` → nothing written, completion is never blocked.

## Timezone resolution for deadline/reminder parsing (#26x)

All Haiku prompts that extract a clock time from free text embed a "Сейчас:
..." anchor built from a resolved offset — never the raw stored `tz_{tg_id}`
directly. `nexus/handlers/tasks.py:_get_effective_tz(uid, text)` (Arcana
sister: `arcana/handlers/work_preview.py:get_effective_tz`) resolves:

1. **Override** — an explicit zone/city mention in `text` itself
   (`core.location.resolve_offset`, e.g. "13:00 мск", "по питерскому
   времени", "UTC+3") wins, with no side-effect write to `tz_{tg_id}` (that
   remains the exclusive job of `/tz` / "я в Питере" → `set_user_location`).
   Needed for travel: a message can be sent from the *old* stored timezone
   about a time meant in the *destination* one.
2. **Stored fallback** — no override in `text` → `_get_user_tz(uid)` as
   before.

The resolved offset must be threaded consistently from parse to persistence
within one user turn — a second, unrelated fetch of the stored tz at save
time would silently discard the override. `handle_task_parsed`
stashes the resolved offset on `data["_tz_offset"]`; `_do_save_task` prefers that value over a fresh `_get_user_tz` call.
Single-turn paths
(`handle_last_task_clarify`, `handle_reschedule_reminder`, the entry point
`nexus_bot.process_text` that computes `tz_offset` for `classify()`) resolve
once and use the same local variable throughout.

## The record card (Nexus, #693)

One action of the owner gives at most one message. A task, a note and a Memory fact are built by `core/record_card.py`:
a bold name, then only what is set, joined with « · ». At most two buttons: «↩️ Вернуть» and «✏️ Изменить».
A task is never asked about: a date without a time takes the default reminder hour; a reminder that cannot be set is
said on the card («напоминания нет: …»).

## Invariants

- **Status set** is exactly `task_status.code` (FK-enforced):
  `Not started` → `In progress` → `Done`, plus `Archived`. No free-text
  status.
- **Active queries exclude `Done` and `Archived`** (`_list_active_sync`,
  and the reminder-restore queries). `active(include_in_progress=False)`
  additionally drops `In progress`. Active list is ordered by `priority_id`
  ascending, nulls last.
- **A recurring task never reaches `Done` by «done».** Every «done» closes a
  cycle, the ✅ on a reminder of a task with a deadline included; the task stays
  `In progress` with `completed_at` marking the last completion. Only `finish`
  closes a series (a cat's course ended).
- **Recurring-without-reminder is revived on startup.** `restore_reminders_
  on_startup` pass 3: a non-terminal task with `repeat_time` set but
  `reminder IS NULL` gets its first future run computed from `repeat_time`,
  persisted to `reminder`, and scheduled
  (`active_recurring_without_reminder`). Pass 1 reschedules future
  reminders; pass 2 advances/handles past-due ones.
- **Deadline pings are re-armed on startup too** (pass 4,
  `active_with_future_deadline_no_reminder`, #212). A deadline job is only
  created when the task has no reminder (#69) and was previously never
  rebuilt after a restart — so a deadline-only ping was lost silently on
  every deploy. Pass 4 reschedules `_schedule_deadline_check` (with the same
  `recipients` fan-out as reminders). A deadline already in the past is not
  re-sent as a late ping — only future ones are re-armed.
- **Reminder jobs are re-armed from PG every 90 s, not only on startup**
  (`reminder_resync` `IntervalTrigger`, `restore_reminders_on_startup(periodic=True)`,
  #210). APScheduler keeps jobs in memory and loses them on every restart
  (frequent `auto-pull` + `watchfiles` on `nexus/`/`core/`/`miniapp/`); the
  interval sweep + the 120 s grace in `_schedule_reminder` mean a missed
  reminder arrives within ~90 s instead of on the next deploy. In `periodic` mode pass 1
  (re-arm future, `replace_existing`) and pass 3 (revive `reminder IS NULL`)
  run as normal, and pass 2 handles missed **one-off** reminders. A **recurring**
  reminder is left alone while its cycle is running (a periodic pass 2 would
  fire «⏰ Пропущено … переношу» on top of the live «🔔 Напоминание» before the
  user answers); once the time of the **next cycle** has come
  (`core.reminder_scheduler.next_cycle_due`: reminder + one step of the series)
  and there was no answer, the series is shifted by `shift_cycle` (#370), so it
  never stands until a restart. All missed cycles cost one message, and the shift
  is written to PG before it is sent, so a restart afterwards sends nothing.
- **`restore_reminders_on_startup` iterates distinct `user_id`s, not raw
  `allowed_ids`, and a reminder fans out to every TG chat of its owner**
  (#211). Kai's two Telegram accounts share one `user_id` (#202); the old
  per-`tg_id` loop scheduled each task once per account under the same job id
  `reminder_<task>`, so the second `add_job(replace_existing=True)` clobbered
  the first and the reminder reached only the last account in `allowed_ids`.
  Now there is one job per task; `_schedule_reminder(recipients=[...])`
  delivers the ping to all of the owner's chats at fire time (a per-target
  `send_message`, failures logged and skipped). The live create path still
  schedules to the single creating chat; the 90 s sweep upgrades it to the
  fan-out job on its next pass. With `OWNER_NOTIFY_TG_ID` set, the accounts of
  the owner are replaced by that one at send time (`core.owner_chat`, #633),
  so jobs and open threads made before the setting follow it too.
- **A one-off reminder is nulled once it has fired** (`clear_reminder`, #206).
  Both when it fires live (`_schedule_reminder.send_reminder`) and when
  pass 2 delivers it late as «⏰ Пропущено», `reminder` is set to `NULL`
  afterwards — otherwise `active_with_past_reminder` (filters only
  `Done`/`Archived`) would return the task again on the next restart and
  re-send the missed ping. Recurring tasks are untouched by `clear_reminder`:
  their `reminder` is advanced to the next cycle by pass 2 / the callback
  handlers instead.
- **Pass 2 advances a recurring reminder in PG *before* sending the late
  «⏰ Пропущено» notification** (#206 follow-up). If the process is
  auto-reloaded (frequent deploys → auto-pull + watchfiles) between the
  `send_message` and the `set_props` that moves the reminder forward, the
  next pass 2 would see the reminder still in the past and send «⏰ Пропущено»
  again — the same duplication `clear_reminder` fixed for one-off reminders.
  Ordering the PG advance first makes it idempotent across restarts; the
  cost is losing a single missed-notification if `send_message` then fails
  (the next cycle still pings).
- **Calendar feed** (#372, `core/booking/tasks_feed.py`, ADR-0047): Apple Calendar can subscribe to a tasks-only `.ics`
  (`/feed/nexus/<token>.ics`) that rings at a task's `reminder`, else its `deadline` (an all-day deadline without a reminder: 10:00
  in the owner's zone). It reads `tasks` by `user_id` only, drops done/archived/overdue/practice/booking-linked tasks, and gives a recurring
  task as one event for the cycle its row holds. A reminder-only task is in the feed but still does not block a booking slot
  (`busy.py`). Contract details: `docs/specs/BOOKING.md`.
- **Streaks are not in `tasks`.** They live in two SQLite tables in
  `data/nexus_streaks.db` (per-task + global daily); verified no other streak
  writer in the codebase as of e938907 (only `core/task_streaks.py` writes
  `task_streaks`, and `core/day_streak.py` writes `streaks` plus a
  `streak_calls` log; arcana has none, the Mini App only delegates to these):
  - per-task streak — `core/task_streaks.py` (table `task_streaks`,
    PK `(user_id, task_id)`); extended only for repeating tasks. Rule:
    same-day completion is a no-op; completion exactly one period after the
    last extends `current` (`best = max`); otherwise `current` resets to 1.
    Daily streaks are lazily reset when a day is missed
    (`reset_broken_streaks`); weekly/monthly are not auto-reset. Written
    by `done` and by the sitter's cycle.
  - global daily streak — `core/day_streak.py`, incremented by the owner's own
    `done` from any entry (`source` = `bot_task_done`, `bot_recurring_done`,
    `miniapp_…`); not by the sitter and not by `finish`. Same-day repeat calls
    are no-ops (idempotent on `last_activity_date`). It has **no lazy decay** —
    the counter only drops inside `update_streak` when the last activity is
    older than yesterday (no `reset_broken_streaks` for the global table).
- **`reminder`/`deadline` are projections.** APScheduler jobs are derived
  from these columns and rebuilt on startup; the columns are the source of
  truth, the jobs are disposable.

## Done and reopen (`core/deeds`, ADR-0079)

`done(task_id, user_id, tg_id, …)` — the entries: the Mini App `/done`, the ✅
button, a reply «сделано» to the reminder, the text «сделала …», pick and
multi-pick, «this expense closes the task», the checklist, the status edit and
the grouped reminder message.

- **Owner** — an empty `user_id`, a foreign task and a task with no owner are
  «not found». A cancelled task answers «closed» and is not revived.
- **Twice is once** — the claim is one conditional update: a one-off not yet
  closed, or a series whose `completed_at` is before today in the owner's zone.
- **One-off** — `Done`, `completed_at`, jobs removed, linked booking completed.
- **Series** (a `repeat` code or a `repeat_time`) — the anchor is the reminder,
  else the deadline. A past day or today → both dates move to the first cycle
  strictly after today and the jobs are set again (`shifted`); a later day →
  `marked`, dates stay. The rule is `plan_done_shift`, shared with Arcana works.
  A series with only a repeat time steps as a daily one with that interval.
- **Both** — a journal row, the daily streak (and the task's own for a series),
  the live reminder message closed. Each effect runs on its own: a failure is
  logged and the record stays.
- **Expense from the note** — a sum in `note` (a number with a currency,
  read by `core/deeds/money.py`; the model only picks the category) is written as
  an expense once per cycle of the series and told («Записал расход»; in the app next to «Отменить»). Not by
  «this expense closes the task», the sitter or `finish`. Which expense a cycle
  wrote is kept in `data/task_expenses.db`; «Отменить» and `reopen` remove it.
- **Question about a sum without a currency** (#657) — the note has a payment word and a number without a currency
  that stands right by it (`money.asked_amount`; any other word in between means no question): `done` returns `Done.ask`, the bot and the app show «Записать расход N ₽?» with «Да» / «Нет».
  `confirm_expense` writes it (category «Прочее», no model), `decline_expense` closes it, `reopen` and the app's
  «Отменить» drop the question and remove what «Да» wrote. One answer per cycle.
- **reopen** — `Not started`, `completed_at` cleared, jobs set again, that
  expense removed.
- **The sitter** (`sitter_advance`) — steps the series from the cycle they name;
  the cycle row is the journal; no daily streak, no expense.
- **finish** — closed for good, a series too: a cat's course or visit ended.
- **Listing** — `GET /api/tasks` returns `done_today` (recurring and
  `completed_at` is today in the user's timezone) and `next_date`.

## Lifecycle / status model

```
create → Not started ──────────────▶ In progress ──done──▶ Done  (reopen → Not started)
                                   └────────────────▶ Archived (set_archived)
recurring done:     stays In progress, completed_at=now, deadline/reminder advanced
```

`completed_at` is set for both terminal `Done` (one-shot) and per-cycle
recurring completion; for recurring it is the "done this cycle" marker the
Mini App uses to hide the task until the next run.

## Callers

- Actions — `core/deeds` (done, reopen; the scheduler and the expense of a note
  are ports registered by `nexus/handlers/tasks.py`).
- Bot — `nexus/handlers/tasks.py`: parse/create, the words of «done»,
  reminder restore, timezone reschedule;
  `core/day_streak.py` (global daily streak).
- Shared — `core/subtasks_handler.py` ("📋 Подзадачи" → 🗒️ Списки relation).
- Repos — `nexus/repos/tasks_repo.py` (seam) → `core/repos/pg_tasks_repo.py`
  → `core/repos/tasks_tables.py`.
- Mini App — `miniapp/backend/routes/tasks.py` (`GET /api/tasks`,
  serialize), `miniapp/backend/routes/writes.py` (status write +
  per-task/global streak update; `POST /api/tasks` create is
  idempotency-guarded for the offline write queue — #189 / ADR-0025),
  `miniapp/backend/routes/streaks.py`
  (`reset_broken_streaks` + `get_user_task_streaks`).

## Model routing (from code)

`nexus/handlers/tasks.py` uses Haiku exclusively
(`claude-haiku-4-5-20251001`): parsing date/priority/category/repeat from
free text and short ADHD advice lines. No Sonnet, no Opus in the tasks path.
Reads/writes/status/streak logic are pure SQL/SQLite — no LLM. Deferred-expense
category resolution on completion also runs on Haiku
(`finance.expense_from_task_note`).

## Verify against code

- `alembic/versions/h8c9d0e1f2a3_nexus_tasks_pg.py` — tables + seeded codes
- `alembic/versions/cd34ef56a1b2_drop_dead_notion_id_columns.py` — notion_id dropped (#149)
- `alembic/versions/df56a1b2c3d4_rename_user_notion_id_to_user_id.py` — user_notion_id → user_id (#144)
- `alembic/versions/a7b8c9d0e1f2_tasks_note.py` — `note` column
- `alembic/versions/b1c2d3e4f5a6_task_duration_and_shared.py` — `duration_min`, `shared` (#241/#242)
- `core/repos/tasks_tables.py` — SQLAlchemy Core definitions
- `core/repos/pg_tasks_repo.py` — `Task` dataclass, lookup cache, `_match`,
  create/status/props/repeat, reminder-restore queries, `clear_reminder` (#206),
  `active_with_future_deadline_no_reminder` (#212); `create`/`_create_sync`
  accept `duration_min` from `props["Длительность"]` (#26x)
- `nexus/repos/tasks_repo.py` — repository seam (`clear_reminder`)
- `core/deeds/__init__.py`, `core/deeds/expenses.py`, `core/deeds/ports.py` — done and reopen
- `nexus/handlers/tasks.py` — create, `mark_done`/`done_text`, the ports,
  `restore_reminders_on_startup` (`periodic` param — #210; pass 4 deadline
  re-arm — #212), `_schedule_reminder`/`_schedule_deadline_check` (`recipients`
  fan-out — #211), `_parse_repeat_time`, `_update_user_tz` (zone change, #387),
  Haiku `ask_claude` calls; `_apply_edit` — NL field
  edits, incl. `duration` (#241) and `shared` (#242); `_get_effective_tz`,
  `_haiku_parse_reminder_dt` (#26x — per-message tz override);
  `handle_task_parsed` converts `data["duration"]` → `data["duration_min"]`
  at creation time (#26x), `_do_save_task` persists it and the card shows it
- `core/booking/tasks_feed.py`, `tests/test_nexus_tasks_feed.py` — calendar feed of tasks (#372)
- `core/location.py` — `resolve_offset`, `get_user_tz`, `CITY_TZ` (#26x)
- `core/duration.py` — `parse_duration_minutes`/`format_duration` (#241, #26x)
- `core/shared_items.py` — `shared_items_summary` reads `tasks.shared` (+
  `nexus_lists.shared`) for Zarya's friend-chat context (#242, see
  `docs/specs/BOOKING.md`)
- `core/booking/busy.py` — busy-interval length honors `duration_min` (#241)
- `nexus/nexus_bot.py` — `reminder_resync` interval job (90 s, #210)
- `core/reminder_scheduler.py` — `next_cycle_due`, `_restore_missed` periodic branch (#370)
- `tests/test_recurring_unanswered.py` — three-day walk on both bots
- `core/date_extract.py` — `strip_when_text`, `apply_daypart` (#373)
- `tests/test_task_reminder_from_button_and_form.py` — button and form creation (#373)
- `tests/test_done_entries_agree.py` — every entry of «done» ends in the same state (ADR-0079)
- `tests/test_recurring_done_shift.py` — the shift of a series, bot vs Mini App (#374)
- `core/classifier.py` — `build_system` future-task-money → `note` rule;
  `type=task` schema `duration` field (#26x)
- `nexus/handlers/finance.py` — `expense_from_task_note`, `_write_one_time_expense`
- `core/task_streaks.py` — per-task streak store + rules
- `core/day_streak.py` — global daily streak
- `core/subtasks_handler.py` — "📋 Подзадачи" factory router → 🗒️ Списки
- `miniapp/backend/routes/tasks.py` — `GET /api/tasks`
- `miniapp/backend/routes/writes.py` — `/done` and `/reopen` call `core/deeds`
- `miniapp/backend/routes/streaks.py` — per-task streak read/reset
