# heylark-kit

Shared code of the core (Nexus) and its modules, [ADR-0077](../../docs/CASES/0077-shared-library.md). A module belongs
here only when at least two applications need it.

| Module | What | Extra |
|---|---|---|
| `alerts` | the ops-group alert template (texts only; transport, chat and topics stay in the application) | — |
| `llm` | retries of a model call, parameters by model generation, prompt cache | `llm` |
| `core_api` | a module's client of the core API; the core not answering is an ordinary state | `client` |

A change of behaviour raises `heylark_kit.__version__`. Tests: `packages/heylark-kit/tests`.
