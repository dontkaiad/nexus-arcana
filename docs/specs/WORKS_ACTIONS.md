# Work actions: what each entry does today

The state before works move onto the shared actions (#377 stage 3, [ADR-0079](../CASES/0079-task-actions.md)), read from the
code. Model of a work: [WORKS.md](WORKS.md). The `tasks` and `works` tables stay separate (ADR-0002). A work has no streak.

**Bot** — Arcana chat. **App** — Mini App (`miniapp/backend/routes/writes.py`). **Reminder** — the live reminder message
(`arcana/reminder_adapter.py`). **MCP** — `routes/mcp_practice.py`: it only creates.

## Actions behind the door (ADR-0083)

`arcana/deeds/works` through `core/arcana_gate/works`: **add** (bot preview, App, MCP: owner required, the same open work
is not made twice), **move** (App postpone; a reply that changes a work), **done** (the one of `core/deeds/works.py`,
here journaled). Each write goes to `practice_writes`; «↩️ Вернуть» under the bot's reply takes it back for 7 days
(an added work is archived). The App keeps its own undo.

## Done

One implementation: `core/deeds/works.py` `done`, for every entry (bot text, report and its cancel, checklist, both
reminder buttons, the App, a saved ritual or reading). The owner is required. A one-off: `done`, auto slot released,
linked booking completed, jobs removed. A repeating work: next cycle, `open`, jobs re-armed. A cancelled work stays
cancelled; a second «done» writes nothing. The live reminder message is closed only by its own button; the other entries
leave it to the reminder engine.

**Reopen:** no action. Only the App's undo restores the row (and the booking).

## Move

| Entry | Writes | Jobs | Notes |
|---|---|---|---|
| Bot, button under an old reminder | `reminder` by its own SQL | replaced | refuses a past time; deadline and `tz_offset` stay |
| Reminder «later» | `reschedule_cycle(reminder)` | replaced | status back to `open` |
| Scheduler, unanswered cycle and «вернуть» | `reschedule_cycle(deadline, reminder)` | by the engine | |
| App `…/postpone` | `set_deadline`: the day at 00:00, the clock time is lost | deadline ping if no reminder | a reminder is not moved |
| App `…/edit` date, time | `set_props`; `set_reminder` only when a time is sent | re-armed by the Arcana process | |
| Reply to a bot message | `set_props`, then `reminder` = deadline − 1 day by its own SQL | replaced | |
| A booking changes time (`core/booking/linkage.py`) | `scheduled_at` by its own SQL | none | |

## Cancel

| Entry | Writes | Jobs | Booking | Undo |
|---|---|---|---|---|
| App `…/cancel` | `archived` | not removed here | untouched | App |
| Reminder «Не буду делать» | `archived` | removed | asks first; cancels and tells on «yes» | «Вернуть» until the end of the day |
| `/delete`, text «удали» (`core/deleter.py`) | `archived` | not removed here | untouched | none |
| A booking is cancelled | `archived` by its own SQL | none | it is the source | — |

A repeating work: the reminder skips this time; the other three archive the whole series.

## Edit

| Entry | Fields | Owner checked |
|---|---|---|
| App `…/edit` | date, time, category, priority | yes |
| App `…/duration` | duration | yes |
| Reply to a bot message (`core/reply_update.py`) | category, priority, deadline, notes | by the message's record |
| «убери дату» | clears dates; refuses a repeating work | by the message's record |

## Create

| Entry | Call | Reminder | Deadline ping | Conflicts shown |
|---|---|---|---|---|
| Bot preview, «save» | `create` | given, else first repeat run, else deadline − 1 day | when there is no reminder | see WORKS.md |
| App | `create`, reminder by its own SQL | only if given | re-armed by the Arcana process | — |
| MCP | `create_personal`: no client, no repeat | none | re-armed by the Arcana process | yes |
| Booking confirmed | insert by its own SQL, status `scheduled` | none | none | — |
| A practice with no open work (`core/work_relation.py`) | `create`, closed at once | none | none | — |

## Where the entries disagree

To decide in the PR of each action:

1. Done: entries other than the reminder leave the live message.
2. Postpone in the App loses the clock time and leaves the reminder behind.
3. Cancel: three of four ways do not remove jobs or ask about the booking.
4. Reminder written by own SQL in three places, without `tz_offset` in some of them.

## Order

done/reopen → move → cancel → edit → create, one PR each.
