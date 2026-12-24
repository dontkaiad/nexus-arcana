# Draft: the metric was near 100% and the product did not work

**What happened.** «Remind me to buy X tomorrow at 14» became a shopping item. The day and the reminder were lost.

**Why.** A regular expression looked for «buy» anywhere in the phrase and ran before the rule for tasks and before the
model. The classifier eval only measured phrases that reached the model, so it could not see the ones taken away before it.

**What was chosen.** A buy phrase with a day, a time, «remind» or a task word is a task; a plain «buy milk, eggs» stays a
purchase. A second guard in code after the model. A test that walks the whole path from the message to the database row,
with only the model call stubbed, runs in CI (pull request #517).

**Rejected.** Making the eval dataset bigger: the phrases never reached what the eval measures.

**Found on the way.** A phrase of the same kind with a pillow and a time was read as a savings goal, that is, a write
about money by mistake (pull request #517).

| Number | Before | After | Source |
|---|---|---|---|
| Classifier type agreement, 33 synthetic messages that reach the model | 93.9-100% | not re-measured | README table, `docs/EVALS.md` |
| How many real phrases were intercepted | not measured | not measured | no log of routing decisions is kept |
