# ADR-0053 — Importing facts exported from another assistant

- **Issue:** #389 (epic #377)
- **Status:** Accepted
- **Date:** 2026-12-18
- **Relates to:** ADR-0005 (memory storage), ADR-0027 (people, `pending` review), ADR-0049 (keys and subjects of written facts), ADR-0051 (export)
- **Code conforms to:** `core/memory_import.py`, `scripts/import_claude_memory.py`, `core/repos/pg_memory_import_repo.py`,
  `core/name_mentions.py`, `scripts/check_fact_subjects.py`, `core/import_filters.py`, `scripts/import_filter_report.py`, `miniapp/backend/routes/memory_import.py`, `miniapp/frontend/src/people/ImportReview.jsx`,
  `alembic/versions/e5a7b9c1d3f4_memories_import_sources.py`, `tests/test_memory_import.py`
- Update this ADR in the same PR that changes how an imported fact is attributed, compared or confirmed.

## Context

Facts about the owner and the people around her were accumulated by another assistant and exported as JSON
(`{n, about, category, fact, original, sources, stated_at}`). They overlap with Memory, name people in free form and contain
plans and other things that are not facts. Nothing of it may become "known" to the bots without the owner's eyes.

## Decision

| Rule | Detail |
|---|---|
| No model | The text is already extracted. Code finds the subject, builds the key and compares. |
| Subject | "я" and the other self words → the owner card. A name → people and cats by name and other names (case forms included). A name of several words matches as a whole phrase only. A word of kinship → a card whose name or whole other name is that word, or a family card that describes itself with it; a word inside a longer name does not count. Rejected cards are never used. |
| The quote | It outweighs the model's `about` (amendment, #389): the model often has only a first name. A bare first name counts every card that bears it, pet forms included, even when the alias index finds one; a full name, or a surname or nickname of one card, in the quote settles it, otherwise it is a question. A quote that names somebody else that way and not the resolved card is a question too (`core/name_mentions.py`). One function, `pg_people_repo.resolve_mention`, applies them for the import, the MCP write and the bot. The same rules check rows already written: `scripts/check_fact_subjects.py` moves only a namesake named by a full name or nickname and leaves the rest to the owner. |
| Zero or several | The fact is not written; it is listed as a question (`n`, `about`, candidates, rejected ones marked). No card is created. |
| Row | `fact_text` = the fact verbatim, `source_quote` = the original, `source` by the prefix of the first entry of `sources` (`claude:` → `import_claude`, `olya:` → `import_olya_doc`, `chatgpt:` → `import_chatgpt`; an unknown prefix is refused), `review_status = 'pending'`, category from the file, `import_sources` = the source projects, `source_message_date` = `stated_at`, key as for written facts (`person_…`, `cat_…`; a cat row gets block `unsorted`, closed to the sitter). |
| Exact duplicate | The normalized fact or original equals a live Memory row (its text, its text without the name prefix, or its quote) of the same subject or of nobody → not written, counted. Rows of earlier imports and rejected rows count too: a refused fact does not come back. |
| Close in meaning | Cosine ≥ **0.90** and the same polarity, against rows of the same subject or of nobody → written as `pending`, the pair `n ↔ id` reported. The threshold and the polarity rule are those of the "similar facts" screen (`core/self_dedup.py`). Nothing is merged. |
| Filter (amendment, #489) | Before any lookup, embedding or write, `build_plan` passes every fact and its quote through `core/import_filters.py:screen` (`self_harm`, `sexual`, `identity`, `no_quote`). A refused fact is gone: it is neither a question, nor a pair, nor a row, nor a line of the `--collapse-to` file (the screen runs before the collapse), and the report counts it by reason and names no text and no `n`. The people import (`tools/people_import/import_memory.py`, `finalize`) calls the same `screen` on the facts of a person before the dedupe and the keys; its birthdays are separate rows and go to `people.birthday` as before. A person left with no fact and no birthday gets no card. |
| Repeat | A live row with the same key → skipped. Running `--apply` twice adds nothing. |
| Safety | Dry run by default; `--apply` refuses if the embeddings were unavailable, so duplicates are never left unchecked; one transaction. The report has no fact text. |
| Review | Mini App, Memory → "Импорт на проверке": groups by source project and by subject; approve all, reject all (second tap), or one by one; "undo" returns the changed rows to `pending`. The routes touch imported rows of the owner only. |

Pending rows are invisible to search and to every read that asks for confirmed facts (the default of the repository).

## Alternatives rejected

- **Add the first name as an alias to every card that bears it** — the fix then depends on each card being filled in by hand, and the
  same index serves the bot, where a short name the owner uses for one person must keep finding that person.
- **Let a model match names or merge duplicates:** a wrong match puts a fact about one person on another; a question costs one tap.
- **Write confirmed and let the owner clean up:** the file holds plans and old states; search would use them at once.
- **Extend the people review queue:** it walks people whose card is pending; imported facts attach to confirmed cards, and the
  source project is a second axis it does not have.
- **Keep the source project in the key or the quote:** the review screen groups by it, so it is a column.

## Consequences

- One nullable column (`memories.import_sources`). Rollback: reject or archive the rows of the import's `source`.
- A fact whose subject has no card stays in the file. After the card is created, a repeat of the import writes it and skips the rest.
