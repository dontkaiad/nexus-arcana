# BOOKING — data-model contract (heylark Booking, #23 / ADR-0026)

Code conforms to: 6d03370. (+ #26x: linked-task exclusion in `busy_intervals`
to stop double-counting a booked meeting; + `works.duration_source`, ADR-0043; + Nexus tasks feed, #372, ADR-0047; + Zarya conversation memory, #498, ADR-0066; + Zarya in group chats, ADR-0067; + the new site and the requester's own actions, #578, 679afa67.) This spec describes the booking
data model as of that commit; update it in the same PR that changes the model.

> Contract, not snapshot. Describes the persistent model, the guarantees of
> each operation, and the invariants — the things that should not drift with
> ordinary commits. Enumerations point at the code constant that owns them
> rather than restating it. Every claim is verifiable from the files in
> "Verify against code". Design rationale and alternatives live in
> [ADR-0026](../CASES/0026-booking-architecture.md) — this doc is the
> up-to-date model, the ADR is the historical decision record.

## Purpose

Friends book Kai's time; Arcana guests request a tarot/ritual session.
`booking.heylark.dev` is the web front (one site for every role, see «Web front»), `@heylark_booking_bot` (Zarya) is the chat concierge. Both talk
directly to the same `core/booking/` domain (PG) — no HTTP between them.
Free/busy is computed from Kai's own internal events (Nexus tasks, Arcana
works, other bookings, manual blocks), not an external calendar.

## One slot model, opt-in per context

`context ∈ ('friends', 'arcana')` on every table row, both driven by the
**same windows-based algorithm** (`core.booking.slots.free_slots`):
`booking_availability` rows for that `context` (recurring by `weekday` XOR
one-off by `specific_date`, #232) → concrete slots (stepped by
`slot_minutes`, meeting must fit before the window closes) → drop slots
inside `min_notice_hours` / past `max_advance_days` → drop slots overlapping
`busy_intervals()` (below), widened by each window's own buffers. **A day
with no matching `booking_availability` row shows zero slots** — nothing is
bookable until Kai explicitly opens a window for it.

