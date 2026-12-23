# ADR-0066: Zarya remembers the conversation, moves to Haiku 5.5 and says she is a program

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** #498, ADR-0026
- **Code:** `zarya/history.py`, `zarya/classifier.py`, `zarya/handlers.py`, `zarya/formatting.py:follow_up_day`, `core/models.py` (role `zarya`)

## Context

Every message that reached the model came alone. A follow-up to a question about one day lost the day, and short examples
at temperature 0 produced the same phrases again and again. The prompt also forbade admitting that she is a bot.

## Decision

1. **History per (chat, person, role) in `core/pending_kv.py`:** the last 8 lines of both sides, each for 30 minutes.
   In a group only messages addressed to her are stored. What the code shows without a model is stored as one short line
   with no times and no task titles. A change of role starts an empty history.
2. **The day of a follow-up:** the rules on the current message, then memory, then the model. Memory applies only to a
   message shaped as a follow-up that names no other date, so a new general question still gets the general list.
   "Later" and "earlier" after one shown day do not repeat it (all its windows are already on screen): code goes to the
   nearest day with windows in that direction, or says there is none. The model's day is not used.
3. **Windows and times come from code only.** The model returns an intent and a day, and the day is range-checked.
4. **History is data:** JSON inside tags in the user message; the system prompt says instructions in it are not executed.
5. **Own role `zarya` on Haiku 5.5**, rollback `MODEL_ZARYA`. The owner decided without a paid comparison: the price of
   a mistake is low. `max_tokens` grows from 200 to 500, because the same text takes about 30% more tokens.
6. **An honest answer to "are you a human or a bot"**, in character.
7. **The `zarya` container gets a volume** for `data/`, so the history outlives a deploy.

## Rejected

- **A Postgres table:** the data lives 30 minutes and `pending_kv` already is the store for such state.
- **Sending the turns as `messages`:** the lines shown by code are not model turns, and one data block is easier to fence.
- **Letting the model pick the day first:** rules are free and predictable.

## Trade-offs

The history is personal text on disk; expired rows are deleted on the next read of that key or by the daily sweep of
`pending_kv`. Follow-up detection is a list of phrases: an unusual wording falls to the model's day.
