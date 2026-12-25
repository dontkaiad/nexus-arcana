# Alerts and logs

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Alerts and logs

- A bot error is written by `core/error_log.py:log_error` to the Python logger (`docker logs` on the server) and, if enabled in
  `.env`, mirrored to the ops group in Telegram.
- Every message to that group is built by **`core/ops_alert.py`**: one template, one topic per bot (Nexus, Arcana, Zarya,
  kai-mcp), set by `TG_LOG_CHAT_ID` and `TG_LOG_THREAD_*`.
- An ordinary error alert carries **no user data**: no message text, no model answer, no exception repr, only the exception
  class, the code, the place in code and counters. The full text stays in the container logs.
- Details: [ADR-0004](../CASES/0004-error-logging.md), [ADR-0042](../CASES/0042-ops-alerts-template.md).

- ❌ `parse_error` in the error log for a short user input — send a clarifying question through the bot instead.
