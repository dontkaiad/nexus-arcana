# ADR-0079: one implementation of every action on a task

Status: accepted, 26 December 2026. Issue #648, epic #377 (stage 3), #368. What the entries do today:
[TASKS_ACTIONS.md](../specs/TASKS_ACTIONS.md).

## Context

Eleven entries close a one-off task and no two groups of them leave the same state: the log, the streak, the scheduled
jobs, the reminder message and the linked meeting depend on where the press was. The same holds for moving, cancelling,
editing and creating. Some entries never check whose task it is.

## Decision

### The service

`core/deeds/`: the actions `create`, `done`, `reopen`, `move`, `cancel`, `restore`, `edit`. A «deed» is what a task and a
work have in common.

- The service imports nothing of `nexus/`, `arcana/`, `miniapp/`. The tasks table and its PG adapter move to
  `core/repos/`; Zarya's image already copies `core/`.
- It works through a small **store** interface (read one by owner, write, log a completion, find codes). Tasks have the
  store now; works get one when Arcana becomes a module. Tables stay apart (ADR-0002), and the service never asks which
  kind it holds, only what the store can do (as `ReminderAdapter` does for reminders, ADR-0043).
- What only a running bot has is a **port** given at start-up: the scheduler, the reminder message in the chat, the
  expense from a note. A process without them (Zarya, a script) writes the row and leaves the jobs to the 90 s re-arm.
- The daily streak moves from `nexus/handlers/` to `core/`.
- An action returns what happened (`done`, `already`, `closed`, `not_found`, the new dates, what was done to the meeting).
  Words, buttons and reactions stay in the channel. So do the channel's own limits: MCP still refuses a repeating, a
  sitter, a cat or a booking task (ADR-0039).

### Rules for every action

1. **Owner is required.** Empty `user_id` is refused; a task of another owner, and a task with no owner, is «not found».
   The owner is part of the `WHERE` of the write itself.
2. **Twice is once.** The claim of an action is one conditional update in the database, so two presses at once cannot both
   win. A repeated `done` answers `already`; a closed (cancelled) task answers `closed` and is not revived.
3. **The row first.** Then the log, the streak, the message, the jobs, the meeting, each on its own: a failure of one is
   logged and reported, never rolls the record back and never stops the others.
4. **Every entry gets every effect**: the log, the owner's streak, the jobs set to what the row now says, the reminder
   message closed, the linked meeting handled.
5. **Dates** are the owner's wall clock in their zone; UTC+0 is a zone, not «unknown».

### Done

- Every «done» closes a cycle, the ✅ on a reminder of a repeating task with a deadline included.
- A one-off task: «Done», `completed_at` set, jobs removed.
- A repeating one (a repeat code **or** a repeat time, for the sitter too): the cycle closes by `plan_done_shift`, once per
  local day. The sitter keeps their own contract: they name the cycle (`cycle_due`), the series steps from that cycle,
  and the cycle row is the guard. The owner's daily streak counts only the owner's own «done».
- A cat's course or visit that ended closes its task for good, a series too (`finish`): not the owner's «done», so no
  streak and no expense.
- `reopen` returns «Not started», clears `completed_at` and sets the jobs again. «Отменить» right after an action returns
  the whole previous state, the log, streaks and meeting status included, as now. The bot gets no new undo.

### Move, edit, create

