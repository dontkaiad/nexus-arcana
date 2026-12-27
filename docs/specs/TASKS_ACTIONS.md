# Task actions: what each entry does today

The state before [ADR-0079](../CASES/0079-task-actions.md) (#648, accepted), read from the code. A row leaves this file in the PR
that moves its action into the service; the file is deleted when the guard test is in place.

Columns: **status** of the row, **log** (`task_completions`), **streak** (global daily; a repeating task has its own too),
**jobs** (APScheduler reminder and deadline), **plate** (the live reminder message in the chat), **booking** (the linked
meeting), **twice** (the same press again), **owner** (is the task checked to be the owner's).

## Done and reopen

One implementation: `core/deeds` (`done`, `reopen`, `sitter_advance`, `finish`); described in [TASKS.md](TASKS.md).

## Move

One implementation: `core/deeds.move`, described in [TASKS.md](TASKS.md).

## Cancel

One implementation: `core/deeds.cancel`, described in [TASKS.md](TASKS.md).

## Edit

| Entry | fields | unknown category or priority | owner |
|---|---|---|---|
| text edit (`tasks_edit._apply_edit`) | title, category, priority, status, deadline, reminder, duration, shared, note | category refused, priority becomes «Важно» | by search |
| reply to the card (`_apply_task`) | deadline, reminder, category, priority, note | both refused | by message |
| correction after creating (`handle_last_task_clarify`) | deadline, reminder, category, priority | category refused | last record |
| Mini App `/edit`, `/cat` | title, category, priority, deadline, reminder, duration, cat | **silently kept or fuzzily matched** | yes |
| care (`core/care.py`) | `for_sitter`, `care_label` | — | yes, in the query |
| booking (`linkage.update_linked_title`) | title | — | by booking |

A new title stays old in the scheduled job until the 90 s re-arm.

## Create

| Entry | reminder added by itself | deadline ping armed | owner required | double press |
|---|---|---|---|---|
| bot text and «Задача» button (`tasks_done._do_save_task`) | **yes**, for a dated task | yes | no | pending is popped |
| the agent (`act.add_task`), MCP (`mcp_tasks`) | no | yes | yes | — |
| Mini App `POST /tasks` | no | **no** (until the re-arm) | **no** | idempotency key |
| budget checklist (`finance_budget_save`) | 3 days before | yes | no | finds by title |
| list reminder, checklist parent (`lists_repo`) | as given | no | no | — |
| birthdays | no, pushed separately | no | yes | finds by title |
| cat health (`cat_health._make_task`) | 09:00 | reminder only | yes | — |
| from Arcana (`intent_resolve`) | no | no | yes | pending is popped |
| booking confirmed, block, trip (`linkage.py`, `trip.py`, raw inserts) | trip only | no | **no** (empty owner is written) | finds by link |

## Tasks with no owner

The booking writers put an empty owner when they have none, and the Mini App lets such a task through. Before «no owner
is not found» is switched on: the writers set the owner and the old rows are filled (ADR-0079).

## Writers that stay outside the actions

`rebase_tz` (owner changed time zone), `clear_reminder` after a reminder has fired, the scheduler's series shift on an
unanswered cycle, `scripts/categories_move.py`, migrations. They become named methods of the service or listed exceptions
of the guard test.
