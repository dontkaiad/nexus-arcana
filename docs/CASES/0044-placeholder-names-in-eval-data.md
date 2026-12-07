# Case 0044 — Placeholder-only names and products in synthetic eval data

- **Status:** Accepted
- **Relates to:** `docs/EVALS.md`
- **Code:** `evals/synthetic/cat_block_cases.jsonl`, `evals/synthetic/cat_health_cases.jsonl`, `evals/synthetic/memory_world.py`

## What the datasets check

Routing of cat facts into blocks, the "is this a health record about a cat" gate, and person resolution with two namesakes in memory search.

## Decision

The repository is public, so synthetic data uses obviously invented names and a product name that carries no information about anyone.
Replacements keep the grammatical declension of the original token, so morphology-dependent paths see the same shapes.

## Metrics, before and after

No case was added or removed, and no expected label or threshold changed. The offline test suite gives the same result before and after.
Live LLM evals were not re-run: only placeholder tokens changed.

## Examples (input → expected)

| Input | Expected |
|---|---|
| `Уля весит 60 кг` | a fact about a person, not a cat health record |
| `Нюша ходила к ветеринару с Пончиком` | a fact, no health record |
| `purina indoor 2кг` | block `unsorted` (no cat word in the text) |
