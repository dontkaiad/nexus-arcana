# ADR-0054: Memory cleanup — code groups, the model proposes, the owner decides

## Context

Imports (ADR-0053) put hundreds of facts in review. Many say the same thing in other words, some are old, some are filed
under the wrong subject. Deciding row by row does not happen.

## Decision

`scripts/memory_cleanup.py --source …` (dry run by default, numbers only):

1. **Grouping is code.** Pending facts of one subject, stored embeddings, complete link, cosine ≥ 0.83, one polarity, at
   most 8 per group (`core/memory_cleanup.py`, the clustering of `core/self_dedup.py`). A fact without a close one is a
   group of its own.
2. **One call per group**, role `parse`: summary, category from the list, `subject_ok`, `stale`, ids used. Code checks the
   answer: unknown category → the category of the newest source; ids outside the group are dropped; a summary with a number
   that no used source has is replaced by the newest source text.
3. **`--apply` stores proposals only** (`memory_cleanup_groups`). No fact changes.
4. **The owner decides** on the review screen: accept, edit the text, move to another person, reject all, undo. Accepting
   makes a confirmed fact (`source = 'memory_cleanup'`) and hides the sources under it with `merged_into`, the mechanism of
   the "similar facts" screen. A group of one with unchanged text and category is confirmed in place.
5. A card lives only while all its sources are pending; while it lives, those facts are not in the per-fact lists.

## Rejected alternatives

- **The model groups and merges by itself over all facts of a person** — long prompts, ids get lost, and a wrong merge is
  hard to see. Grouping by vectors is free and repeatable.
- **Apply proposals automatically when `subject_ok` and not `stale`** — the facts are about real people; a wrong summary
  becomes memory that the bots quote.
- **Delete the sources** — no undo and no way to check the summary later.
- **Connected components instead of complete link** — a chain of pairwise similar facts merges unrelated ones.

## Trade-offs

- A lower threshold than the duplicate screen (0.90) gives bigger groups; the model is told to leave unrelated records out.
  A record it left out is not on the card: it stays in the per-fact lists.
- Proposals cost tokens even if the owner rejects them.
