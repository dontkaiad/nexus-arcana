# ADR-0068: no automatic payday credit; a reversal has its own source

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** #493, #303, ADR-0022
- **Code:** `nexus/handlers/finance.py`, `core/repos/pg_cushion_repo.py`, `scripts/cushion_payday_rollback.py`

## Context

The review on the first day of a period treated a period without expense records as the whole plan saved, and credited
that sum to the cushion by itself.

## Decision

1. **The review, the credit and the reminder are removed** from all three triggers (cron, startup, incoming message),
   not put behind a flag. The calculation `_budget_period_review` stays until the new money module (#303); without
   records it says there is no data.
2. **A reversal is a new row with the source `payday_rollback`** and the id of the credit in its note; a partial unique
   index allows one per credit. History is never edited or deleted.
3. **The script reads by default.** `--apply` is the owner's decision after a dump.

## Alternatives

- **Reverse with `source='manual'`:** no migration, but the journal would show a script's write as the owner's own
  action, and "already reversed" would rest on note text alone.
- **Delete the old rows and set the balance:** loses the history and cannot be checked afterwards.

## Trade-offs

One more value in the CHECK. A client that knows only two labels shows a reversal as a manual entry with a negative
amount. Other automatic money writes are not changed here.
