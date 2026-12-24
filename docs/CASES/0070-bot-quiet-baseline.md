# ADR-0070: the «before» measurement for a quieter bot

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** #492
- **Code:** `scripts/measure_bot_quiet.py`

## Context

#492 changes what the bot writes on its own and what happens to a reminder nobody answered. The effect is only visible
against numbers taken while the old behaviour still runs.

## Decision

The measurement is a read-only script that prints counts and durations, no titles and no message texts. The same script
is run a month after the changes are live.

    docker exec -i nexus-bot python - < scripts/measure_bot_quiet.py

## Baseline: 30 days to 2026-12-24

| What | Value | Source |
|---|---|---|
| Messages after an agent's write over MCP | 713 | the `*_mcp_writes` journals, one row = one message |
| of them wardrobe | 674 (116 distinct minutes, journal starts 2026-12-20) | `obraz_mcp_writes` |
| of them memory | 34 (18 distinct minutes, from 2026-12-18) | `mcp_memory_writes` |
| of them notes / lists | 2 / 3 | `mcp_note_writes`, `nexus_lists_mcp_writes` |
| Writes later undone | 10 | `undone_at` |
| Cat care overdue alerts | 0 | `care_alerts` |
| Tasks completed: in the bot / in the Mini App / by a status change | 10 / 7 / 20 | `task_completions.source` |
| Tasks created (with a reminder / with a deadline) | 18 (4 / 17) | `tasks` |

### Answering a reminder: a small sample

`task_fired_reminder` keeps only the **last** fired reminder of a task and loses the row when the task is moved. It had
17 tasks; 5 of them were completed after that reminder: 4 within an hour, 1 within a day, median under a minute. The other
12 are not «unanswered»: an answer other than «done» leaves no trace here.

## What cannot be measured today

- **How many reminders, deadline pings and missed-reminder messages were sent.** No table records a send, and the
  container logs are erased by every deploy.
- **How many of them got an answer, and how fast.** Only the sample above.
- **Expiry, notes digest and birthday messages.** Not recorded.

So the «after» measurement can compare MCP messages and completions directly, and reminders only once sends are
recorded. That journal belongs to the change of the reminders themselves.
