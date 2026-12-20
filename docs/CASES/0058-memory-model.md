# ADR-0058: The memory model of the core — subjects, topics, types, sources, proposals

- **Status:** Accepted
- **Supersedes:** ADR-0005 (its split was never built; this ADR replaces it)
- **Amends:** ADR-0027 (fact type moves out of `key_name`), ADR-0037 (`cat_block` becomes an audience), ADR-0056 (cleanup
  by shelves replaces the cluster run; the write check stays)
- **Keeps:** ADR-0001 (two layers: SQL is the record, vectors are an index), ADR-0020 (the embedding is a column of the
  fact), ADR-0021, ADR-0028, ADR-0029 (retrieval and grounded answers), ADR-0035 (attribution by the quote)
- **Relates to:** epic #377 (harness), ADR-0057 (clients leave the monorepo)
- **Epic:** #418

## Context

Memory is the part of the core that every agent reads first: who the owner is, her people and cats, how to talk to her.
An audit of the code (`core/repos/memories_table.py`, `core/memory.py`, `core/memory_subjects.py`, `core/people.py`,
`docs/specs/MEMORY.md`) found:

1. **ADR-0005 was not built.** It decided two tables (exact key → value, and free-text observations). The code has one
   table `memories` with both shapes — the alternative ADR-0005 itself rejected (the spec records the divergence). As a
   result settings and configuration live among the facts: the timezone (`tz_{tg_id}`), budget limits and income
   (`лимит_`, `постоянно_`, `income_`, `разовый_`), and the Arcana codeword dictionary (`🎭 Фигуранты`). Every import and
   agent write needs `ORDINARY_INSTEAD` to avoid corrupting them.
2. **The category is free text with an emoji**, not a lookup table (against ADR-0008). `CATEGORIES` lists 16 values; code
   writes others that are not in it (`💞 Отношения`, `🎮 Хобби`, several spellings of «Прочее», including two that differ
   only by an invisible variation selector).
3. **The category mixes two questions.** «Работа», «Здоровье», «Быт» say *what the fact is about*; «Предпочтения»,
   «Паттерн», «Инсайт» say *what kind of statement it is*. A food preference and a clothing preference share a shelf, and
   there is no topic for food at all.
4. **The fact type exists only for people** and is encoded in a string: `key_name = person_<id>_<type>_<hash>`, types
   `important | likes | dislikes | other` (`core/people.py:FACT_TYPES`). Query understanding (ADR-0028) routes «what does X
   not like» to a direct SQL lookup by this type; the owner and the cats cannot be routed this way.
5. **Review state is stored in the fact row:** `cleanup_mark`, `merged_into`, `similar_to`, `import_sources`,
   `mention_count`, `first_/last_mention_date`, and a single `source_quote` although a fact may come from many messages.
6. **No supersession.** Only `is_current` and `is_archived`. A newer fact does not point at the older one it replaces, so
   contradicting «current» facts accumulate (an age, who lives with the owner, a relationship status).
7. **Three visibility mechanisms:** `scope` (global / nexus / arcana), `cat_block` (what a cat sitter sees), and topic lists
   bound to MCP tokens (`core/memory_mcp_scope.py`).
8. **The owner as a subject** is a person card with `people.is_self`, which is right; some facts still have no subject.
9. **People vs clients.** Epic #377 says a fact has one home and a client is a person with a role; ADR-0057 moves Arcana
   to its own repository. Without a rule the same person would exist twice.

## Decision

### 1. Subjects

- A table `subjects` (`id`, `user_id`, `kind`), `kind` from a lookup `subject_kinds` (`self`, `person`, `cat`).
- `people` and `cats` stay as the detail tables of their kind and get `subject_id` (unique, FK). The owner's card is a
  `person` row with `is_self` and a `subjects` row of kind `self`.
- A new kind of subject (a project, a place) is a row in `subject_kinds` plus, if needed, its own detail table. Facts do
  not change.
- Every fact has exactly one subject. Facts without one are attributed by ADR-0035 (by the quote), the rest go to review.

