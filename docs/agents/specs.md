# Specs and access from outside

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Spec conventions

Rules for every spec under `docs/specs/` and for any new doc:

- All docs and specs are written in English.
- A spec describes the data model and the contract, not a snapshot. No tech-debt or known-limitations section: fixes are
  tracked in Issues and referenced as (see #N).
- Enumerations (statuses, categories, lookup codes) are NOT restated in full: point to the code constant or migration that owns
  them; examples are marked non-exhaustive.
- The header carries «Code conforms to: <hash>» and the rule «update in the same PR that changes the model».
- Every claim is verifiable from the «Verify against code» file list. No guessed issue references, no completeness claims
  without a grep or check.

## Access for external agents over MCP

[ADR-0039](../CASES/0039-mcp-write-tasks.md),
  [ADR-0040](../CASES/0040-mcp-arcana-practice.md), [ADR-0048](../CASES/0048-mcp-memory-search.md),
  [ADR-0049](../CASES/0049-mcp-memory-write.md), [ADR-0055](../CASES/0055-obraz-mcp-read-and-appearance-routing.md),
  [ADR-0060](../CASES/0060-obraz-mcp-write.md), [ADR-0061](../CASES/0061-lists-mcp-inventory.md).
