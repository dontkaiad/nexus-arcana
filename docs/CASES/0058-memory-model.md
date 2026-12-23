# ADR-0058: The memory model of the core — subjects, topics, sections, sources, proposals

- **Status:** Accepted
- **Supersedes:** ADR-0005 (its split was never built; this ADR replaces it)
- **Amends:** ADR-0027 (fact type moves out of `key_name`), ADR-0037 (the cat sitter's rule stays; a locked fact is closed to the sitter, see the amendment of 2026-12-23), ADR-0056 (cleanup
  by shelves replaces the cluster run; the write check stays)
- **Keeps:** ADR-0001 (two layers: SQL is the record, vectors are an index), ADR-0020 (the embedding is a column of the
  fact), ADR-0021, ADR-0028, ADR-0029 (retrieval and grounded answers), ADR-0035 (attribution by the quote)
- **Relates to:** epic #377 (harness), ADR-0057 (clients leave the monorepo), ADR-0059 (domain ownership of memory)
- **Epic:** #418
- **Amended 2026-12-20:** a flat list of fact types is replaced by sections inside each topic; one write path
  merges a new detail into the existing fact; the cleanup consolidates and files facts in one pass and runs right after
  subjects. Checked against real facts of the owner (a partner type repeated in many facts, a status of one person
  stated many times, food restrictions spread over health and preferences).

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
| `subject_id` | FK `subjects` — whose fact it is |
| `section_id` | FK `memory_sections` — where it lives (a section belongs to a topic, see 3) |
| `related_subject_id` | FK `subjects`, nullable — another subject the fact is about (the owner's feelings about a person) |
| `text` | one thing, complete: a single thought, or a list of items of one kind («does not eat: …»). New details of the same thing are merged into this text, not written as a new fact |
| `valid_from`, `valid_to` | when the fact is true (nullable: unknown) |
| `replaces_id` | FK `facts` — the older fact this one supersedes |
| `status` | lookup: `pending`, `confirmed`, `rejected`, `archived` |
| `locked` | boolean, default false — the owner's lock on one fact; only her hand sets it (see 4) |
| `embedding` | `vector(1024)`, a column of the fact (ADR-0020: a separate table drifts) |
| `fts` | the existing full-text column |
| `created_at`, `updated_at` | |

A fact is current when `status = confirmed`, no confirmed fact replaces it, and `valid_to` is empty or in the future.
Readers get current facts only; history is read on request.

### 3. Topics and sections: a hierarchy, not two flat lists

**Subject → topic → section → facts.** A topic is a large area; a section is a place inside it. Each topic has its own
sections; a flat list of fact types shared by every topic does not describe «food: likes / does not eat / allergies» or
«appearance: colour type / style / care».

- `memory_topics`: code, name, display emoji, the subject kinds it applies to, order.
- `memory_sections`: code, name, `topic_id`, order, and two attributes:
  - `kind` — a cross-cutting lookup (non-exhaustive: likes, dislikes, important, restriction, status, pattern, rule,
    fact). Query understanding (ADR-0028) routes «what does X not like» by `kind` across sections, for every subject kind.
  - `single_current` — the section holds one current fact (a relationship status, a job, where someone lives). A new fact
    there always replaces the previous one.
- Examples (non-exhaustive; the seed set is decided in the step issue with the owner):
  - owner — Food: likes · does not eat · allergies and intolerances · eating habits. Relationships: partner type (likes) ·
    partner type (does not like) · feelings and state (with `related_subject_id`). Appearance: colour type · style · care ·
    does not wear. Health: conditions · medication · doctors. Communication rules: how to talk to her · how to work with
    her.
  - person — one topic «person» with sections: who this is to the owner (`single_current`) · important · likes ·
    does not like · health (another person's health stays pending until confirmed) · general.
  - cat — topics profile, care, health, relations (the content of `cat_block`), each with sections.
- A fact has exactly one section. A food allergy lives in Food → allergies, because that is where an agent planning a
  meal looks; a non-food allergy lives in Health.
- New topics and sections are rows (ADR-0008). The model may propose a new section during a write or a cleanup; it is a
  proposal, and until the owner accepts it the fact goes to the topic's «general» section.

### 4. Access: the reader's key, and the owner's lock on a fact

Access is decided by **who reads**, not by a label on each fact:

- the owner's own agent (the trusted token of kai-mcp) reads everything about her; the other clients' data of the practice stays closed to it;
- the cat sitter reads the cats by the `cat_block` rule (profile, care, relations; health only «critical»);
- a foreign agent sees nothing by default; topics are opened on its token.

A fact carries one thing for the exceptions: `locked` (boolean, default false). A locked fact is not read by the sitter or by a foreign agent; the owner and
her own agent read it. Only the owner's hand sets or clears the lock; nothing else does, no write path, import, model or script. `scope` and `cat_block` stay: `scope` routes
facts between the bots, `cat_block` is the sitter's rule. The existing rule «health of another person is pending until the owner confirms» stays a write rule.
The reasoning and the rejected alternatives are in the amendment of 2026-12-23.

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

### 9. One write path, no repeats

Every write (bot, MCP, import, app) goes through one core function:

1. Resolve the subject (one resolver for every channel, `core/name_mentions.py`).
2. Choose the section: code first (lexicon, keywords, the parser's category), the model only when code cannot decide,
   inside the same parse request — no extra call.
3. Look for the same thing among current facts **of the same section** (vector neighbours; the model is asked only when a
   neighbour exists) and decide:
   - **the same, nothing new** → no new row; the source is added to the existing fact;
   - **the same thing with a new detail** → the detail is merged into the existing fact's text. Code checks that every
     word, number and name of the old text is still there; if so the merge is applied (logged, with undo), otherwise it
     becomes a proposal;
   - **a changed value** (a status, an age, who lives with whom), or any write into a `single_current` section → a new
     fact with `replaces_id`, the old one goes to history;
   - **a new thing** → a new fact;
   - **an agent's inference** → a proposal (ADR-0050).
4. Embed the text (failure → the fact is saved without a vector and embedded later, as now).

### 10. Read and RAG

RAG is an index, not the record (ADR-0001). Retrieval keeps the existing order (ADR-0028, ADR-0021, ADR-0029):

1. Parse the question in code: subject, topic, section kind, polarity.
2. Subject and section (or section kind) known → a direct SQL lookup. No vectors, no model.
3. Subject or topic known → hybrid search (FTS + vector + RRF) **inside that subject or topic**, then rerank.
4. Nothing parsed → hybrid search over all current facts the caller may see, then rerank.
5. The answer is written only from the found facts, every phrase cites fact ids.

Exact data (tasks, money, lists, wardrobe) is read by SQL from its own tables and never goes through RAG.

### 11. The core API for agents (part of #377)

- `bootstrap()` — the owner's card and the topic «communication rules» in full, without search; the first call of any
  agent.
- `search(subject?, topic?, section?, query)` — current facts the caller's key allows (and, for a foreign caller, not the locked ones).
- `write(fact)` — the one write path above.
- `history(subject, topic?)` — superseded and archived facts.

### 12. Cleanup: consolidate and file in one pass (replaces the cluster run of ADR-0056)

Labelling every old fact and then merging the repeats is double work: one thought stored in dozens of facts would be
labelled dozens of times. The cleanup does both at once.

- **Input:** the current facts of one subject. A person or a cat is one shelf (its card holds tens of facts). The owner's
  facts are read in chunks of at most ~60, grouped by the old category, then by date.
- **The model** reads one chunk and returns consolidated facts, each with a section: repeats become one fact; details of
  the same thing are merged into it; values that changed over time become a current fact plus history (`replaces_id`);
  a list fact («does not eat: …») stays one fact in its section. A needed section that does not exist is proposed.
- **Code checks** every result: every number, date and name of the source facts is present; nothing appears that is not
  in the sources. A chunk that fails is not proposed and goes to the report.
- **The owner** sees one proposal per chunk: «N facts → M facts», grouped by topic and section; accept or reject with
  undo. Accepted: new facts confirmed with embeddings, old facts archived and kept as sources.
- **Cost before any call:** the number of chunks, input and output tokens and the total in $ are computed without the
  model and shown to the owner; nothing runs without her «yes».
- Repeats across chunks of the owner's facts (the same thought under two old categories) are caught by the write path
  (9) when the accepted facts are written: a second copy merges into the first.

## Migration

Expand → migrate → contract, one step per issue, each useful on its own, `user_id` everywhere:

1. Topics and sections (lookups), `section_id`, `related_subject_id`, `valid_from`, `valid_to`, `replaces_id` on facts.
   New writes choose a section and go through the write path of section 9 — new repeats stop here. Old facts are **not**
   labelled one by one: they are filed by the cleanup (step 3).
2. `subjects`; every fact gets a subject; clients are linked to people.
3. Cleanup: consolidate and file (section 12). Until step 5 it uses the existing cleanup proposals (ADR-0054).
4. Settings, limits and the codeword dictionary move out of memory.
5. `fact_sources` and `memory_proposals`; review columns move out of the fact row; all proposals on one screen.
6. The status lookup (kept by a trigger) and the owner's lock on a fact; the readers move off `is_current` / `is_archived` / `review_status` in step 7.
7. The core API (`bootstrap`, `search`, `write`, `history`); the old columns (`category`, `key_name` as a type carrier,
   review columns) are dropped and the table is renamed to `facts` only after every reader and
   writer uses the new columns.

Every data step: a dump before, a dry run first, `--apply` only after the owner's explicit «go apply». No paid model run
(evals included) without a cost estimate and the owner's permission.

## Alternatives rejected

- **Keep one table and add columns.** This is what happened since ADR-0005; every new need added a column to the fact row
  and a special case to every reader.
- **One lookup for topic and type together.** The current mixed category shows the failure: shelves that hold unrelated
  facts, and routing by type available only where the type was encoded by hand.
- **A flat list of fact types shared by all topics.** It cannot say «food: does not eat / allergies» or «appearance: colour
  type / style»; sections per topic can, and the cross-cutting `kind` keeps routing by «likes / does not like».
- **Label every old fact first, merge repeats later.** One thought stored in dozens of facts would be labelled dozens of
  times; code alone leaves a large share unlabelled. Consolidating and filing in one pass reads each fact once.
- **Skip a new fact when a similar one exists.** Loses the new detail; the write path merges the detail instead.
- **A separate table for embeddings.** Rejected again for the reason of ADR-0020: a vector apart from its fact drifts.
- **Merge `people` and `cats` into one subject table with all fields.** Their details differ (birthdays and accounts vs
  photos, health and care); a supertable with detail tables keeps both and adds new kinds without nullable columns.
- **Clean up by the old mixed categories without sections.** The result would have to be refiled; the cleanup files each
  consolidated fact into its section in the same pass.
- **Everything in vectors.** Rejected in ADR-0001: exact values and aggregates are unreliable by similarity.

## Consequences

- More tables, joins in every read path; covered by the existing repo layer (`handler → repo → pg_*_repo → Table`).
- Routing by section and its kind works for every subject: more questions answered by SQL, fewer model calls.
- A thing is stored once: a repeat adds a source, a detail extends the fact, a change replaces it.
- Agents get a stable contract (`bootstrap`, `search`, `write`, `history`) independent of the storage.
- A new subject kind, topic or section is a row in a migration; a new foreign agent is a token with its open topics.
- The migration touches every memory reader; it is done in steps, and the old columns stay until the last step.

## Amendment 2026-12-22: read by sections goes first

After the consolidation (#424) the facts lie in their sections, but the search did not use them: a question about food returned
the ten nearest phrases and could leave the allergies out. The read half of section 11 (`bootstrap`, `search` by subject,
topic and section) therefore moves before steps 4–6 (#467); it needs no migration and does not depend on them.

Two rules are added to section 10:

- **A restriction is never cut by a limit.** Facts of the kinds `restriction` and `important` of the asked topic are always
  returned, and first. When something else did not fit, the answer says which sections were cut.
- **The topic is found by code**, from a lexicon next to the subject parser; no model is called for it.

`bootstrap` leaves out intimate facts, traumas and details of health: they are returned only to a direct question.

## Amendment 2026-12-23: access is decided by the reader's key; a fact has only the owner's lock (#423)

Replaces section 4 as first written (a `memory_audiences` table, an audience on every fact, a set of audiences per token). A first version of this amendment
made the audiences a ladder with a strict reading mode; the owner's decision below replaced it before anything reached production.

**What decides.** The reader's key: the owner's own agent reads everything about her (the lock does not apply to it; other clients' data of the practice
stays closed, as before); the sitter reads the cats by the `cat_block` rule minus locked facts; a foreign agent reads nothing by default
(`TopicScope.foreign`: an empty list of open topics is nothing, unlike the old `from_setting`, where empty means the whole built-in list), is given topics on its
token, and never reads a locked fact. There is no foreign agent today: no token and no screen are built, only the rule and its tests.

**The lock.** `memories.locked`, boolean, default false, nothing to transfer. Set and cleared only by the owner (`PATCH /api/memory/{id}/marks`); a guard test lists the
files allowed to touch the column. On a merge the lock of any source stays on the result and an undo returns it as it was (a lock changed by hand since is
not overwritten). A fact that replaces a locked one is locked too, on every path that makes the replacement, including the acceptance in «На решении»; taking the
replacement back takes the inherited lock back, a lock set or cleared by hand stays (`locked_from` records which is which). Money and intimate sections do not lock: they set `offer_unasked = false` at write by a rule in code, which only stops an unasked offer.

**Why so, and not**
- *Not an audience stored on every fact (a ladder owner < agents < sitter, a strict mode, lists of topics and words that close facts).* The reader's key already says who
  reads, so a stored audience restates it and has to be kept in step with it. The sitter's rule is live: a cat fact moved from health to care is open to the
  sitter at once, and back, closed at once; a stored audience would be wrong until the next sync. A closed default («no audience = the owner only») hides every old fact
  from the agents until a data transfer has run, hence two reading modes and a window of two behaviours. A ladder cannot say «the sitter sees it, the agent does not».
  Lists of topics and words that close facts are guesses at the meaning of a text with no model: a false «closed» loses a fact for the agent, a false «open» leaks it.
  One fact the owner does not want to show is her decision, made by hand.
- *Not a lock set by the system* (an intimate section locked on its own). A lock the system sets cannot be told from her choice, and she could not trust that a fact is
  open because she left it open. The automatic part is the weaker `offer_unasked`.
- *Not a lock that also binds her own agent.* The owner decided otherwise: her agent exists to know everything about her.
- *Not a table of grants per reader.* With three readers and one exception a column is enough; a foreign agent's open topics are a setting of its token. A table is
  added when there is a second foreign agent and something to put in it.

**Status stays.** `status_id` is kept by a trigger from `review_status` + `is_archived`, so every existing writer is covered without a change; `scripts/memory_status_move.py`
fills the old rows (dry run, `--apply`, `--undo` by manifest, a check). The one definition of «current» (section 2) is a SQL fragment, `core/memory_current.py`, not a
view: a view over `memories` would block the `DROP COLUMN` of step 7. Readers move to it with step 7, when the flags go.
