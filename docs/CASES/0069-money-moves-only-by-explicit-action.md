# ADR-0069: savings, goals and debts change only by an explicit action

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** #510, #493, ADR-0068
- **Code:** `nexus/handlers/finance.py`, `core/repos/pg_cushion_repo.py`, `scripts/cushion_overflow_rollback.py`

## Context

Three paths moved money as a side effect of another event: an exceeded limit debited the cushion (and charged the whole
overspend of the period again on every next expense), a small unplanned income was distributed silently, and the
remainder of a manual distribution went to the cushion by itself. The bot has no bank connection: every such write is
a claim about what the owner did with real money.

## Decision

1. **A recorded event writes only itself.** An expense or an income never changes the cushion, a goal, a debt or a limit.
2. **Everything else is an offer** with a button that carries the amount. A remainder is its own button. The pending
   record is keyed by a token in `callback_data` and taken before the write, so a second press or an old message does
   nothing.
3. **Overspending is reported, not charged.**
4. **Old debits are reversed like old credits** (ADR-0068): a new row `overflow_rollback`, one per debit, by a script
   that reads unless told to write.
5. **A static test walks up from every write** to these three and requires a button, a form or a typed command at the
   end of each chain.

## Alternatives

- **Charge only the new part of an overspend:** fixes the arithmetic but still writes without the owner.
- **Distribute small sums silently and offer an undo:** the state is wrong whenever the message goes unread.

## Trade-offs

One more press for every unplanned income. The static test matches function names and repository aliases, so it is a
tripwire and not a proof: a write through `getattr` or a new repository passes unseen.
