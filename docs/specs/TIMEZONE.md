# TIMEZONE — what happens to times when the owner changes time zone

Code conforms to: `96ffea98` (+ this change: #387, ADR-0052; #421). Update this spec in the same PR that changes the rule for one-off or recurring
records, the way a zone is shown, or the paths that change a zone.

> Contract, not snapshot. Which categories and columns exist is owned by the code; this document states the rule and where it lives.

## Model

- The owner's zone is a whole-hour offset and her city is a name; both live in the `owner_settings` table, ONE row per owner (`user_id`), whatever
  number of telegram accounts she writes from (#468; before that one row per account in `user_settings`, #421, ADR-0058 section 7). They are not facts
  of Memory. Read the zone only through `core.location.get_user_tz` (the city through `get_user_city`), write both only through
  `core.location.set_user_location`: a change from one account is seen by every account of the same `user_id` at once (the cache of each is
  set), another owner is not touched. An account with no `user_id` works as before: its own `user_settings` row, else the default (UTC+3).
- `user_settings` is only a read fallback (per field) until `scripts/settings_owner_move.py` has copied its rows (dry run by default; where the
  accounts of one owner disagree on a field nothing is written and the owner decides); it is not written any more and is dropped by a later migration.
- Memory holds no zone and no city: there is no fallback read of an old `tz_` / `city_` / `location_` row, and the guard
  `memories_reserved_guard` (migration `e2a4c6b8d0f3`, list in `core/memory_reserved.py`) refuses a live row with such a key on any path. A parser
  that names such a key for an ordinary note gets the prefix cut off (`core/memory.py:parse_and_store`).
- `tasks.reminder`, `tasks.deadline`, `works.reminder`, `works.deadline` are `timestamptz`: an instant. A recurring record is read as a wall
  clock («16:00 every day») in the owner's zone at the time of reading.
- `tasks.tz_offset` and `works.tz_offset` (SmallInteger, nullable): the zone, in whole hours from UTC, in which the time of the record was set.
  Written by the repositories together with the time (an explicit `±HH:MM` suffix of a task time, the offset of an aware work datetime); a
  UTC suffix, a naive value, a fractional-hour offset or a date without a time is not a zone of setting and leaves the column unchanged.
  NULL means unknown and is shown like «same zone». Migration `d4f6a8c0e2b3` filled existing rows with the owner's zone at that moment.

## The rule

A zone change is `old → new` (`core/tz_change.py:change_user_tz`). Only the owner's records that are not Done / Archived are touched.

| Record | Effect |
|---|---|
| one-off task or work | the instant does not change; `tz_offset` keeps the zone of setting (a NULL one is filled with `old`) |
| recurring task or work | reminder and deadline are re-read as the same wall clock in `new` (`core.tz_display.reinterpret`); `tz_offset = new`; counted in the reply |
| all-day date (task `deadline_all_day`, work deadline at local midnight) | keeps its calendar day: re-read in `new` like a recurring one, not counted |

Going `a → b → a` restores every instant. `repeat_time` («HH:MM|every_Nd») is already a wall clock and is not rewritten.

## One path

The bot text, `/tz` of both bots (`core/shared_handlers.handle_tz_command` → `_update_user_tz`) and the Mini App `POST /api/weather/city` all end in
`change_user_tz`: it writes the zone to every account of the owner and the city to the account that asked, rebases the rows in PostgreSQL
(`PgTasksRepo.rebase_tz`, `PgWorksRepo.rebase_tz`) and re-arms the live jobs of its own process (`flow.restore(periodic=True)`; the other bot picks the
change up in its periodic re-arm, jobs being instants).

A zone is changed only from a resolved offset: the city directory (`core.location.resolve_offset`) or the model. If the model fails, answers
`confident: false` or returns an offset outside −12…+14, the zone and the data stay as they were and the owner is told so. A Mini App city outside the
directory sets only the city for the weather.

Reply of the bots (and `message` of the Mini App response): `Пояс UTC+5. Разовые остались в те же моменты, N повторов переставлено по местным часам.`
(the plural form follows N; no recurring → `повторяющихся нет.`; same zone → `Пояс UTC+5, без изменений.`).

## Showing a time

`core/tz_display.py`: the time is shown in the current zone; when `tz_offset` is known and differs, the original goes next to it —
`16:00 (14:00 МСК)`, with a date when the original falls on another day. A zone name is `МСК` for +3, else `UTC+N`. Same zones, unknown zone or an
all-day date: nothing is added.

| Where | How |
|---|---|
| reminder and deadline pushes (`core/reminder_scheduler.py`, Nexus and Arcana) | ` · 16:00 (14:00 МСК)` after the title, only when the zones differ (`ReminderAdapter.origin_tz_of`) |
| `/tasks` and the daily digest | `_format_task_dates(..., tz_offset=, origin_tz=)` |
| Mini App | the API adds `deadline_time_origin` / `reminder_time_origin` (tasks, today) and `time_origin` (scheduled) and, for works, `reminder_time_origin` / `deadline_time_origin`; the client appends them in brackets |

## Verify against code

`core/tz_display.py`, `core/tz_change.py`, `core/location.py`, `nexus/handlers/tasks.py` (`_update_user_tz`, `_format_task_dates`),
`nexus/repos/pg_tasks_repo.py` (`_rebase_tz_sync`, stamping in `_create_sync` / `_set_props_sync`), `arcana/repos/pg_works_repo.py` (`_rebase_tz_sync`,
`_origin_tz`), `miniapp/backend/routes/weather.py` (`set_weather_city`), `miniapp/backend/_helpers.py` (`time_origin`),
`alembic/versions/d4f6a8c0e2b3_tz_offset_origin.py`, `core/repos/pg_settings_repo.py`, `core/repos/settings_table.py`, `alembic/versions/f3b5d7e9a1c4_owner_settings.py`,
`scripts/settings_owner_move.py`, `tests/test_settings_per_owner.py`,
`alembic/versions/a7c9e1b3d5f2_user_settings.py`, `alembic/versions/e2a4c6b8d0f3_memories_reserved_guard.py`, `core/memory_reserved.py`,
`scripts/settings_move.py`, `tests/test_tz_change.py`, `tests/test_settings_move.py`, `tests/test_memory_reserved_guard.py`.
