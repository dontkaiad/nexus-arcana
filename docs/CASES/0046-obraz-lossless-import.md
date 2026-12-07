# ADR-0046 — Lossless import into the wardrobe domain

- **Status:** Accepted
- **Relates to:** ADR-0045 (wardrobe and care domain)
- **Code:** `core/repos/pg_obraz_import_repo.py`, `scripts/obraz_import.py`, migration `c8e0f2a4b679`

## Context

Years of notes about clothes and care live in documents of different ages. They have to move into typed tables without losing anything, without trusting an extraction blindly and without an old note overwriting a newer fact.

## Decision

- **Three layers.** `obraz_sources` keeps each document whole; `obraz_import_staging` keeps the fragments extracted from it; the working tables receive only what was approved. The loader never writes to a working table.
- **Extraction is outside the repository.** The loader reads JSON files from a folder ignored by git and by the Docker build. How the fragments were produced is not its concern.
- **Idempotency on two levels.** A document is recognised by the hash of its text, a fragment by the hash of its reference, target and payload. Re-running adds nothing; a better extraction of the same document adds only new fragments and keeps manual edits.
- **Nothing is dropped.** Fields without a column go to `attrs`. A value that does not fit is not truncated: the draft stays, with the reason. What found no target is an `unmapped` fragment and is reported.
- **Source priority decides conflicts** (1 = current, 2 = old; hand-entered rows count as 1). The more reliable side holds the current record; the other becomes a legacy version in staging (`status = legacy`, `legacy_of`). A profile section is extended when both sides are equally reliable. Unmatched data from an old document is marked `needs_check`.
- **One fragment, one transaction:** the record and the draft's new status appear together or not at all.
- **Leaving something out is explicit.** A fragment may be `excluded` with a reason: coverage counts it as dealt with, the review screen does not show it.
- **Derived numbers are not stored.** A «total» written in a note is dropped from the record and counted from the positions; the document still holds it.
- **Wardrobe targets are matched by words,** not by links: an item type narrows by type, otherwise each word of the category and spec must start a word of the name, colour or material. The screen lists what was counted, so a wrong match is visible.
- **Structured routine steps live in a new column** (`step_list`); the old `steps` array keeps the texts so the previous code version still works after a rollback.

## Rejected

- **Writing extracted data straight into the tables** — no review step and no way to see what was skipped.
- **Legacy versions as extra rows in the working tables** — every list, sum and search would have to filter them out.
- **"Last write wins"** — the result would depend on the order in which documents were committed.
- **A column for every attribute a note may mention** — `attrs` keeps the long tail without migrations.

## Consequences

- Outfit formulas refer to a wishlist item by `purchase_no` and resolve it when read, so a formula can be imported before the item. The number stays after the purchase.
- A rejected shop link or analog no longer sets an item's price and is not offered as a replacement. A `rejected` item is kept but is outside the wardrobe: no lists, sums or analog suggestions.
- The coverage report counts what the extraction returned. It cannot see a paragraph the extraction skipped; the stored document is what makes that checkable by eye.
- Matching "the same thing" is by name (case and ё ignored), brand and purchase number. A renamed item imports as a new one.
