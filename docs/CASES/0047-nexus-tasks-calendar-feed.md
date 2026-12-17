# ADR-0047 — A separate `.ics` feed with Nexus tasks only, for Apple Calendar notifications

- **Status:** Accepted
- **Date:** 2026-12-17
- **Relates to:** ADR-0026 (booking feed, §5), ADR-0043 (reminders), ADR-0038 (practice tasks hidden from MCP), issues #372, #367
- **Code conforms to:** `core/booking/tasks_feed.py`, `core/booking/ics.py` (`IcsEvent.alarm_at`), `miniapp/backend/routes/booking.py`
  (`/feed/nexus/{token}.ics`, `/api/booking/nexus-feed-url`), `miniapp/backend/server.py` (`RedactFeedTokens`),
  `miniapp/frontend/src/App.jsx` (`AppleCalendarButton`), `tests/test_nexus_tasks_feed.py`
- Update this ADR in the same PR that changes what the feed may contain.

## Context

The booking feed (ADR-0026) is a read-only view of the owner's *busy time*: tasks with a timed deadline, Arcana works, bookings and manual
blocks. It has no alarms, leaves out tasks that only have a reminder (a reminder is a poke, not a commitment), and shows Arcana and friends.
Kai wants the Nexus tasks to ring on the phone through Apple Calendar notifications, and nothing else.

## Decision

1. **A second feed, not a flag on the first.** `GET /feed/nexus/<token>.ics`. The booking feed keeps its path, token and contents; its
   output is byte-for-byte the same (`alarm_at` is optional and unset there; a test pins that it has no alarms).
2. **Its own token.** HMAC of `nexus-tasks-feed:<user_id>` under `SESSION_SECRET`: a different label, so neither token opens the other
   feed. Without `SESSION_SECRET` the feed is off (the booking feed's `dev-only-secret` fallback is deliberately not inherited).
3. **Built from `tasks` only.** Not from `busy_intervals`: that aggregator mixes works, bookings and blocks and keeps its own meaning
   ("what blocks a slot"), which this feed must not change. A reminder-only task now appears in the feed and still does not block a Zarya
   slot; a test asserts both on the same row.
4. **Contents.** Open tasks of the owner with a deadline or a reminder, within 120 days. Dropped: done and archived, overdue (the event is
   entirely in the past; an all-day deadline before today's local date), tasks tied to a booking (`booking.nexus_task_id`, someone else's
   meeting), practice categories (the single filter `routes/tasks.py:hidden_from_mcp`, passed in and required, with no permissive
   default), sitter tasks during a care period (as for reminders). A recurring task is one row that holds only its nearest cycle, so it
   is one event without `RRULE`; the UID `nexus-task-<id>@heylark` is stable, so Calendar moves the same event when the cycle shifts.
5. **Alarm.** `VALARM` (display, absolute `TRIGGER;VALUE=DATE-TIME`) at the reminder; without one at the deadline; an all-day deadline
   without a reminder at 10:00 in the owner's zone. An alarm already in the past is not written. A task with a reminder but no deadline is a
   15-minute event at the reminder. The all-day date is the UTC date the bot stores (as `_deadline_wall` does), so it does not drift
   with the zone; the zone only decides "today" and the 10:00 alarm.
6. **Isolation.** The query filters `tasks.user_id == owner` strictly: unlike `busy.py` (which also takes rows with an empty owner) it never
   returns ownerless rows, and an empty `user_id` gives an empty feed (#367).
7. **The URL is a secret.** The Mini App button (`GET /api/booking/nexus-feed-url`, initData auth, `Cache-Control: no-store`) returns a
   `webcal://` link and hands it to the system; the page never shows or logs it. The server logs nothing about the feed path, and a filter
   on `uvicorn.access` blanks the token (installed after `uvicorn.Config`, which reconfigures its loggers); it covers the old feed's
   path too. Reverse-proxy access logs are outside this repository.

## Alternatives rejected

- **Alarms in the booking feed.** It would change a feed that Kai already uses, put Arcana and bookings next to alarms, and break "the old feed
  is not touched".
- **Letting `busy_intervals` return reminder-only tasks.** It would make reminders block slots for friends.
- **One token for both feeds.** Whoever holds the booking link could read the tasks.
- **A rotating or per-device token.** No place to store it and no one-time need; the link can be changed by changing `SESSION_SECRET`
  (which also signs login sessions, so this is a last resort).

## Trade-offs

- Apple Calendar polls a subscription on its own schedule (minutes to hours), so a new or moved task rings only after the next fetch.
- A task overdue by its deadline leaves the feed even if its reminder was snoozed into the future; the bot still pings that reminder.
- The all-day writer in `ics.py` takes the date in Moscow time by convention, so the feed builds all-day events at Moscow midnight of the
  right date; changing the writer would touch the old feed.

## Rollback

`git revert` the commit. No schema change; the old feed and its token are untouched.
