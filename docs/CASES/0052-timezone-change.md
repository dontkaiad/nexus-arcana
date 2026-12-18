# ADR-0052 — Changing the time zone: one-offs keep their moment, series keep their clock

- **Issue:** #387 (epic #377)
- **Status:** Accepted
- **Date:** 2026-12-18
- **Relates to:** ADR-0043 (unified reminder engine), ADR-0026 (booking slots in works), #170 (one location writer), #267 (UTC in PostgreSQL)
- **Code conforms to:** `core/tz_change.py`, `core/tz_display.py`, `nexus/repos/pg_tasks_repo.py`, `arcana/repos/pg_works_repo.py`, `tests/test_tz_change.py`
- Update this ADR in the same PR that changes the rule of what a zone change does to stored times.

## Context

Reminders and deadlines are `timestamptz`, but the old `_reschedule_all_for_tz` re-wrote every future reminder to «the same local hour in the new zone».
For a recurring task that is right; for a one-off («call at 14:00 Moscow time») it moved the real moment by the difference of the zones. The Mini App city
change did not call it at all, so the same move gave different data depending on where it was made. A failure of the model while parsing a city silently
set UTC+3, which moved every series.

## Decision

1. A one-off keeps its instant; a recurring record keeps its wall clock; an all-day date keeps its day. The rule lives in two repository methods
   (`rebase_tz`) called from one function, `change_user_tz`; the bot, `/tz` and the Mini App call only that function.
2. A record remembers the zone its time was set in (`tz_offset`) so the screens can show the original next to the converted time. The column is written
   where the time is written (repositories), not by each caller: callers already serialise times with an explicit offset, so the repository reads the
   zone from the value.
3. Showing is a pure function (`core/tz_display.py`) used by pushes, lists and the Mini App API, so the three cannot disagree.
4. The zone is never guessed: a failed or unsure model leaves everything unchanged.

## Alternatives considered

- **Keep only the old rule and fix the one-offs by storing everything as local wall strings.** Rejected: a wall string without a zone is exactly what
  `timestamptz` replaced (#267); a move would then rewrite every row, and the instant could not be shown.
- **Convert at read time instead of rewriting the series base** (store a series as a wall clock plus a zone). Rejected for now: every reader of
  `reminder` / `deadline` (scheduler, restore passes, Apple Calendar feed, booking busy calculator) would have to learn it; rewriting the base keeps them
  untouched.
- **Write the zone from the callers.** Rejected: more than a dozen writers; the repositories are the single place every write passes.

## Consequences

- A move touches rows of one owner in two small updates; going there and back restores the instants.
- A time written with a UTC suffix, a naive value or a half-hour offset leaves the zone of setting unchanged (unknown stays unknown, shown without brackets).
- `tz_offset` is one value per record: if the reminder and the deadline of one record are edited in different zones, the later edit wins.
- Half-hour zones are out of scope: the zone is stored in whole hours everywhere.
- The Arcana process re-arms its jobs in the periodic re-arm (≤ 90 s) after a change made in the Nexus process, because an instant job does not move when only a
  series base moved.
