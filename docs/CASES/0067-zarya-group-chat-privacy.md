# ADR-0067: what a bot may say in a group chat

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** ADR-0026, ADR-0066
- **Code:** `zarya/privacy.py`, `zarya/handlers.py`, `zarya/classifier.py`, `core/middleware.py`

## Context

Access was decided by who asks. In a group the answer is read by everyone, so the chat has to be part of the decision.

## Decision

1. **The audience is the chat, not the sender.** A group answer is written as if a stranger reads it.
2. **One point, at the Bot API call.** Each Zarya handler declares `audience`; for a personal one a middleware opens a
   scope, and a request middleware of the bot session moves every message addressed to that group into the owner's
   private chat. An edit becomes a private message and the group message is replaced by the short line. An unknown
   kind of request to the group raises instead of passing.
3. **Fail closed.** A handler without a flag is personal; a failed private delivery never falls back to the group.
4. **Public handlers cut private parts themselves** (a booking's purpose, the busy list), and the model gets no owner
   context there.
5. **Nexus and Arcana are silent outside private chats.** The ops group is written to by a separate log bot and is not
   affected.

## Alternatives

- **A chat-type check in every handler:** the next handler forgets it.
- **A `tell()` helper that handlers call instead of `answer`:** same problem, nothing stops a direct `answer`.
- **Silence in groups for Zarya too:** booking by friends in a group is a wanted feature.

## Trade-offs

A request middleware is indirect: reading a personal handler does not show where its text ends up; the flag is the
hint. Answers moved to the private chat leave no line in the group's conversation memory, so a follow-up there about
them has only the model to rely on.

## Checks

`tests/test_zarya_privacy.py` runs every handler through the real dispatcher with a fake transport and marked data.