### 2. Facts

The `memories` table evolves in place into this shape (new columns and tables are added, data is moved, old columns are
dropped last; the table is renamed to `facts` only at the end, when nothing reads the old name). No second fact table
and no double writes:

| Column | Meaning |
|---|---|
| `id`, `user_id` | as everywhere |
| `subject_id` | FK `subjects` |
| `topic_id` | FK `memory_topics` — what the fact is about |
| `type_id` | FK `memory_fact_types` — what kind of statement |
| `text` | one thought, short; a date or source context stays in the text when it belongs to the thought |
| `valid_from`, `valid_to` | when the fact is true (nullable: unknown) |
| `replaces_id` | FK `facts` — the older fact this one supersedes |
| `status` | lookup: `pending`, `confirmed`, `rejected`, `archived` |
| `audience_id` | FK `memory_audiences` |
| `embedding` | `vector(1024)`, a column of the fact (ADR-0020: a separate table drifts) |
| `fts` | the existing full-text column |
| `created_at`, `updated_at` | |

A fact is current when `status = confirmed`, no confirmed fact replaces it, and `valid_to` is empty or in the future.
Readers get current facts only; history is read on request.

### 3. Topics and types are two lookups

- `memory_topics` (non-exhaustive: work, health, ADHD, food, appearance, relationships, home, interests, practice,
  money notes, communication rules, other). Each topic lists the subject kinds it applies to. A cat topic set
  (profile, care, health, relations) absorbs `cat_block`'s content dimension.
- `memory_fact_types` (non-exhaustive: likes, dislikes, important, pattern, insight, rule, fact). The same types for
  every subject kind, so ADR-0028 routing works for the owner and cats too.
- Both are rows in migrations (ADR-0008). No emoji in the key; the emoji is a display attribute of the row.

### 4. Audiences

`memory_audiences` (non-exhaustive: `owner`, `agents`, `sitter`). An MCP token or a client is granted a set of audiences
and topics. `scope` and `cat_block` are migrated into audience and topic and then dropped. A closed default: a fact with no
audience is `owner`. The existing rule «health of another person is pending until the owner confirms» stays a write rule.

### 5. Sources

`fact_sources`: `fact_id`, `platform`, `chat_id`, `message_date`, `quote`, `quote_author` (owner / partner / mixed),
`import_batch`, `created_at`. One fact, many sources. Mention count and first / last mention are computed from this table.
Attribution by the quote (ADR-0035) reads it.

### 6. Proposals

`memory_proposals`: everything that waits for the owner — an imported fact, a cleanup of a shelf, an agent's inference
(ADR-0050), «looks like fact N» (ADR-0056 write check). Columns: `kind`, `payload` (the proposed facts and the facts they
would change), `status`, `created_at`, `decided_at`. Accepting applies the payload in one transaction; undo restores the
previous rows. The fact row no longer carries review state (`cleanup_mark`, `merged_into`, `similar_to`,
`import_sources`).

### 7. What is not memory

- The timezone and the city → a core settings table, still read only through `core/location.py:get_user_tz` and written
  only through `set_user_location` (ADR-0016, ADR-0052).
- Budget limits, fixed costs and income → the finance module, the same way debts and goals were moved (`debts`, `goals`).
- The codeword dictionary → an Arcana table; it leaves with Arcana (ADR-0057).
- Domain knowledge (grimoire, the spread corpus) is not memory (ADR-0005 rule, kept).

### 8. People and clients

