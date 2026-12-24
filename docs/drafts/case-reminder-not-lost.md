# Draft: a reminder that cannot be lost

**State: not finished.** The new behaviour is in pull request #521 and is not live. There is no «after» yet.

**What happens now.** A reminder is sent once. Unanswered, it stays up the chat. A deadline sends a second message with
other buttons. «Not done» asks to type a new time, and the model reads it.

**What is proposed** (ADR-0072): one record is one live message; a repeat after an hour and in the evening, at most three
rings a day; several unanswered share one message; a day without an answer moves the task to tomorrow with «undo»; after
three moves one question; buttons and ordinary dates work without the model.

**Rejected.** A morning list of today's tasks (tried before, did not work for the owner, #492); one scheduler job per
repeat (lost on every deploy); a new database table for state that lives a week.

**Before.** 30 days to 2026-12-24, source: ADR-0070 (pull request #516).

| Number | Value |
|---|---|
| Tasks created (with a reminder / with a deadline) | 18 (4 / 17) |
| Fired reminders that could be traced | 17 tasks, 5 completed after: 4 within an hour, 1 within a day |
| Reminders sent | **not recorded** |
| Share of reminders answered, time to answer | **not measured**: the 17 above keep only the last reminder of a task |

**After.** Not measured. The journal that makes it possible arrives with the change itself.
