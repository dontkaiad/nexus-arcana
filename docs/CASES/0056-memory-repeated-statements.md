# ADR-0056: Repeated statements across Memory — split, cluster, propose, and check every new write

## Context

One thought is often stored in many facts, sometimes as a part of a longer fact. The existing tools do not reach it:
`core/self_dedup.py` compares whole facts of one card, the cleanup (ADR-0054) takes pending imports only, and both need
cosine ≥ 0.83–0.90 between whole facts, which a repeat inside a long fact never reaches.

## Decision

The unit of a repeat is a **statement**, not a fact.

1. **Scope.** Confirmed and pending facts of every source and subject. Out: rejected and archived facts, reserved budget,
   dictionary and settings rows.
2. **Split.** Code cuts on sentences and «;». Only a statement that is still compound (long, with several parts) goes to
   the model (role `parse`). Its parts are used only if they add no word or number and lose none; otherwise the statement
   stays whole.
3. **Cluster** within one subject. Embeddings give neighbours (cosine ≥ 0.78, one polarity); the model says which of the
   neighbours state nothing beyond the fullest one. No chaining: every member is judged against the seed. The canonical
   wording is the model's, and is replaced by the seed's own text when it brings a word the members do not have or drops
   a word of the seed. A member with words that the canonical text lacks is asked about once more, strictly («would
   anything be lost without it?»); without a clear «no» it stays where it is.
4. **Topics** are names the model gives to clusters, reusing names it has already given. Nothing is hard-coded.
5. **Proposals, not edits.** A cluster holds the canonical statement and the facts it would change. Accepting keeps the
   statement in one fact (a confirmed one when any member is confirmed), takes it out of the others, and hides a fact
   with nothing left under the keeper (`merged_into`, as other duplicates). Statuses do not change. Undo restores the text.
   A fact edited since the run is left alone, and so is a fact that waits on a cleanup card.
6. **Dry run first.** `scripts/memory_dedup.py` computes the whole plan, keeps it in the data volume and prints counts;
   the 20 largest clusters go to a private file. `--apply` writes that plan as open proposals and calls no model; a fact
   changed since the dry run is skipped.
7. **New writes are checked** (bot, MCP, import), against statements and facts of the same subject:
   - the same thought → no new row; the old fact gets the date, the source and one more mention, and becomes confirmed if
     the new write would have been confirmed;
   - close but not the same → written, with `memories.similar_to` pointing at the old one, shown where it is reviewed;
   - a failure of the embedding or the model → the write goes on as before.

This amends two earlier rules: a confirmed fact can now be rewritten (only by an accepted proposal), and a write through
MCP (ADR-0049) or the bot can end without a new row.

## Alternatives rejected

- **Whole-fact similarity with a lower threshold.** Long facts that share one phrase are not similar as wholes, and a low
  threshold chains different facts into one group.
- **The model reads all facts and names the repeats.** Thousands of facts per call, no way to check the answer, and every
  run costs the same as the first.
- **Delete the repeats automatically.** Removal cannot be checked by code, and confirmed facts are the owner's.
- **A vector index or a new store.** A few thousand rows: an exact pgvector self-join within a subject is enough.

## Consequences

- New tables `memory_statements` and `memory_clusters`; the plan file holds fact texts and stays on the server.
- A save from the bot costs one more embedding and, when something is near, one Haiku call.
- Clusters are computed by a run, not live: facts written later join a cluster at the next run, while the write check
  already stops the exact repeats.
