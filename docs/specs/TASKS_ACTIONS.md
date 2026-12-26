# Task actions: what each entry does today

The state before [ADR-0079](../CASES/0079-task-actions.md) (#648, accepted), read from the code. A row leaves this file in the PR
that moves its action into the service; the file is deleted when the guard test is in place.

Columns: **status** of the row, **log** (`task_completions`), **streak** (global daily; a repeating task has its own too),
**jobs** (APScheduler reminder and deadline), **plate** (the live reminder message in the chat), **booking** (the linked
meeting), **twice** (the same press again), **owner** (is the task checked to be the owner's).

## Done, one-off task

| Entry (code) | status | log | streak | jobs | plate | booking | expense from note | twice | owner |
|---|---|---|---|---|---|---|---|---|---|
| ✅ button (`tasks_buttons.task_complete`) | Done | yes | yes | removed | row dropped | completed | no | second log row | no |
| reply «сделано» (`tasks_buttons.handle_reminder_reply_done`) | Done | yes | yes | removed | row dropped | completed | no | second log row | no |
| several reminders in one message (`tasks_reminders` `complete`) | Done | yes | yes | removed | row dropped | completed | no | second log row | no |
| text «сделала …» (`tasks_done.handle_task_done`) | Done | yes | yes | removed | left alive | completed | **yes** | finds nothing | by search |
| pick and multi-pick (`task_done_select`, `cb_done_multi_confirm`) | Done | yes | yes | removed | left alive | completed | **yes** | second log row (pick) | no |
| «this expense closes the task» (`on_task_cross`) | Done | yes | yes | removed | left alive | completed | no, money is written already | second log row | no |
| checklist finished (`lists.on_complete_task`) | Done | yes | **no** | **left** | left alive | completed | no | second log row | prefix search, then the raw prefix |
| edit «статус = готово» (`tasks_edit._apply_edit`) | Done | **no** | **no** | **left** | left alive | **stays** | no | — | by search |
| Mini App `/done` | Done, `completed_at` | yes | yes | removed | edited | completed | no | second log row | yes, but a row with no owner passes |
| sitter (`care_write.care_done`) | Done | cycle row | no (not the owner) | removed | left alive | **stays** | no | once, by cycle | yes |
| cat visit or course closed (`cat_health._close_task`) | Done | yes | no | removed | left alive | completed | no | second log row | by its own record |

Only the Mini App writes `completed_at` for a one-off task. A button on an already cancelled task turns it into Done.

## Done, repeating task

All entries go through `nexus/handlers/tasks.py:complete_recurring_task` (log, both streaks, shift by
`plan_done_shift`, same-day guard, jobs) except:

| Entry | what differs |
|---|---|
| ✅ button on a **reminder** of a task that has a deadline (`_handle_recurring_reminder_done`) | only «In progress» and the global streak: no log, no shift. A reply «сделано» to the same message closes the cycle |
| sitter (`care_write._advance`) | shifts from the cycle's own time, not from today; no same-day guard, guarded by `cycle_due`; a series with «Время повтора» and no «Повтор» becomes Done and dies; owner's global streak untouched |
| all bot entries | `_get_user_tz(uid) or 3`: an owner in UTC+0 is counted in UTC+3 |
| Mini App, checklist, buttons | plate handling differs as in the one-off table |

## Undo done

| Entry | what it does |
|---|---|
| Mini App «Отменить» (`undo.py`) | the row, the log, both streaks, the booking status and the jobs go back |
| Mini App «Восстановить» (`/reopen`) | status «Not started» only: `completed_at` stays, jobs are not set again |
| bot | none |

## Move the deadline or the reminder

| Entry (code) | deadline | reminder | jobs | booking | time of day | owner |
|---|---|---|---|---|---|---|
| bot «перенеси дедлайн» (`tasks_edit._move_deadline`) | set | moves by the same delta | set again | **moved, friend told** | as said | by search |
| answer to «когда напомнить?» (`handle_reschedule_reminder`) | moves by the delta, or forward to the reminder | set | set again | moved with the delta | as said | no |
| «✏️ reminder» edit (`_apply_edit`, `reminder`) | stays | set | **not set** | no | as said | by search |
| «перенеси на…» right after creating (`handle_last_task_clarify`) | deadline: set, **nothing else** | reminder: set | only for a reminder | no | as said | last record |
| reply to the task card (`reply_update` + `core/reply_update._apply_task`) | set | stays unless said | both set, the deadline ping even with a reminder | no | as said | by message |
| reminder «⏳» snooze (`tasks_reminders` `snooze`) | follows (as the answer above) | set | set | follows | as said | no |
| quiet move by the scheduler (`tasks_reminders` `move`) | set | set, status «Not started» | by the engine | no | kept | own query |
| Mini App `/postpone` | **date only, the time is lost** | only if a time is sent | only the reminder | **not moved** | lost | yes |
| Mini App `/edit` | set | **stays** | only the reminder | **not moved** | kept | yes |
| MCP reschedule | set | stays (refused if later than the deadline) | set again | refuses a linked task | kept | yes |
| Zarya moves the booking (`linkage.update_linked_time`) | set | — | not set | is the source | — | by booking |

A reminder in the past: the bot asks again, MCP refuses, the Mini App accepts it.
A retried `/postpone` with `days` moves the date twice.

## Cancel and archive

| Entry | jobs | plate | booking | way back | owner |
|---|---|---|---|---|---|
| text «отмени задачу…» (`handle_task_cancel`) | removed | row dropped | **cancelled, friend told** | none | by search |
| «отмени» as an answer to «когда напомнить?» | removed | left | stays | none | no |
| reminder menu (`archive`/`unarchive`) | by the engine | row dropped | asked separately | «вернуть» | no |
| «❌» and «✏️» on a created card (`task_undo`, `task_edit`) | removed | left | stays | «✏️» creates it again | **no** |
| Mini App `/cancel` | removed | edited | **stays** | «Отменить» | yes |
| `/delete` (`core/deleter.py`) | **left** | left | stays | none | by search |
| the agent's «Вернуть» (`nexus/agent/act.py`) | removed | left | — | — | by its own log |
| cat record removed (`cat_health`) | removed | left | — | — | by its own record |
| booking cancelled, block removed, trip cancelled (`linkage.py`, `trip.py`) | **left** | left | is the source | none | trip only |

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
