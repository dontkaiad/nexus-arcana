# Booking

## What lives here

Times others may book, bookings and trips. Not here: the owner's own tasks and works (they make slots busy).

## Shelves

Availability windows, meeting types, bookings, blocks.

## Where it is

- `booking`: `context`, `start_at`, `end_at`, `status`, `requester_name`, `user_id`
- `booking_availability`: `weekday`, `specific_date`, `start_time`, `end_time`
- `booking_meeting_type`, `booking_block`
- Service: `zarya` (the booking bot); the booking site is served by `nexus`. Reads: `core/booking/repo.py`, `core/booking/slots.py`, `core/booking/busy.py`. Writes: `core/booking/repo.py`, `zarya/handlers.py`, `miniapp/backend/routes/booking.py`, `miniapp/backend/routes/booking_requester.py`; the kinds of practice are in `core/booking/kinds.py` (only a consultation: no work is taken without a diagnosis).
- The owner's screen is one, `miniapp/frontend/src/booking/Booking.jsx`, with two sides: Nexus shows the meetings and says only that a request waits in Arcana, Arcana shows the consultations. The hours are common; what belongs to the other side is «занято», without a name.
- The site's page is `miniapp/backend/booking_web/index.html`; its living sky is `miniapp/frontend/src/booking-site/` on the renderer of `src/sky`, built into one file by `vite.booking.config.js`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=booking: when, never who.
- Code: `core/booking/repo.py:list_bookings`, `core/booking/slots.py:free_slots`.

```sql
SELECT start_at, end_at, status FROM booking WHERE user_id = :owner AND end_at >= now() ORDER BY start_at LIMIT 20
```

## Traps

- Free slots come from explicit windows only.
- `zarya` has its own image: a module it imports must be copied by `zarya/Dockerfile`.
- In a group nothing personal is said (`zarya/privacy.py`).

## Full spec (only to change the model)

[BOOKING.md](../specs/BOOKING.md)
