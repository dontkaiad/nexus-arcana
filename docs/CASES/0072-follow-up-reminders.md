# ADR-0072: one live message per reminder, repeats and buttons without a model

Status: proposed (the pull request is not merged until the owner says so). Issue #492, items 3, 4 and 6.

## Context

A reminder was a message sent once. An unanswered one stayed where it was, a deadline added a second message with another
button set, a restart reported «Пропущено», and «Не сделал» asked for a new time in free text that went to the model.

## Decision

- **One record, one live message** (`core/follow_up.py`, both bots). A deadline ping or a repeat removes the previous message
  and puts a new one at the bottom; an answer edits the message in place.
- **Repeats**: after an hour, then once at 19:00; at most three rings a day per record; nothing on the bot's own initiative
  between 22:00 and 09:00. Times the owner set herself ring whenever they are.
- **Several unanswered** records share one message, each with its own buttons.
- **A day without an answer** (22:00): the record moves to the same hour tomorrow, silently, with «Вернуть». After three such
  moves the bot asks once whether it is still needed. A meeting or a call (by the words of the title) and a record with a
  booking are never moved: the bot asks whether it happened. A recurring record is one line and its series is moved by the
  engine as before.
  A record whose deadline is still ahead is not moved: the deadline rings by itself.
  «Не буду делать» / «Отменилось» keep «↩️ Вернуть» on the same message until the end of the day: it puts back the
  status, the dates and the jobs. With a booking still ahead, one press writes nothing to the other person: the bot asks
  «Отменить запись и сообщить?» («Отменить и сообщить» / «Оставить»; the latter leaves both the record and the booking).
  A booking already cancelled and announced stays cancelled when the record is taken back. Both bots, one code
  (`core/booking/owner_cancel.py`); the old Arcana «delete» button goes the same way.
- **Buttons without a model**: «Через час», «Вечером», «Завтра», «На неделе» (three days on, a weekend goes to Monday),
  «Другое время», «Не буду делать». A typed date or time is read by code when the whole phrase is a date or a time; anything
  else goes to the model.
- **An edit made elsewhere wins.** A record whose time was changed or removed in the app is not moved, asked about or
  restored over: the message says so and loses its buttons.
- **No dead buttons**: a message Telegram will not delete loses its keyboard; a thread dropped after a week says so;
  «Сделала» on an older message still closes an open record.
- **Zones and the daily cap**: a change of zone moves the thread with it; a deadline later the same day counts into the three.
- Each bot speaks in its own gender (`ReminderAdapter.feminine`).
- **Rules apart from the channel**: `core/follow_up_rules.py` is pure; the state is on the server in `data/follow_up.db`.
  An answer given elsewhere changes the record in PostgreSQL, and the message closes on the next sweep (up to 90 s).
- The `journal` table records sends, repeats, moves, undos and answers without titles. It is the source of the «after»
  measurement that item 0 could not take.

## Alternatives

- **A job per repeat in APScheduler**: jobs live in memory and are lost on every deploy; a sweep over stored state is not.
- **A PostgreSQL table**: a migration for state that is derived and lives at most a week. It becomes the right choice when a
  second channel (the app) reads it from another process. (Web push, ADR-0082, lives in the same process.)
- **Keeping two button sets** for reminder and deadline: two messages for one record.

## Checked by

`tests/test_reminder_sim.py`: a month of random scenarios on the real dispatchers of both bots with a fake Telegram that
fails on purpose. CI runs a short version; `SIM_SCENARIOS=10000` runs the long one.

## Trade-offs

- A meeting is recognised by words; an unusual title is treated as an ordinary task and can be moved (with «Вернуть»).
- A meeting without the word is not asked about.
- A reply to a shared message is not tied to one record; the buttons are.
- Messages sent before the change keep the old buttons; their handlers stay.
- A deadline that passed while the bot was down is still not pinged (as before this change): catching up would ring every
  overdue record at once on the first deploy.
