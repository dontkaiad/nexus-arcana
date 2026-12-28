# Tasks

## What lives here

Things to do: deadlines, reminders, repeats, care of the cats, subtasks. Not here: works of the practice (Arcana),
bookings (booking), purchases (lists).

## Shelves

Active and done; repeating; care of cats (`cat_id`, `for_sitter`).

## Where it is

- `tasks`: `title`, `status_id`, `priority_id`, `category_id`, `deadline`, `reminder`, `repeat_id`, `parent_task_id`, `user_id`
- `task_completions`: `done_at`, `cycle_due`
- `task_mcp_writes`: what an assistant created or moved (`before`, `after`, `client`), for a 7-day undo; written by `core/task_journal.py`
- `task_status`, `task_priority`, `task_category`: `code`
- Service: `nexus`. Reads: `core/repos/pg_tasks_repo.py`. Writes: `core/deeds/__init__.py` (done, reopen), `core/deeds/moving.py` (move), `core/deeds/cancelling.py` (cancel), `core/deeds/editing.py` (edit), `core/deeds/creating.py` (create), `miniapp/backend/routes/mcp_tasks.py`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=tasks (query); writes with `add_task`.
- Code: `core/repos/pg_tasks_repo.py:_list_active_sync`, `core/deeds/creating.py:create`.

```sql
SELECT t.title, t.deadline, s.code FROM tasks t JOIN task_status s ON s.id = t.status_id
WHERE t.user_id = :owner AND s.code NOT IN ('Done', 'Archived') ORDER BY t.deadline NULLS LAST LIMIT 20
```

## Traps

- «Done» is `core/deeds`, never a status write; a repeating task is moved, not closed. Moved for one time, it keeps its place in `series_reminder`, `series_deadline`.
- The readers take an empty owner for «everybody»: check the owner first.
- Read the time zone only through `core/location.py:get_user_tz`.

## Full spec (only to change the model)

[TASKS.md](../specs/TASKS.md) · entries today: [TASKS_ACTIONS.md](../specs/TASKS_ACTIONS.md) (ADR-0079)
