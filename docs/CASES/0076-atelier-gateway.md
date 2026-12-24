# ADR-0076 — Nexus reaches the Atelier through one interface with two executors

- **Status:** Accepted
- **Relates to:** ADR-0057 (clients leave the monorepo), ADR-0059 (one home per domain), ADR-0063 (Today over modules),
  ADR-0075 (the agent's map), issue #562, epic #415
- **Code:** `core/atelier/`; guard `tests/test_atelier_boundary.py`; contract `tests/test_atelier_gateway.py`

## Context

The Atelier has its own repository and API (`/api/module/v1`), and Nexus still calls its code directly in many places,
one of them with raw SQL. Switching data, domain and code at once would leave no small step back.

## Decision

1. Every place in Nexus calls `core.atelier.gateway()`. Its executors: `local` (the code still here, the default) and
   `api` (the module API). `ATELIER_BACKEND` chooses.
2. What is about understanding the owner stays in Nexus: the appearance word rules, the question «какой у меня X»,
   photo recognition. Only storage and search are behind the interface.
3. `api` has short timeouts and **never retries a write**: the write routes have no idempotency key. No answer is told as
   «cannot look there now»; a write whose outcome is unknown says so.
4. The module tokens act for one owner, so `api` serves one `user_id` and is empty and closed for anyone else.
5. The interface includes the Atelier's piece of the map: the agent (#552) sees the same shape before and after the move.

## Alternatives rejected

- **Switch every call site to HTTP at the cut-over.** One large change on the day data moves.
- **Run the standalone package inside Nexus as `local`.** Two repositories' code in one process and one schema, which
  ADR-0057 rules out.
- **Retry writes.** A second record is worse than an honest «I do not know».

## Consequences

- Until the move there are two executors to keep equal; the contract tests run both.
- A cleanup card accepted before the switch cannot be undone from Nexus after it (the old tables are not written again).
- Removing the old Atelier is removing `core/atelier/local.py` and the files it wraps.
