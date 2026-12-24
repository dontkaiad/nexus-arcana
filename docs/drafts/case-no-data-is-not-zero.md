# Draft: no data is not zero

**What happened.** On the first day of a period the bot reviewed the previous one even with no expense records. Zero
expenses read as «the whole plan was saved», and that sum was credited to the safety cushion by the bot itself.

**Why.** An empty set and a sum of zero look the same in code. Three triggers ran the review: a schedule, the bot's start
and an incoming message.

**What was chosen.** The automatic review and credit are removed from all three, not put behind a flag. A period without
records answers «no data». Old credits are reversed by new rows, never deleted; the script reads by default
(ADR-0068, pull request #511).

**Rejected.** Reversing with a «manual» source (the journal would show a script's write as the owner's own); deleting the
old rows and setting the balance (history is lost).

**What followed.** The same question asked of every other write found three more places that moved money as a side effect.
The rule became: a recorded event writes only itself (#510, ADR-0069, pull request #513).

| Number | Before | After | Source |
|---|---|---|---|
| Triggers that could credit money without the owner (payday review) | 3 | 0 | pull request #511 |
| Other paths that moved money as a side effect | 3 | 0 | ADR-0069 |
| Sums | not published | | privacy rule |

The guard is a static test over function names: a tripwire, not a proof (ADR-0069, trade-offs).
