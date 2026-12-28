# ADR-0082: the computer rings first, Telegram says what stayed unanswered

Status: accepted, 28 December 2026. Issue #704. Builds on ADR-0072 (one live message per reminder).

## Context

The owner works at a Mac with the web app open. She notices a notification of the system and swipes away a Telegram message.
The calendar feed (ADR-0047) gives such notifications, but it is read-only: a task cannot be answered from there. A native
app is planned later and once, for the phone too; a small one now would be a third interface to keep.

## Decision

- **Web push of the site that is already open.** A service worker (`miniapp/frontend/public/sw.js`) shows the reminder with
  «Сделано» and «Через час». A press on the notification brings the open tab forward and opens the card there, without a
  reload; an unfinished text in another card is kept, the new card waits for a press. No tab: a new one with the card.
- **One reminder rings in one place at a time.** `core/follow_up.py` keeps deciding when to ring; `_deliver` chooses where. The
  computer first; Telegram when the push service refuses (at once), when the computer has not confirmed that the notification
  is on the screen (45 s: asleep, Chrome closed), or when nothing was done with it for 5 minutes. Opened or closed by hand
  counts as seen: Telegram does not repeat it, the next ring comes by the usual rules.
- **Nothing is lost on a restart**: the state is in the card of ADR-0072, the 90 s sweep does what the lost job would have done.
- **A press is the same press** as under the Telegram message (`follow_up.press`): the log, the streak, the repeats, the meeting.
- **The calendar feed has no alarms while a browser is subscribed.** They come back when notifications are switched off.
- **The subscription and the server's key are SQLite in `data/`** (`desk_push.db`): the web app and the Nexus bot are one process.
  The key pair is made on the first use, nothing goes to `.env`. The page tells its subscription on every visit, so a lost
  file repairs itself.
- **The push service sees no text**: the payload is encrypted for the browser. The server posts only to the push services of
  known browsers, because the address comes from outside.

## Not done

- **Arcana**: her bot is another process. She gets the channel when works move to the shared actions (#377, stage 3).
- **The phone** keeps Telegram; the offer is shown on a wide screen only.

## Alternatives

- **A native app in the menu bar**: better buttons, one more interface to keep. Later, whole, together with the phone.
- **Both channels at once**: the same thing twice is what makes her swipe.
- **`setTimeout` in the page**: a tab in the background is slowed down and may be frozen.
- **Own encryption by RFC 8291** instead of `pywebpush`: less to install, more to defend.

## Trade-offs

- macOS hides the buttons of Chrome's notifications under «Параметры» unless the pointer is over them.
- Chrome must be running. «Shown» means that Chrome has handed the notification to macOS: a Focus mode or notifications
  switched off for Chrome in the system are caught only by the 5 minutes.

## Checked by

`tests/test_desk_push.py`, `miniapp/frontend/e2e/desk.spec.mjs` (the real worker in a real browser).
