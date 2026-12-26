# ADR-0079: one implementation of every action on a task

Status: proposed, 26 December 2026. Issue #648, epic #377 (stage 3), #368. What the entries do today:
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

- A one-off task: «Done», `completed_at` set, jobs removed.
- A repeating one (a repeat code **or** a repeat time, for the sitter too): the cycle closes by `plan_done_shift`, once per
  local day. The sitter keeps their own contract: they name the cycle (`cycle_due`), the series steps from that cycle,
  and the cycle row is the guard. The owner's daily streak counts only the owner's own «done».
- `reopen` returns «Not started», clears `completed_at` and sets the jobs again. «Отменить» right after an action returns
  the whole previous state, the log, streaks and meeting status included, as now. The bot gets no new undo.

### Move, edit, create

- A move keeps the time of day unless a time is given; the jobs are set again after every change of a date or a title.
- A new reminder in the past is refused in every entry.
- A status edit is not an edit: «Done», «Archived» and «Not started» call `done`, `cancel`, `reopen`.
- An unknown category or priority is refused and said, never replaced or half matched.
- A retried relative move (`days`) counts once: the route takes the idempotency key the create route already uses.
- A task is not created without an owner, the booking's tasks included. A dated task with no reminder gets its deadline
  ping from any entry.

### Open, waiting for the owner

| # | Question | Recommended |
|---|---|---|
| 1 | ✅ on a reminder of a repeating task that has a deadline: close the cycle, or «in progress» until the deadline? | close the cycle: a reply, the app and the grouped message already do |
| 2 | An amount in the task's note: written as an expense on every «done» of the owner, or only on «done» said in words? | every «done» of the owner, said in the chat; never twice for one task |
| 3 | The deadline moves: does the reminder move with it? | yes, by the same delta, unless a reminder is given in the same request |
| 4 | The task of a meeting is moved in the app: move the meeting and tell the friend (as the bot does), or refuse? | move and tell, and show it in the answer |
| 5 | Such a task is cancelled: cancel the meeting at once, or ask «отменить и встречу?» | ask, where there are buttons (bot and app); `/delete` and the agent's undo leave the meeting |
| 6 | A dated task gets a reminder by itself: where? | where it was said in words (bot, agent); the app's form and MCP save only what was chosen |

Until answered, today's behaviour of these six stays.

## Order

One action per PR, the old path removed in the same PR: **1** done and reopen (with the move of the repo and the streak to
`core/`), **2** move, **3** cancel and restore, **4** edit, **5** create (`core/task_create.py` is the base). Then the
guard test: the tasks table is imported for writing only by the adapter, and the adapter's writing methods only by the
service; each exception has its reason. One table of scenarios runs through every entry and compares the rows, the log and
the jobs: one-off, repeating with and without a time, overdue, a cat's task, one with a meeting, a double press, another
time zone, after midnight.

## Considered

- **A shared helper called by each handler.** That is what `complete_recurring_task` is; the entries still added their own
  lines around it, and drifted.
- **Database triggers for the log and the status.** The streak, the jobs and the chat message are outside the database.
- **Merging `tasks` and `works` first.** Rejected in ADR-0002; a store interface gives one behaviour without it.
- **A version column against concurrent edits** (#377, «одну запись изменили с двух устройств»). Needs a migration and has
  no offline writer yet; conditional updates cover the double press. Left for the offline client.
