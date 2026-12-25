# ADR-0077: The shared library lives in this repository as its own package

Status: accepted. Continues ADR-0057 (point 4) for stage 1 of #415.

## Context

Modules leave the core into repositories of their own (the Atelier first). Each needs the same three things: the ops
alert template, the handling of a model call (retries, parameters by model generation, prompt cache) and a client of the
core API. Copies drift.

## Decision

`packages/heylark-kit` in this repository: its own `pyproject.toml`, version and tests; installed by `requirements.txt`
and imported as `heylark_kit`. The core uses it (`core/ops_alert.py`, `core/claude_client.py`), so it is exercised where
it was born. No new repository yet.

What stays in the application: the model client and its key, the role table and model names, the call log, alert
transport, chat and topics.

## Consequences

- A module outside this repository installs it from a tagged archive of this repository with
  `#subdirectory=packages/heylark-kit`, or gets its own repository later: a move of one folder.
- Dates, time zones, session cookie and limits are not moved: they were not needed by this stage.
- `core_api` describes routes the core does not serve yet (`/api/modules/<module>/owner`, `/notify`); the Atelier talks
  to Nexus by `core/atelier` and its own client until they exist.