- A move keeps the time of day unless a time is given; the jobs are set again after every change of a date or a title.
- A repeating task moved in the plan of the day or the week (a drag, the tiles of the card, «На завтра») moves this one time
  (`once`, #751). The row keeps where the cycle stands by its series, `tasks.series_reminder` and `tasks.series_deadline`, on the
  owner's wall clock; «done», an unanswered cycle and the sitter count the next one from there and clear it. A postponed
  reminder leaves the kept place alone. The exact day and hour under «Ещё» move the series itself, its repeat time included.
- A new reminder in the past is refused in every entry.
- Postponing a reminder («⏳ Отложить», the answer to «когда напомнить?», a reply to the reminder, «напомни …») takes the
  deadline along; editing the reminder field (the form, a field edit in words) does not. With a standing meeting a
  postponed reminder moves alone: the deadline and the meeting stay, the friend hears nothing, the answer says so.
- A booking moved by the friend or the admin moves its task the same way, the reminder included.
- A move that moved the meeting offers no «Отменить»: the friend is told already.
- A moved deadline takes the reminder with it by the same delta, unless the request gives a reminder of its own. A
  reminder that would land in the past is not set, and the answer says so.
- A dated task gets a reminder by itself only where the date was said in words (the bot, the agent). The app's form and
  MCP write only what was chosen.
- A status edit is not an edit: «Done», «Archived» and «Not started» call `done`, `cancel`, `reopen`.
- An unknown category or priority is refused and said, never replaced or half matched.
- A retried relative move (`days`) counts once: the route takes the idempotency key the create route already uses.
- A task is not created without an owner, the booking's tasks included. A dated task with no reminder gets its deadline
  ping from any entry.

### Money written from a note

A task may carry an amount in its note, to be spent when it is done.

- A sum is a number with a currency (₽, руб, тыс, «500 р», «20к»), read by the code; the model only picks the category.
- Every «done» of the owner writes the expense and says so; the app shows the sum next to «Отменить».
- Once per cycle, not once per task: a repeating task writes it each cycle, a second press writes nothing.
- «Отменить» and `reopen` remove that expense.
- A task closed by the expense itself («this expense closes the task») writes no second one.
- The sitter's «done» writes none.
- A number without a currency next to a payment word (#657) is not money by itself: after «done» the bot and the app ask
  «Записать расход 500 ₽?» with «Да» and «Нет». No answer writes nothing; «Да» writes once per cycle, into «Прочее», and no
  model is asked. Asked only when the
  number stands right by the payment word; a date, a time, a phone, an identifier, another currency and a number under 50
  are not asked about.

### The linked meeting

- Moved in the bot by words: as before, the meeting moves and the friend is told.
- Moved in the app: one question first, «Перенести и встречу? Друг получит сообщение». «Нет» changes nothing, neither the
  task nor the meeting. A new time that is taken is refused, with the reason.
- MCP refuses to move such a task.
- Cancelled: where there are buttons, ask. Where there are none (`/delete`, the agent's undo), the meeting stays and the
  answer says so.

### Tasks without an owner

Booking, blocks and trips could write a task with an empty owner; rule 1 would make such a task impossible to close. So the
rule is switched on only after: the writers set the owner; the old rows are counted (numbers by kind only) and filled by a
script with a dry run, a dump and `--apply` on the owner's «go apply».

## Order

| PR | What |
|---|---|
| 1a | the adapter, its table and the daily streak move to `core/`; two fixes (the sitter's series with only a repeat time, UTC+0) with a test each; no other change of behaviour |
| 1b | the owner in booking, blocks and trips; the script for the old rows |
| 1c | the service, `done` and `reopen`; the old paths removed |
| 2–5 | move; cancel and restore; edit; create (`core/task_create.py` is the base) |
| last | the guard test: the tasks table is imported for writing only by the adapter, and the adapter's writing methods only by the service; each exception has its reason |

One table of scenarios runs through every entry and compares the rows, the log, the jobs and the expense: one-off,
repeating with and without a time, overdue, a cat's task, one with a meeting, one with an amount in its note, a double
press, undo, another time zone, after midnight.

## Considered

- **A shared helper called by each handler.** That is what `complete_recurring_task` is; the entries still added their own
  lines around it, and drifted.
- **Database triggers for the log and the status.** The streak, the jobs and the chat message are outside the database.
- **Merging `tasks` and `works` first.** Rejected in ADR-0002; a store interface gives one behaviour without it.
- **A version column against concurrent edits** (#377, «одну запись изменили с двух устройств»). Needs a migration and has
  no offline writer yet; conditional updates cover the double press. Left for the offline client.