#243 note: friends briefly had a windows-free "any free hour 13:00–23:00 MSK
is bookable" model (#233) — reverted after Kai found an always-wide-open
calendar unwelcome ("было бы лучше чтобы по умолчанию всё было занято и я
сама решала какие слоты выкатить"). Friends and Arcana now share the exact
same mechanism (add a window via `POST /booking/availability` with
`context="friends"` or `"arcana"`) — the only difference is who's allowed to
see/book the resulting slots (`core.auth_grants.booking_role`) and what
confirming a booking creates (Linkage, below).

## Free/busy aggregation

`core/booking/busy.py:busy_intervals(user_id, start, end)` returns every
`BusyInterval` (source `task`/`work`/`booking`/`block`) the owner is
committed to in `[start, end)`, merged via `merge_intervals()`:

- **Nexus tasks** — any active (not `Done`/`Archived`) task with a `deadline`
  is a busy point. A task with only a `reminder` is **not** busy (a reminder
  is a poke, not a commitment). The chores of the cats and of the Atelier (their
  category, or `cat_id`) hold no slot: they come only with `include_all_day`,
  marked `light`, and the calendar shows them to the owner alone. **Excluded**: a task referenced by
  `booking.nexus_task_id` on an active booking — that task was auto-created
  by `linkage.py` to mirror the booking in "Мой день", and the `booking`
  source below already represents the same real-world commitment with its
  own authoritative span. Without this exclusion the same meeting showed up
  as two separate intervals (#26x) — a short "task" block (its shadow
  task's own `duration_min`, wrong or missing) alongside the correct-length
  "booking" block.
- **Arcana works** — any active work with `scheduled_at` set.
- **Bookings** — rows in `BLOCKING_BOOKING_STATUSES = ("pending", "confirmed")`,
  using their real `start_at`/`end_at`. `label` is `"{requester_name} · {note}"`
  (name + booking topic/reason) when both are set, else whichever is present
  (#26x — previously name only, the topic was invisible in the booking view).
- **Manual blocks** — `booking_block` rows (vacation, "не беспокоить").

Task/work duration: `tasks.duration_min` / `works.duration_min` if set,
else `DEFAULT_BUSY_MINUTES = 60` (per-row fallback — see #241).

## Schema

Migrations: `d4e5f6a7b8c9` (initial tables), `f7c8b9a0d1e2` (`work_status`
gains `scheduled`), `a8b9c0d1e2f3` (`booking_availability.specific_date`,
#232), `b1c2d3e4f5a6` (`tasks.duration_min`/`shared`, `works.duration_min`,
`nexus_lists.shared`, #241/#242). SQLAlchemy Core mirror: `core/booking/tables.py`.

### `booking_availability` — windows, both contexts (see above)

| Column | Type | Notes |
|---|---|---|
| `id` | BigInteger | PK |
| `user_id` | Text | owner |
| `context` | Text | `'friends'` \| `'arcana'` — each context's slots come only from its own rows |
| `weekday` | SmallInteger | nullable, 0=Mon..6=Sun — XOR with `specific_date` (CHECK `booking_availability_day_xor`, #232) |
| `specific_date` | Date | nullable — one-off window, XOR with `weekday` |
| `start_time` / `end_time` | Time | window bounds |
| `tz` | Text | default `'Europe/Moscow'` |
| `slot_minutes` | Integer | default 60 |
| `min_notice_hours` | Integer | default 12 |
| `max_advance_days` | Integer | default 60 |
| `buffer_before_min` / `buffer_after_min` | Integer | default 0 — widen the busy-check around each candidate slot |
| `active` | Boolean | default true |

### `booking_meeting_type`

Optional labeled meeting kinds a guest/friend can pick (`slug`, `title`,
`duration_min` default 60, `location_kind`/`location_value`,
`requires_approval`, `color`, `active`). Not required for a booking to exist. The kinds of
practice (`core/booking/kinds.py:KINDS`) are the owner's rows of `arcana`, written on the first
request of that list (#578); no migration seeds them.

### `booking`

| Column | Type | Notes |
|---|---|---|
| `id` | BigInteger | PK |
| `user_id` | Text | owner (Kai) |
| `context` | Text | `'friends'` \| `'arcana'` |
| `meeting_type_id` | BigInteger | FK → `booking_meeting_type.id`, `ON DELETE SET NULL` |
| `requester_tg_id` | BigInteger | nullable |
| `requester_name` | Text | resolved via `core.auth_grants.get_display_name(tg_id)` first (the `people` registry), falls back to whatever the caller passed, then `"tg:<id>"`. Resolved ONCE at booking creation and baked into the row — adding/editing a `people.display_name` entry later does NOT retroactively update `requester_name` on existing bookings; those need a manual backfill (#26x) |
| `requester_contact` | Text | free-form |
| `start_at` / `end_at` | TIMESTAMP(tz) | NOT NULL |
| `hours` | Numeric | nullable |
| `status` | Text | `'pending'` \| `'confirmed'` \| `'declined'` \| `'cancelled_by_owner'` \| `'cancelled_by_requester'` — see `BLOCKING_BOOKING_STATUSES` for which hold a slot |
| `note` | Text | **the meeting's purpose**, not the requester's name (#239) — "barbecue at the park", not "meeting with Alex"; required (non-empty) for both contexts (`BookBody` model_validator) |
| `source` | Text | `'web'` \| `'tg_dm'` \| … — where the booking came from |
| `hold_expires_at` | TIMESTAMP(tz) | nullable |
| `nexus_task_id` / `arcana_work_id` | Text | set by `link_booking` once confirmed (see Linkage) |
| `token` | Text | opaque id for guest-side status/cancel links |
| `created_at` / `decided_at` | TIMESTAMP(tz) | |

Confirmation rule: `status = "confirmed"` immediately for `context="friends"`
(trusted — Kai or an approved friend); `"pending"` for `context="arcana"`
(unknown guest, needs Kai's approval) — `miniapp/backend/routes/booking.py:
booking_book`.

### `booking_block`

Manual "unavailable" ranges (`start_at`, `end_at`, `reason`) — vacation, "не
беспокоить". Always UTC-aware `TIMESTAMP(tz)`; a caller passing a naive
datetime must attach an explicit offset (`+03:00` for Kai's MSK-entered
ranges) — `_parse_dt` treats a timezone-less string as UTC, not MSK (#240).

## Trip phrase («уезжаю с X по Y», admin only)

`core/booking/trip.py` + `zarya/handlers.py:on_trip` (registered before the quick-booking handler). No LLM: a trip verb (уезжаю, улетаю,
отъезд …) AND a date range in one message. Year omitted → the **next** such date (today included); the end is the first such date not
before the start. Refused with a message: "по" before "с", a past explicit year, longer than 180 days, no month anywhere, a non-existent
date. Writes (direct SQL, no token): a `booking_block` "Отъезд" (00:00 start day – 23:59 end day MSK; the usual linked 🚫 task is created
too) and a Nexus task «Выбрать ситтера для котов (dd.mm–dd.mm)» with a reminder: tomorrow 12:00 MSK, or 14 days before a departure that
is more than 14 days away. Idempotent by block dates and task title (a Done task does not count as existing). The reply has a
«❌ Отменить» button: removes the block (and its 🚫 task) and archives the sitter task unless it is already Done.

## Linkage (confirmed booking → Nexus/Arcana)

`core/booking/linkage.py`, direct SQLAlchemy-Core writes (Zarya's narrow
image ships the table defs but not the full repos):

- `context="friends"` → a `tasks` row: `title = "☕ " + note` (the purpose,
  #239) falling back to `"☕ Встреча: {requester_name}"` if `note` is empty;
  `note` field on the task = `"с {requester_name} · бронь #{id} · {hours} ч
  · {source}"`; `deadline` = booking start; no `reminder` (Zarya owns
  booking reminders, not the task).
- `context="arcana"` → a `works` row: title and `category` follow the kind of
  practice (`core/booking/kinds.py:WORK_CATEGORY`, `DEFAULT_CATEGORY` without one),
  `status = 'scheduled'` (🗓 Запланировано, seeded by `f7c8b9a0d1e2`),
  `scheduled_at` = booking start.
- `link_booking(b)` is idempotent (repeat calls with an already-linked
  booking are a no-op) and writes the created id back onto
  `booking.nexus_task_id`/`arcana_work_id`.
- `unlink_booking(b)` archives the linked task/work on cancellation.
- `update_linked_time(b)` (#220/B7) re-points the linked task's `deadline` or
  work's `scheduled_at` after a reschedule; never raises if unlinked.

## Nexus tasks feed (#372, ADR-0047)

A second outbound `.ics`, separate from the booking feed (which is unchanged and has no alarms): only the owner's Nexus tasks, so Apple
Calendar can notify about them. Built by `core/booking/tasks_feed.py` straight from `tasks`, not from `busy_intervals`.

- **Token:** its own (`tasks_feed_token`, another HMAC label than `feed_token`); neither opens the other feed; no `SESSION_SECRET` → off.
- **Contents:** open tasks with a deadline or a reminder (reminder-only included, as a short event; they still do not block Zarya slots,
  `busy.py` is untouched). Never: Arcana works, bookings, blocks, client names, practice categories, tasks tied to a booking, done/archived,
  overdue, sitter tasks during a care period. `tasks.user_id` must equal the owner (rows with an empty owner are not returned). A recurring
  task is one event for its nearest cycle (no `RRULE`); the UID is stable (`nexus-task-<id>@heylark`).
- **Alarm** (`IcsEvent.alarm_at` → `VALARM`): at the reminder; else at the deadline; an all-day deadline without a reminder at 10:00 in the
  owner's zone. A past alarm is not written.
- **The URL is a secret:** not logged; `uvicorn.access` lines are filtered (`RedactFeedTokens`).

## API (`miniapp/backend/routes/booking.py`)

Auth seam: `booking_principal` (session cookie or service token) →
`Principal{role, uid, tg_id}`, `role ∈ {"admin","friend","guest"}` from
`core.auth_grants.booking_role`. Endpoints, non-exhaustive grouping (see the
file for the full route table):

- **Public read**: `GET /booking/public`, `/booking/slots`, `/booking/calendar`,
  `/booking/tip`, `/booking/me`, `/booking/request/{token}`, `/feed/{token}.ics`.
- **Booking**: `POST /booking/book` (owner gets a Zarya DM in addition to the
  log-topic post — `notify_user(..., bot="zarya")` to the owner's chats,
  `core.owner_chat.owner_chats`, #238, #633). Field lengths are capped in `BookBody`; `meeting_type_id` must be an
  active kind of the same context; without a session a name and a way to answer are
  required, and requests plus moves are limited per address per day (`ANON_PER_DAY`,
  in memory).
- **The requester's own booking** (#578, `routes/booking_requester.py`; who counts is
  `is_requester`): a booking made while signed in belongs to that account, one made
  without signing in to whoever holds its token. `GET /booking/mine` (session
  required); `POST /booking/request/{token}/move` (a free slot of the same context,
  the length is kept, a practice goes back to `pending` and its work is unlinked);
  `POST /booking/request/{token}/note`; `GET /booking/request/{token}/event.ics`
  (confirmed only); `POST /booking/{token}/cancel` (requester or owner). Moving a
  `friends` booking also needs the role that books one. `GET /booking/request/{token}`
  says `can_change` for this visitor. How to answer a requester (`contact`) is in the
  owner's lists and private messages only.
- **History/reschedule** (#220/B7): `GET /booking/history` (any status, last
  50, newest first); `POST /booking/{booking_id}/reschedule` (conflict-checked
  against `busy_intervals` excluding the booking's own id, then
  `reschedule_booking` + `update_linked_time`, DMs the requester).
- **Owner admin** (role=admin only): `GET/POST/PATCH/DELETE /booking/availability`,
  `/booking/meeting-types`, `/booking/blocks`; `GET /booking/requests` +
  `POST /booking/requests/{id}/confirm|decline`; `GET /booking/feed-url`.
- **Nexus tasks feed** (#372, below): `GET /feed/nexus/{token}.ics` (token, no login);
  `GET /api/booking/nexus-feed-url` (Mini App initData) → `{"url": "webcal://…"}`.

`POST /booking/book` takes a time only inside an open window, its whole length
(`core/booking/slots.py:covers`); the owner (`admin`) books any time (#584). Zarya escapes the requester's name,
purpose and contact in every message (`tests/test_zarya_escaping.py`).

`AvailBody` requires exactly one of `weekday`/`specific_date` (XOR,
model_validator mirrors the DB CHECK). `BookBody` requires non-empty `note`
in both contexts, and so does `POST /booking/request/{token}/note`; Zarya asks for it before she books. Only `arcana`
waits for the owner's approval, a friend's meeting is confirmed at once.

## Web front (#578)

`miniapp/backend/booking_web/index.html`, one static file; the design is
`docs/prototype/booking/`. Times are shown in Moscow time.

- A guest starts on practice; meetings need a `friend` or `admin` role, a guest is offered to sign in.
- Tokens of one's bookings are kept in the browser (`localStorage`), the status is read from `/booking/request/{token}`.
- The owner sees the same site plus one link to «Запись» in Nexus.
- `GET /admin` on the booking host serves the previous page (`admin.html`) to role `admin` only, anyone else is sent to `/`.
- `/assets/*` of the booking host are long-cached and versioned by the `?v=` of the link (`miniapp/backend/app.py`).
- Browser scenarios: `miniapp/frontend/e2e/site.spec.mjs` (the API is invented there).

## Shared items (#242 — Zarya → friends)

Not part of `core/booking/` itself, but consumed by the same bot: Kai can
flag a Nexus task (`tasks.shared`) or a Списки item (`nexus_lists.shared`) as
visible to friends. `core/shared_items.py:shared_items_summary(user_id)`
returns a short "title (human date hint)" list of active shared items
(`sold`/`archived` excluded), which `zarya/classifier.py` mixes into the
system prompt for `role="friend"` chat replies — Zarya decides in-character
whether and how to mention them, never reads them out as a list. Setting the
flag: tasks via the NL edit-record flow ("расшарь задачу X" / "скрой задачу
X", `core/classifier.py:_SHARE_RE` → `nexus/handlers/tasks.py:_apply_edit`
field `"shared"`); list items have no NL setter yet, only the column.

## Duration (#241)

`tasks.duration_min` / `works.duration_min` (nullable Integer) override the
default 1h busy-interval length per row (see Free/busy aggregation above).
Set via the same NL edit-record flow, field `"duration"` — human text
("2 часа", "30 минут", "полчаса", clock range "с 14 до 17") parsed by
`core/duration.py:parse_duration_minutes`, not by the LLM.

`works.duration_source` (`'user'` | `'auto'`, default `'auto'`) says who wrote
`works.duration_min`: the Zarya slot of a ritual/spread with an explicit time
(`_slot_fields`, always the default 60) is `'auto'`, a duration the user gave
(work parser, Mini App) is `'user'` and is never overwritten by the slot. The
busy calculator honors both; only `'user'` also moves the deadline ping to the
end of the task (ADR-0043). A task has no slot, so any task duration is user-set.

## Zarya (`@heylark_booking_bot`)

Deterministic-first: `wants_slots()` regex + slash commands handle ordinary
traffic at zero LLM cost; only genuinely unrecognized text reaches
`zarya/classifier.py:classify_zarya()` (one call of the `zarya` role). Group-chat gate:
`_bot_addressed()` requires a DM, an `@mention`, or a reply to Zarya's own
message before either the regex path or the model fallback responds — Zarya
never reacts to un-addressed group chatter. Non-owner users cannot add Zarya
to a group (`on_membership_changed` kicks her back out).

A reply to a booking is what the meeting is for, unless it begins with a command: «перенеси на пятницу в 19», «перенеси на
сегодня до завтра» (`parse_move`, the owner only) moves it, what is not said stays as it was; «отмени» points at the button.
Words that are not understood are asked again and never written.

### What a group chat may see (ADR-0067)

A group answer is written as if a stranger reads it; `zarya/privacy.py` is the one point that decides.

- Every router handler declares `flags={"audience": PUBLIC | PERSONAL}`; an undeclared one is treated as personal.
  Guard: `tests/test_zarya_privacy.py`, which also needs a scenario for each handler.
- A personal answer to the owner goes to her private chat and the group gets one short line; if the private chat
  cannot be written to, the group gets only a line that says so. An edit of a group message replaces its text and buttons.
- Free windows and booking work in a group for everyone; a booking's purpose and the busy list are not repeated there.
- The model gets neither the owner context nor shared items for a group message.
- Nexus and Arcana answer in private chats only (`core/middleware.py:WhitelistMiddleware`).

### Conversation memory (ADR-0066)

- `zarya/history.py`: recent lines of both sides per (chat, person, role); the limit and lifetime are its `LIMIT` and `TTL`.
- Only addressed messages are stored. Answers made by code are stored as one line without times or task titles.
- Day of a follow-up: the current message, then memory (`zarya/formatting.py:follow_up_day`), then the model's `day`.
- "Later" / "earlier" after one shown day (`day_shift`) move to the nearest day with windows in that direction, not
  before today and within `_SLOT_DAYS`; a day named in the message wins. Rules only.
- The model never states free windows or times; history is passed to it as data.
- A sincere question whether she is a human or a bot gets an honest answer (rule in `ZARYA_SYSTEM`).

### Lesson: role wiring and how to test the bot (2026-11-09)

- **The role must be set by an OUTER middleware.** In aiogram 3 a plain `dp.message.middleware(...)` runs *after* the filters, so a filter
  that takes `role` (`_is_trip`, `_is_quick_booking`, `_is_agenda`) always sees the default `"guest"` and never matches. Zarya's wiring
  is `zarya/bot.py:build_dispatcher()` (`outer_middleware`); `main()` uses it and a test pins that.
- **Test the bot through a real `Dispatcher`, not by calling handlers directly.** A direct call skips filters, handler order and middleware,
  which is exactly where this bug lived (the trip phrase never reached `on_trip` in production while every handler unit test was green).
  Pattern: `tests/test_zarya_trip_hint.py` (`build_dispatcher()` + `Message.answer` intercepted + a call counter on the Haiku classifier).

## Verify against code

- `core/booking/tables.py` + `alembic/versions/{d4e5f6a7b8c9,f7c8b9a0d1e2,a8b9c0d1e2f3,b1c2d3e4f5a6}` — schema
- `core/booking/busy.py` — free/busy aggregator, per-row duration;
  `linked_task_ids` exclusion of `booking.nexus_task_id` from the task
  source (#26x)
- `core/booking/tasks_feed.py` + `core/booking/ics.py` (`alarm_at`) — Nexus tasks feed (#372); `miniapp/backend/server.py:RedactFeedTokens`;
  `tests/test_nexus_tasks_feed.py`
- `core/booking/slots.py` — `free_slots`, one windows-based algorithm for both contexts (#243)
- `core/booking/repo.py` — CRUD, `reschedule_booking`
- `core/booking/linkage.py` — `link_booking`/`unlink_booking`/`update_linked_time`
- `core/auth_grants.py` — `booking_role`, `get_display_name` (`people` registry)
- `core/shared_items.py` — `shared_items_summary`
- `core/duration.py` — `parse_duration_minutes`/`format_duration`
- `miniapp/backend/routes/booking.py` — full route table + `AvailBody`/`BookBody` validators
- `miniapp/backend/booking_web/index.html` — web front; `admin.html` — the previous page, owner only
- `miniapp/backend/routes/booking_requester.py`, `core/booking/kinds.py`; `tests/test_booking_requester.py`, `miniapp/frontend/e2e/site.spec.mjs`
- `zarya/` — bot; `zarya/classifier.py` — model fallback + shared-items prompt injection; `zarya/history.py` — conversation memory; `tests/test_zarya_context.py`
- `nexus/handlers/tasks.py:_apply_edit` — `duration`/`shared` field branches
- `core/classifier.py` — `_EDIT_RE`/`_SHARE_RE`/`_EDIT_PARSE_SYSTEM`
