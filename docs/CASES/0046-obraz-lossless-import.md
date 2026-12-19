# ADR-0046 — Lossless import into the wardrobe domain

- **Status:** Accepted
- **Relates to:** ADR-0045 (wardrobe and care domain)
- **Code:** `core/repos/pg_obraz_import_repo.py`, `scripts/obraz_import.py`, `core/obraz_rates.py`, migrations `c8e0f2a4b679`, `d9f1a3b5c780`, `e1a3b5c7d902`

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
- **A wardrobe target names its things** (`obraz_target_links`: target, item, quantity), from a separate file loaded after the items and targets are committed. The count is the sum of quantities of the named things at hand (owned, not run out, not to be thrown away or avoided) and is computed when read. A named purchase counts as soon as the item is marked as owned. A target that names nothing has nothing.
- **The owner's hand wins over the links file.** In the Atelier the owner counts a thing towards a target or takes it out (`PUT` / `DELETE /api/obraz/targets/{target}/items/{item}`). Such a link is `manual`; taking a thing out keeps the row as `excluded`, which counts for nothing. Reloading the links file replaces only links that are not `manual`, so a thing added by hand stays and a thing taken out does not come back. A new hand link brings what the thing's title or attrs say (a pack of four brings four), else one. Rejected: deleting the row on take-out (the next reload restores it) and a separate table of exclusions (two places to read for one count).
- **The owner keeps the plan in the Atelier** (`POST /api/obraz/targets`, `PATCH` / `DELETE /api/obraz/targets/{target}`, see #398). A target carries the part of the Atelier it belongs to (`type`, the item types: clothing, jewelry, care, hygiene…), so the plan is not only clothing; old imported targets got the type their counted things share, the rest have none. A change by hand makes the target the owner's: its source is cleared, so no import outranks it. Before the first such change the import's name of the target is kept in `import_key`, and the import looks a target up by that key first: a renamed target is not created again under its old name. Removing a target deletes its links (the things stay) and keeps the row with `removed_at`; the import treats it as a legacy match, the links file passes it over. Rejected: deleting the row (the next import creates it again) and matching by the current name only (a rename would duplicate the target).
- **A material is one name, the details are the composition.** At commit a note such as «cotton 95%, elastane 5%» gives the listed material and moves whole into `composition`; a note offering a choice names no material. The column stays free text, so an own material needs no migration: the dropdown offers the list plus what the things already use.
- **A price keeps its currency; rubles are derived.** Rates of the central bank are fetched once a day (`core/obraz_rates.py`, a GET for a date, no key) into `obraz_rates`. The wishlist, shop links and analogs are converted at the newest kept rate; a bought thing keeps the rate of its purchase day (the day it was marked as bought when no date is given). A rate is fixed only when the bank answered, otherwise the daily job tries again. Converted sums are marked «≈»; without any rate the price is shown as it is. Rejected: typing rates by hand (stale in a week) and converting stored prices (the original is lost).
- **Structured routine steps live in a new column** (`step_list`); the old `steps` array keeps the texts so the previous code version still works after a rollback.

## Rejected

- **Writing extracted data straight into the tables** — no review step and no way to see what was skipped.
- **Legacy versions as extra rows in the working tables** — every list, sum and search would have to filter them out.
- **Matching targets to items by words** (the first version) — a description such as «black and khaki» lists several things, while the search demanded every word of one thing: the more detailed the target, the surer the zero. Most targets came out wrong.
- **"Last write wins"** — the result would depend on the order in which documents were committed.
- **A column for every attribute a note may mention** — `attrs` keeps the long tail without migrations.

## Consequences

- Outfit formulas refer to a wishlist item by `purchase_no` and resolve it when read, so a formula can be imported before the item. The number stays after the purchase.
- A rejected shop link or analog no longer sets an item's price and is not offered as a replacement. A `rejected` item is kept but is outside the wardrobe: no lists, sums or analog suggestions.
- The coverage report counts what the extraction returned. It cannot see a paragraph the extraction skipped; the stored document is what makes that checkable by eye.
- Matching "the same thing" is by name (case and ё ignored), brand and purchase number. A renamed item imports as a new one.