A client of the practice is a person subject in the core. Arcana keeps only the role «client» and the practice data
(sessions, rituals, notes about the client's case) with the subject id. Private data of clients does not enter core memory.
The owner as her own client is the `self` subject.

### 9. One write path

Every write (bot, MCP, import, app) goes through one core function:

1. resolve the subject (one resolver for every channel, already `core/name_mentions.py`);
2. classify topic and type (code first: lexicon and keywords; the model only when code cannot decide, inside the same
   parse request — no extra call);
3. compare with current facts of the same subject and topic (ADR-0056 write check):
   the same thought → add a source to the existing fact; a changed value of the same thing → a new fact with
   `replaces_id`; a new thought → a new fact; an agent's inference → a proposal;
4. embed the text (failure → the fact is saved without a vector and embedded later, as now).

### 10. Read and RAG

RAG is an index, not the record (ADR-0001). Retrieval keeps the existing order (ADR-0028, ADR-0021, ADR-0029):

1. Parse the question in code: subject, topic, type, polarity.
2. Subject and type known → a direct SQL lookup. No vectors, no model.
3. Subject or topic known → hybrid search (FTS + vector + RRF) **inside that shelf**, then rerank.
4. Nothing parsed → hybrid search over all current facts the caller may see, then rerank.
5. The answer is written only from the found facts, every phrase cites fact ids.

Exact data (tasks, money, lists, wardrobe) is read by SQL from its own tables and never goes through RAG.

### 11. The core API for agents (part of #377)

- `bootstrap()` — the owner's card and the topic «communication rules» in full, without search; the first call of any
  agent.
- `search(subject?, topic?, type?, query)` — current facts the caller's audiences allow.
- `write(fact)` — the one write path above.
- `history(subject, topic?)` — superseded and archived facts.

### 12. Cleanup by shelves (replaces the cluster run of ADR-0056)

A shelf is a subject × a topic. The model reads one shelf (tens of facts) and rewrites it into short facts, one thought
each. Code checks that every number, date and name of the sources is present in the result; a shelf that loses anything
is not proposed. The owner accepts or rejects a whole shelf («N facts → M facts») with undo; old facts are archived, not
deleted, and stay linked as sources. The cleanup runs **after** topics and types exist: a cleanup by today's categories
would merge unrelated things that share a mixed category.

## Migration

Expand → migrate → contract, one step per issue, each useful on its own, `user_id` everywhere:

1. Lookups for topics and types; every existing fact gets a topic and a type (code mapping first; the model only for
   what code cannot map, with a cost estimate and the owner's permission before any paid run).
2. `subjects`; every fact gets a subject.
3. Settings, limits and the codeword dictionary move out of memory.
4. `fact_sources` and `memory_proposals`; review columns move out of the fact row.
5. `valid_from`, `valid_to`, `replaces_id`; audiences replace `scope` and `cat_block`.
6. Cleanup by shelves.
7. The core API (`bootstrap`, `search`, `write`, `history`); the old columns (`category`, `key_name` as a type carrier,
   `scope`, `cat_block`, review columns) are dropped and the table is renamed to `facts` only after every reader and
   writer uses the new columns.

Every data step: a dump before, a dry run first, `--apply` only after the owner's explicit «go apply». No paid model run
(evals included) without a cost estimate and the owner's permission.

## Alternatives rejected

- **Keep one table and add columns.** This is what happened since ADR-0005; every new need added a column to the fact row
  and a special case to every reader.
- **One lookup for topic and type together.** The current mixed category shows the failure: shelves that hold unrelated
  facts, and routing by type available only where the type was encoded by hand.
- **A separate table for embeddings.** Rejected again for the reason of ADR-0020: a vector apart from its fact drifts.
- **Merge `people` and `cats` into one subject table with all fields.** Their details differ (birthdays and accounts vs
  photos, health and care); a supertable with detail tables keeps both and adds new kinds without nullable columns.
- **Clean up first, restructure later.** A cleanup by mixed categories would be redone after the restructure.
- **Everything in vectors.** Rejected in ADR-0001: exact values and aggregates are unreliable by similarity.

## Consequences

- More tables, joins in every read path; covered by the existing repo layer (`handler → repo → pg_*_repo → Table`).
- Routing by type works for every subject: more questions answered by SQL, fewer model calls.
- Agents get a stable contract (`bootstrap`, `search`, `write`, `history`) independent of the storage.
- A new subject kind, topic, type or audience is a row in a migration; a new agent is a token with audiences and topics.
- The migration touches every memory reader; it is done in steps, and the old columns stay until the last step.
