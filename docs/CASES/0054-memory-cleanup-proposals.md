# ADR-0054: Memory cleanup — code groups, the model proposes, the owner decides

## Context

Imports (ADR-0053) put hundreds of facts in review. Many say the same thing in other words, some are old, some are filed
under the wrong subject. Deciding row by row does not happen.

## Decision

`scripts/memory_cleanup.py --source …` (dry run by default, numbers only):

1. **Grouping is code.** Pending facts of one subject, stored embeddings, complete link (`core/memory_cleanup.py`, the
   clustering of `core/self_dedup.py`). cosine ≥ 0.83 with one polarity = one group (one summary). Groups that are only
   similar (≥ 0.74) are not merged: they share a card and are decided one by one. At most 8 per group and per card.
2. **One call per group**, role `parse`: summary, category from the list, `subject_ok`, `feelings`, `stale`, ids used. Code
   checks the answer:
   - unknown category → the category of the newest source; ids outside the group are dropped;
   - a summary longer than 1.2 × the longest source, or with a number that no source has, is not used: a group is taken
     apart into single facts, a single fact keeps its own text;
   - `stale` stands only for an undated state (the text has a marker like «сейчас» or an age, and no date);
   - the owner's feelings about a person go to the owner card («💞 Отношения»), and the text keeps the person's name;
   - a fact the model left out of its group gets a proposal of its own on the same card.
3. **`--apply` stores proposals only** (`memory_cleanup_groups`), and only where there is something to decide: facts
   becoming one, another subject, the owner's feelings, or `stale`. A reworded or re-categorised single fact gets no
   proposal and stays in the per-fact lists, where a whole group can be confirmed at once. No fact text or status changes.
   Every fact that got an answer is marked with its state (`memories.cleanup_mark`: a hash of text, category and subject)
   and is not sent to the model again, dry run included, until that state changes. A fact of a failed call stays unmarked.
4. **The owner decides** on the review screen: accept, edit the text, move to another person, reject the proposal, reject
   the facts, undo. Rejecting the proposal changes no fact: they return to the per-fact lists as they were and stay marked.
   Rejecting the facts is a separate button, the same decision as in those lists. Accepting makes
   a confirmed fact (`source = 'memory_cleanup'`) and hides the sources under it with `merged_into`, the mechanism of the
   "similar facts" screen. A single fact with unchanged text and category is confirmed in place.
5. A proposal lives only while all its sources are pending; while it lives, those facts are not in the per-fact lists.

## Rejected alternatives

- **A mark as a flag or a timestamp** — it would have to be cleared by every place that edits a fact. A hash of the state
  needs no cooperation from them.
- **The model groups and merges by itself over all facts of a person** — long prompts, ids get lost, and a wrong merge is
  hard to see. Grouping by vectors is free and repeatable.
- **Apply proposals automatically when `subject_ok` and not `stale`** — the facts are about real people; a wrong summary
  becomes memory that the bots quote.
- **Delete the sources** — no undo and no way to check the summary later.
- **Connected components instead of complete link** — a chain of pairwise similar facts merges unrelated ones.

## Trade-offs

- The length rule is coarse: a true merge of two short facts can be longer than the limit and is then left as two rows.
  Leaving facts apart is cheaper to fix than a merge of different things.
- The `stale` markers miss states worded without them; the owner still reads every fact.
- Proposals cost tokens even if the owner rejects them.
- A marked fact is not compared with facts imported later, so a new repeat of it gets no merge proposal. Comparing them
  would send the old fact again. The import itself still names near-duplicates (ADR-0053).
