# MEMORY — memory data model

> **Status: AS-BUILT, code conforms to `6a1385af`** (+ #85: `🎭 Фигуранты`
> codeword-dictionary category + `get_figurant_facts` / `figurant_prompt_block`).
> Notion→PostgreSQL
> migration is complete. Schema: `value_text` dropped (#146), `notion_id`
> dropped (#149), `user_notion_id`→`user_id` (#144). `долг_` / `цель_` facts
> are diverted to the `debts` / `goals` tables and never persist here
> (#6 / #205). Search: one hybrid path
> (`core/memory_search.py`: Postgres FTS + pgvector → RRF → optional Haiku
> rerank; ADR-0020/0021 as amended), exact ILIKE only on destructive paths.
> (+ #379: `core/memory_search.py` takes an optional `topics` filter (`core/memory_mcp_scope.py`) for the read-only MCP search, ADR-0048.)
> (+ #380: table `mcp_memory_writes` (journal of MCP writes, migration `f2b4c6d8e0a1`) and `source = 'mcp'`, ADR-0049.)
> (+ #384: `source = 'mcp_observation'` and the route `POST /api/mcp/memory/propose`, ADR-0050.)
> (+ #388: the `kai-mcp` token uses the trusted profile `TrustedScope`; the answer carries `owner` (city, zone, local time).)
> (+ #389: column `memories.import_sources` (migration `e5a7b9c1d3f4`), `source = 'import_claude'`, ADR-0053.)
> (+ #392: table `memory_cleanup_groups` (migration `f6b8c0d2e4a6`), `source = 'memory_cleanup'`, ADR-0054.)
> (+ #352: an appearance fact about the owner from the bot or the Mini App form goes to the atelier style profile
> (`obraz_profile`), not to `memories`; `parse_and_store` returns `kind: "obraz"`, ADR-0055.)
> (+ #393: tables `memory_statements`, `memory_clusters`, column `memories.similar_to` (migration `c1e3a5b7d9f2`), ADR-0056.)
> (+ #419: topics and sections, domains, `memory_proposals` (migration `d2f4a6c8e0b1`), one write path, ADR-0058/0059.)
> (+ #420: table `subjects`, `memories.subject_id` / `related_subject_id` (migration `f1b3d5e7a9c2`), one subject resolver.)
> (+ #467: reading by shelves for the MCP routes — `core/memory_shelf.py`, the topic lexicon in `core/query_parse.py`, `POST /api/mcp/memory/bootstrap`; MCP read contract v2; the section `about.who` and the column `memories.offer_unasked`.)
> (+ #423: `memory_statuses`, `memories.status_id`, `memories.locked` (migration `c6e8a0b2d4f7`), `core/memory_current.py`, ADR-0058 §2, §4.)
> (+ #477: the block «also found» next to a shelf, `memory_shelf.also_found`, `query_parse.subject_words`.)
> (+ #422: tables `fact_sources` and the references of `memory_proposals` (migration `a4c6e8b0d2f5`), the inbox «На решении» (API only), ADR-0058 §5, §6.)
> Update this spec in the same PR that changes the memory schema or search strategy.

> Source of truth is the code, not Notion specs. Every statement is
> verifiable against the files in the "Verify against code" section at the
> end. Where the code diverges from ADR-0005/ADR-0020, the CODE is
> documented and the divergence is flagged explicitly.

## Purpose

Memory is the long-term store of facts about the user and their surroundings,
shared by both bots (Nexus + Arcana). It holds short textual assertions with a
category, a key tag, and a relation to a person/object.

What it holds (categories, `core/memory.py:CATEGORIES`, 16 items):
`🦋 СДВГ`, `👥 Люди`, `🏥 Здоровье`, `🛒 Предпочтения`, `💼 Работа`,
`🏠 Быт`, `🔄 Паттерн`, `💡 Инсайт`, `🔮 Практика`, `🐾 Коты`,
`💰 Лимит`, `🔒 Постоянные`, `📥 Доход`, `📋 Долги`, `🎯 Цели`,
`🎭 Фигуранты`.

Of these, only twelve are real stored categories. `save_memory`
writes budget facts with `category="💰 Лимит"`; `🔒 Постоянные` / `📥 Доход`
are *display labels* that `core/budget.py` derives from the key prefix
(`постоянно_` / `income_`) on read — no row is stored with those categories.
`📋 Долги` and `🎯 Цели` are **dead in `memories`**: a `долг_` / `цель_` fact
from `save_memory` is diverted at write time (`parse_and_store`, see Write) to
the `debts` / `goals` table (`pg_debts_repo` / `pg_goals_repo`, #205), never
persisted as a Memory row.

`🎭 Фигуранты` (#85) is a codeword dictionary — one row of the table `arcana_codewords` (`user_id`, `word`, `meaning`,
`is_active`; #421, not a Memory row; the memory parser diverts the category to `core/codewords.py`, the way it diverts `долг_` /
`цель_`; `scripts/codewords_move.py` moved the old rows, none are left) per "codeword → who/what it is". Kai hides the identities of raskladi subjects
behind common-noun nicknames («корабль», «дом») to keep names out of the bot
chat. The Arcana session parser
(`arcana/handlers/sessions.py:handle_add_session`) pulls **only this
dictionary** via `get_figurant_facts(user_id)` and injects it into the Haiku
`PARSE_SESSION_SYSTEM` prompt (`figurant_prompt_block`) so a codeword used as
a question subject is read as a figure, not a metaphor, and lands in
`session_name` as `{Client} — {codeword} ({real name if known})`. The same
facts also go into the Sonnet interpretation context (both the single-triplet
and multi-session paths). No figurant rows → parser behaves exactly as
before.

Boundary "memory about the user" vs "domain knowledge":
- Memory — about the user and related people/objects (preferences, patterns,
  ADHD adaptations, notes about people and cats).
- Domain knowledge (the Arcana grimoire, Tarot cards, etc.) — NOT memory, it
  lives in its own domain tables. There are no domain entities in the memory
  code.
- Budget configuration that still lives in `memories` (category `💰 Лимит`):
  keys `лимит_` / `постоянно_` / `income_` / `разовый_`, read via
  `core/budget.py`. Debts (`долг_` → `debts`, `b0116c6`) and goals (`цель_` →
  `goals`, #205) were extracted to their own tables and never reach
  `memories`. ADR-0005 marks the remaining limit/income facts as a "parked
  follow-up" for finance-module extraction; in the code they are NOT extracted
  yet.

## Schema (as built, from the migration)

A single `memories` table (PostgreSQL). Alembic migration
`alembic/versions/j0c1d2e3f4g5_core_memories_pg.py`, revision `j0c1d2e3f4g5`,
down_revision `i9d0e1f2g3h4`. SQLAlchemy Core mirror —
`core/repos/memories_table.py` (matches column-for-column).

| Column | Type | Constraints / default |
|---|---|---|
| `id` | BigInteger | PK, autoincrement |
| `fact_text` | Text | NOT NULL |
| `key_name` | Text | NOT NULL, default `''` |
| `category` | Text | NOT NULL, default `''` |
| `scope` | Text | NOT NULL, default `'global'` |
| `source` | Text | NOT NULL, default `'manual'` |
| `related_to` | Text | NOT NULL, default `''` |
| `is_current` | Boolean | NOT NULL, default `true` |
| `is_archived` | Boolean | NOT NULL, default `false` |
| `user_id` | Text | NOT NULL, default `''` |
| `created_at` | TIMESTAMP(tz) | default `now()` |
| `updated_at` | TIMESTAMP(tz) | default `now()` |
| `embedding` | vector(1024) | nullable |

Indexes (from the migration):
`ix_memories_key_name` (key_name), `ix_memories_category` (category),
`ix_memories_scope` (scope), `ix_memories_is_current` (is_current),
`ix_memories_user` (user_id).

`embedding` was added by a second migration
(`alembic/versions/y5z6a7b8c9d0_memories_embedding_pgvector.py`, down_revision
`x4y5z6a7b8c9`) with its own `hnsw (embedding vector_cosine_ops)` index
(`idx_memories_embedding`) and a `CREATE EXTENSION IF NOT EXISTS vector`
shared with `arcana_triplets` (ADR-0006's table — the first pgvector
consumer). This column is intentionally **not** declared on the
`core/repos/memories_table.py` SQLAlchemy Core `Table` object — all reads/
writes of it go through raw SQL in `core/memory_rag.py`, the same pattern
`core/rag.py` uses for `arcana_triplets`. Nullable: existing rows have no
embedding until `scripts/migrate_memory_embeddings.py` backfills them.

Domain object `Memory` (`core/repos/pg_memory_repo.py`,
`@dataclass`) maps a row: `id` (str), `fact`←fact_text, `key`←key_name,
`category`, `scope`, `source`, `related_to`←related_to,
`is_current`, `is_archived`, `user_id`, `date`←created_at[:10],
`updated_at`←ISO.

Field values as actually used in the code:
- `scope` ∈ {`global`, `nexus`, `arcana`}. bot_label→scope mapping:
  `☀️ Nexus`→`nexus`, `🌒 Arcana`→`arcana`, otherwise `global`
  (`pg_memory_repo.bot_to_scope`).
- `source` ∈ {`manual`, `auto`, `mcp`, `mcp_observation`}; `mcp` is written only by the MCP write path (ADR-0049), `mcp_observation` only by
  the MCP observation path (ADR-0050). `core/memory.py:save_memory` and
  `MemoryRepo.save_parsed` (auto-suggest confirm) both hardcode `"manual"`
  regardless of how the fact was captured (see #148); `core/location.py`
  is the one path that actually writes `source="auto"`.

## How it works

### Layers
`handlers → core/memory.py → core/repos/memory_repo.py (_repo) →
core/repos/pg_memory_repo.py → memories_table (PG)`.
`memory_repo.py` — a thin seam over `PgMemoryRepo`; singleton `_repo`.
All sync SQL is wrapped in `asyncio.to_thread`.

### Write
`core/memory.py:parse_and_store(text, user_id, bot_label)` is the
Message-free core (Haiku parse → `долг_` / `цель_` diversion → alias
canonicalization → write); `save_memory(message, …)` calls it and layers the bot-side
effects (replies, СДВГ tip, `message_pages` plaque). The Mini App FAB calls
`parse_and_store` directly (#6). Steps:

`save_memory(message, text, user_id, bot_label)`:
1. `maybe_convert` (EN→RU keyboard layout).
2. `_parse_fact` — Haiku (`claude-haiku-4-5-20251001`, temperature=0,
   max_tokens=200) → `(fact, category, связь, ключ)`. Invalid category →
   `💡 Инсайт`; full parse failure → fallback
   `(текст, "💡 Инсайт", "", "факт")`.
3. `scope = bot_to_scope(bot_label)`.
4. For non-limit facts with `связь` — `_resolve_alias`: canonicalize the name
   through already-saved records (regex patterns for nicknames/aliases,
   depth ≤3, cycle protection).
5. Write:
   - `ключ` starts with `долг_` → **not written to `memories`**:
     `_parse_debt_from_fact` parses amount/deadline and
     `pg_debts_repo.upsert(user_id, name, "i_owe", …)` (`b0116c6`).
   - `ключ` starts with `цель_` (≠ `цель_подушка`) → **not written to
     `memories`**: `_parse_goal_from_fact` parses name/target/monthly and
     `pg_goals_repo.upsert` (#205). `save_memory` returns
     `kind: "goal"`.
   - an appearance fact about the owner (`core/obraz_memory.py:is_appearance`: category `🪞 Внешность`, or `💡 Инсайт` /
     `🛒 Предпочтения` / `🗂 Прочее` with body or clothing words) whose route is `self` or whose `связь` is a self word →
     **not written to `memories`**: one entry in a section of `obraz_profile` (`store_appearance`, section chosen by words,
     trust `stated`); `kind: "obraz"`. A failed atelier write falls through to the memory write below (#352, ADR-0055).
   - `category == "💰 Лимит"` and `ключ` present → `_repo.upsert` (find by
     `key_name` + owner among non-archived, update; else create — key match
     is category-independent since `a730a43`/#194). Returns `(id, was_updated)`.
   - otherwise → `_repo.add` (always INSERT a new row).
6. Side-effect: for category `🦋 СДВГ` and a new record — `_get_adhd_tip`
   (Sonnet, `config.model_sonnet`, temperature=0.7) sends a tip.
7. For the plain-fact reply branch (not a budget key), the confirmation
   message is registered in `message_pages` (`page_type="memory"`,
   `bot=scope`) so a reply on it can later correct the record (see Reply
   corrections below).

### Sections (ADR-0058, ADR-0059)

`memories.section_id` → `memory_sections` → `memory_topics` → `domains`; which subjects a topic is open to is
`memory_topic_kinds`. All of them are lookup tables seeded by migration `d2f4a6c8e0b1` (the list of topics and sections
lives there). Every topic has a `general` section. `memory_sections.single_current` marks sections where a new value
replaces the old one for the same subject and the same `related_person_id`. `category` and `key_name` are unchanged.
Facts written before the migration have no section.

The section is chosen by `core/memory_taxonomy.py:choose`: what code is sure of (allergy, «не ест», likes of a person),
then the key «раздел» of the same parser request, then a fallback by category and `cat_block`. An unknown section
becomes `general`. A change of a person fact's type or of a cat fact's block in the Mini App moves the section with it;
a section never changes `cat_block`.

### Subjects (ADR-0058 §1)

A fact says whose it is with one link: `memories.subject_id` → `subjects` (`kind_id` → `subject_kinds`: the owner,
a person, a cat; a new kind is a row). `related_subject_id` is who else it is about. Every row of `people` and `cats`
has its own subject. A client of Arcana has none of its own: it is reached through `clients.person_id`.

Until #425 the old columns stay the source: database triggers (migration `f1b3d5e7a9c2`) set `subject_id` from
`person_id` / `cat_id` and `related_subject_id` from `related_person_id`, whoever writes, and delete the subject of a
deleted card. A writer sets `subject_id` itself only when there is no card on the row: the owner's own fact before she
has a card, and a general fact about cats (the owner's, section `cats_general` of the cats domain).

Whose a new fact from the bot or the Mini App is (`core/memory_routing.py:route_subject`): a named person or cat → it;
namesakes → a question; an unknown name in the people category → «create a card?»; «мы / у нас» → no subject; the first
person or a word for the owner → the owner. A fact with neither is written on the owner at once, with «Отменить»
(`mr:undo:*`), when its topic is only ever about her (food, health, ADHD, home, interests, money, about me). It asks
«Это про тебя?» (nothing is written before the answer) when the text says «он / она / они», holds a first name without
a card, describes a look, or its topic may be about people. A confirmed suggestion («🧠 Да, запомнить») is written at
once and the same question is a button under it (`mr:at:*`).

`scripts/memory_subjects_backfill.py` (dry run by default) fills the rows written before and reports what it cannot.

### One write path (ADR-0058 §9)

`core/memory_write.py` serves the bots, the Mini App, MCP and the import. The new fact is compared with the current
facts of the same subject, of the same section or without one (a `general` fact is compared with all of them).

| Verdict | Owner's own words (bot, app, MCP remember) | Import, agent's guess, a fact that goes to review |
|---|---|---|
| the same thought | no new row, one more mention | the same |
| the same thing with a detail | merged into the old fact if code sees every word, number and negation kept and nothing added; otherwise the new row is written and the owner is asked «объединить / оставить отдельно» | written as pending, `similar_to` |
| a changed value, or a `single_current` section | new row with `replaces_id`, the old one gets `is_current = false`, `valid_to` | written as pending with `replaces_id`; the old one goes to history when the owner confirms |
| new | new row | new pending row |

A `restriction` or `important` fact never goes to history by the model's word. Any failure of the check writes the fact
as a new one. Budget, system and dictionary rows skip the path.

`memory_proposals(kind, payload, status, created_at, decided_at)` keeps what was done without asking (`detail`,
`replace`: can be undone) and what waits for an answer (`merge`). Buttons are `mp:*` in both bots
(`core/memory_proposal_ui.py`). Undo never overwrites a fact edited since. MCP writes are undone through
`mcp_memory_writes` instead. Deleting or erasing a fact deletes the proposals that hold its text.

### Sections in reading

The direct route for a person or a cat takes the type of a fact from the text, else from the kind of its section
(`likes` / `dislikes` / `important`; `restriction` counts as important), else from the key. The Mini App shows «тема · раздел» on a
fact and changes it (`GET /api/memory/topics`, `PATCH /api/memory/{id}/section`). `scripts/memory_file_obvious.py` files the old
facts that need no judgement (dry run by default).

**Reading by shelves (#467, ADR-0058 §10 and the amendment of 2026-12-22).** `memory_search.answer(..., shelves=True)` (only the MCP
routes pass it; the bots and the Mini App are unchanged) reads a shelf with direct SQL when the subject and a topic are known: no
vector, no model.

- **Topic of the question** — `query_parse.detect_topic`: a lexicon of word stems per topic code (food, health, communication, work,
  home, relationships, adhd, money, interests, appearance, practice, projects, about) plus phrases («как со мной общаться» is
  communication and wins over the rest; «аллергия» is food and health; a named section such as «лекарства» narrows the topics to its
  own). A topic word is never taken for a name. For a person: «кто такой» → section `who`; «подарить» → `likes`, `dislikes`;
  «приготовить» → `food`, `likes`; «работа» / «где живёт» / «здоровье» → `work` / `lives` / `health`. A name in the question
  decides the subject: «что подарить <name>» is about that person, not the owner; homonyms are separate blocks. A topic with no name
  and no «я» is about the owner.
- **Order** (`core/memory_shelf.py`, `SECTION_ORDER`): first the sections that are never cut (kinds `restriction` and `important`,
  `food.dislikes`, `person.who`, the whole topic `communication`), then the asked sections, then the rest in the order of the topic;
  food is allergies → does not eat → habits → likes. A person is who → important → health → food → asked → the rest. Free words of
  the question sort facts inside a section and drop nothing.
- **Ceiling** — `CEILING` characters of fact text per block on top of the never-cut facts. What does not fit is named in `truncated`
  (`{topic, section, name, omitted}`). Never-cut facts ignore the ceiling.
- **Nothing found on shelves** (no topic, facts without a section, an empty shelf) → the route table below, unchanged.
- **«Also found»** (#477, owner's shelf only). A wide topic word sends the question to one shelf while the fact may lie on another
  («переезд» reads «Быт», the plan to move for work lies in «Работа → планы»). After the shelf is read, `memory_shelf.also_found`
  looks for the owner's facts **outside the shelf that was read** (the topics of the question; for a structured request with a
  section, the rest of the topic) by the words of the question that are not topic words (`query_parse.subject_words`: topic words,
  question words and the verbs of a question are dropped). Full-text search only (the vector is not computed on this path, no model);
  at most `ALSO_LIMIT` (10) facts, best match first, no repeats of the shelf. A question made of topic words only («придумай ужин»,
  «как со мной общаться») has no words left: no block, the answer is the same as before. A named person or cat is read as a whole
  card, so it has no block. The same filters and `scope.sql` apply as on the shelf: a closed topic does not come out here, and the owner's lock hides a fact from a foreign agent only (the owner's own agent ignores it, as on the shelf).
- Every query carries the common read filters and `scope.sql`, so a closed topic does not come out by the question, the structure
  or the map.

### Embedding indexing (ADR-0020)

Every write that reaches `PgMemoryRepo.add`/`.upsert` — not just
`save_memory()` — spawns a fire-and-forget `asyncio` task
(`core/repos/pg_memory_repo.py:_spawn_index`) that embeds
`core/memory_rag.py:_embed_text` — the fact text only (a person's fact gets
the person's name via `owner_fact`, because person facts are stored without
it; the alias tail and category are NOT embedded; a tombstone embeds nothing) — via Voyage
(`voyage-4-lite`, dim 1024, client shared with `core/rag.py`) and writes it
to the `embedding` column. This covers `save_memory()`, auto-suggest
confirm (`save_parsed`), budget upserts (`_save_memory_entry`), and
`core/location.py:set_user_location` uniformly, because the hook lives at
the repo layer, not in any one caller.

`upsert`'s update-existing-row path first `NULL`s the row's `embedding` in
its own try/except'd transaction (separate from the field-update
transaction) before the reindex task fires — a changed fact must not keep
matching on its old text, and a missing `embedding` column (unmigrated
checkout) must not roll back the primary write.

`PgMemoryRepo.update_fields(memory_id, fact=, category=, related_to=)` is a
point-update by `id` (distinct from `upsert`, which matches by
`key_name` + owner, category-independent since #194) used by the
reply-correction path; it re-embeds the row's current values the same way.

### Reply corrections (#188)

A reply to a "🧠 Запомнил …" plaque is parsed by
`core/reply_update.py`'s `page_type="memory"` schema into
`{move_to_notes, fact, category}`:
- `fact`/`category` set → `PgMemoryRepo.update_fields` patches the row
  in place (`core/reply_update.py:_apply_memory`).
- `move_to_notes=true` — handled by the bot-specific handler *before*
  `apply_updates` (it's a cross-domain move, not a field patch): Nexus
  archives the memory row and creates a `📝 Заметки` entry from the
  plaque's own text (`nexus/handlers/reply_update.py:_move_memory_to_notes`);
  Arcana has no notes feature, so the same reply gets an explicit
  "нет заметок" message instead of falling through to `unknown`.

Budget-key branches (`постоянно_`/limit facts; and `цель_`/`долг_`, which
never reach `memories`) are not registered for reply-correction — budget
config is editable via `/budget` and the Mini App.

### Read
Two modes:

**Owner scoping (#202).** Every owner-scoped table keys on `user_id`. Both
Telegram accounts of the single owner resolve to one shared `user_id`
(`core_identity.user_id`, folded by migration `e067a1b2c3d4`), so
`_find_pages_by_hint` / `search_memory` / `get_memories_for_context` / the
destructive flows now pass `user_id` down to the query without fragmenting
the owner's own memory across devices. `recall_from_memory` is the one
exception — it stays owner-wide (inline, latency-sensitive, read-only hint).

1. Exact key — `find_by_exact_key(key, user_id, page_size)`:
   `key_name == key` (strict equality), `is_current=True`,
   `is_archived=False`, sorted by `updated_at desc`. Actual calls:
   `budget_payday` (`nexus/handlers/finance.py`). The timezone and the city are not read from here: they live in `user_settings`
   (#421, `core/location.py`).
2. Substring search — `search(terms, scope, user_id, page_size, match_all)`:
   `ILIKE %term%` over `fact_text`, `key_name`, `related_to` (AND over terms
   with `match_all=True`); activity filter (`is_current=True`,
   `is_archived=False`); optional `scope` and `user_id`; sorted by
   `created_at desc`. **Destructive / exact-recall paths only** (see below);
   informational search does NOT use it.

### Hybrid search (`core/memory_search.py`; ADR-0020, ADR-0021 as amended)

One path for `search_memory` (bot), `get_memories_for_context` (prompt
injection) and Mini App `GET /memory?q=`:

1. **FTS leg** — generated column `memories.fts` (`tsvector`, config
   `russian`: `fact_text` weight A, `related_to` weight C; `key_name` is not
   indexed; GIN `idx_memories_fts`). Query = significant words OR-ed
   (`fts_query`), ranked by `ts_rank`, top 20.
2. **Vector leg** — Voyage query embedding, pgvector cosine, top 20.
3. **RRF** (k=60) fuses the two rankings.
4. **Haiku rerank** (`rerank`, temp 0) orders the top ≤25 candidates and
   returns ≤k ids (valid `[]` = nothing relevant; bad answer → RRF order).
   Enabled for `search_memory` (k=5) and Mini App (k=20); the context path
   runs without it (an LLM downstream does the filtering).

Shared read filters (one SQL fragment for both legs): `is_current`, not
`is_archived`, `review_status='confirmed'`, `fact_text <> ''` (tombstones left
by «Стереть»), and not a `rejected` person. `scope` matches OR `global`.
Graceful: no Voyage key → FTS only; Haiku failure → RRF order; DB error → `[]`.
Hooks reserved for later stages: `person_ids` (subject filter) and `trace`.

### Query understanding before retrieval (`core/query_parse.py`, `memory_search.answer`)

`search_memory` (bot) and Mini App `GET /memory?q=` call `answer()`, which first parses the
question deterministically (no LLM): **subject** (`self` / person via `pg_people_repo.resolve` /
`ambiguous` homonyms / `unknown_person` / `unclear`) and **type** (negation or allergy →
`important`+`dislikes`; «любит» → `likes`; «важно» → `important`) and **intent** (facts / birthday).
Case of letters is never used; people are found by `resolve` only.
Writing a fact is stricter than searching: import, MCP and the bot take its person from `pg_people_repo.resolve_mention` (`core/name_mentions.py`), where a shared first name is a question.
**Input is the original message text** — the classifier (regex prefilter or Haiku) only decides "this is a memory search"; its `query` (trimmed keywords) is never passed to `answer()` (`core/classifier.py:process_item` puts the original text into `data["text"]`; the Nexus/Arcana handlers read `text` first).
Person facts are shown through `owner_fact`, which replaces any old `Name:` prefix belonging to the card's name/aliases with the primary name.

| Parsed | Route | Empty result |
|---|---|---|
| person(s) + type | `direct`: SQL by `person_id` + type from `key_name`, one labeled group per person | «не знаю», no similar facts |
| person(s) + birthday | `birthday`: card (`birthday_context`) | «ДР не указан» |
| self | `hybrid_self`: hybrid restricted to own facts (`person_id IS NULL` or the self card), strict rerank | none |
| person, no type | `hybrid_person` (`person_ids`) | none |
| subject and topic known, MCP only (`shelves=True`) | `shelf`: sections in the order above, ceiling, `truncated` | falls through to the rows above |
| unresolved name in subject position and not found in facts | `unknown_person` | — |
| anything else | `hybrid` (stage 1) | none |

Rerank prompt rules: negation vs affirmation mismatch = irrelevant; another person = irrelevant;
empty beats wrong. Env `MEMORY_QUERY_UNDERSTANDING=0` falls back to plain hybrid. No schema changes.

### Answer in the bot's own words (`core/memory_answer.py`)

After `answer()` the bot paraphrases the found facts (Haiku 5.5, thinking off, no `temperature`; `MEMORY_ANSWER_MODEL`
rolls back, `MEMORY_GENERATE_ANSWER=0` disables). The model sees only the structured `Result` (groups, fact id/text/
date/platform/quote) and returns lines with the fact ids each line rests on. A strict grounding check discards the
answer (the previous list is shown) on: bad format, a foreign/other-group id, a line without ids, a number / capitalised
name / meaningful word not present in the cited facts, size limits, or an empty answer for non-empty input; also on
timeout (8 s) or API error. Facts-free branches (birthday, "don't know", unknown name, empty, a single fact) never call
the model. Every attempt is recorded in `memory_answer_log` (outcome, reason `check_N`/`timeout`/`api_error`, fact
ids, latency, tokens — no texts); `scripts/memory_answer_stats.py` prints the daily success/fallback split.
The answer carries a "Все факты (N)" button (state in SQLite `pending_kv`) that opens the usual checkbox list;
the source line ("по фактам из TG/VK, 2024–2025") is built from the facts, not by the model. Mini App does not generate.

Opted out of hybrid (exact ILIKE, `use_semantic=False`): `_resolve_alias`
(alias recall must stay exact) and the destructive flows `deactivate_memory` /
`delete_memory` (they act on every / the-only found row without
confirmation — a nearest-neighbor false positive would silently
deactivate/archive the wrong fact).

`search_memory_semantic` (`core/memory_rag.py`) remains as a low-level vector
query; `min_score` is an optional coarse pre-filter nobody passes.

Derived reads:
- `find_by_category(category, is_current, scope, user_id, page_size)`
  — exact category match (empty `category` = no category filter).
- `find_by_key_prefixes(prefixes, user_id)` — `key_name ILIKE p%`;
  used by the budget (`core/budget.py`, prefixes `income_`,
  `постоянно_`, `лимит_`, `разовый_` — `цель_`/`долг_` live in their own tables).
- `find_recent(is_current, scope, user_id, page_size)` — the latest
  non-archived ones.

`core/memory.py:_find_pages_by_hint` on top of `search`: shortcut by category
name (`сдвг`/`люди`/…→category, via `find_by_category`), otherwise
tokenizes the hint (stop words + naive case-ending stemming —
`core/ru_morph.py:strip_case_ending`, imported into `memory.py` as
`_normalize_word`, extracted in #136 and shared with the debts
name-matcher) → `search`.

### Record lifecycle (soft-delete, two flags)
- `is_current` — "currency". `deactivate_memory` → `set_active(ids, False)`
  (`_pg.set_current`), `is_current=False`. The record stays in search
  results but is marked "(неактуально)"; it can be restored (reactivate).
- `is_archived` — "deletion". `delete_memory` → `archive(id)`,
  `is_archived=True`. Archived records are excluded from all reads
  (`_base_active_q` filters `is_archived == False`). There is no hard row
  delete in the code.

### Callers
- Bots, memory handlers: `nexus/handlers/memory.py`,
  `arcana/handlers/memory.py` — save / search / deactivate / delete /
  auto_suggest (inline yes/no).
- Prompt context: `get_memories_for_context(user_id,
  keywords, bot_label, max_results)` — filters by owner (`user_id`, threaded
  through `_find_pages_by_hint` since #202) **and** by scope (keeps a scope
  match OR `global`), returns a text block "Контекст из памяти:". Called by
  `arcana/handlers/sessions.py`, `clients.py`, `rituals.py`.
- Auto-save: `core/location.py:set_user_location` (the zone and the city
  go to `user_settings`, not to Memory, #421) — the sole location writer (ADR-0016). It used to be
  double-called from `core/classifier.py`'s `timezone_update` branch
  together with a separate raw-text `save_memory()`, producing two
  uncoordinated rows from one message; the duplicate call was removed.
- Budget: `core/budget.py` via `find_by_key_prefixes`.
- Recall by word: `recall_from_memory(keyword)` (Nexus finance/tasks) — ILIKE
  only, no semantic fallback (synchronous, called inline during parsing of
  other flows; latency-sensitive).
- Reply corrections: `core/reply_update.py` (`page_type="memory"`),
  `nexus/handlers/reply_update.py`, `arcana/handlers/reply_update.py`.
- Mini App (PG-native, `PgMemoryRepo` directly):
  - `GET /api/memory` (`routes/memory.py`) — rows via
    `find_recent(is_current=None if include_inactive else True, page_size=500)`:
    `is_current=True` only, or every non-archived row when `include_inactive=1`
    (#6, for reactivation). Excluded from the flat personal list:
    - the budget/ADHD categories (`EXCLUDED_CATEGORIES` — own screens);
    - system / finance-only keys (`EXCLUDED_KEY_PREFIXES` = `tz_` / `city_` /
      `impulse_windfall_` / `цель_` — the last because goals are stored under
      `💰 Лимит`, not `🎯 Цели`, so the category filter misses them; #197, #6);
    - **any** row whose `category == 💰 Лимит` **or** whose key starts with a
      `_BUDGET_KEY_PREFIXES` prefix (`income_` / `постоянно_` / `разовый_` /
      `лимит_`) — regardless of key shape, so an oddly-keyed budget row never
      leaks into the flat list as a card (and never shows a stray
      "неактуально"; #6). Only the `is_current` ones of those are collected
      into `budget_mems`, mirroring the budget which counts current rows only.
    The grouped `💰 Лимит` view (`_group_budget_memories`, #49b — Постоянные /
    Разовые / Лимиты / Доход) is returned **only** when `cat=💰 Лимит`
    (`{grouped: true, groups: […]}`). `🎭 Фигуранты` rows (#85) are **not**
    excluded — they surface in the flat list as ordinary cards so Kai edits
    the codeword dictionary from the Mini App.
  - `q`: case-insensitive contains over text + key + related; when that
    yields fewer than 3 hits, the same Voyage + Haiku-rerank semantic
    fallback the bot uses (`core.memory._semantic_search_memory`, scoped by
    `user_id`, then re-filtered to the visible set; #6).
  - `_serialize_memory` → `{id, text, cat, related, key, date, is_current}`
    (`date` = `created_at[:10]`, the front decides whether to render it;
    `is_current` drives the reversible-«неактуально» UI; #6).
  - `GET /api/memory/adhd` (`routes/memory.py`) — grouping
    patterns/strategies/triggers/specifics + Sonnet profile.
  - `POST /api/memory` (`routes/writes.py`) — runs the same Message-free
    core as the bot (`core/memory.py:parse_and_store`): Haiku parse
    (category / связь / ключ), `долг_` → `debts` / `цель_` → `goals` table,
    alias canonicalization, then `notify_user(bot="nexus")` (#6). The form's
    `cat` field is ignored — the parser assigns the category.
    Idempotency-guarded (`Idempotency-Key` header → `idempotent()`) for the
    offline write queue (#189 / ADR-0025).
  - `PATCH /api/memory/{id}` (`routes/writes.py`, #6) — `{is_current: bool}`,
    ownership check, `PgMemoryRepo.set_current`. Reversible "неактуально"
    (the row stays; `include_inactive=1` lists it back for reactivation) —
    parity with the bot's `deactivate_memory` / `reactivate`.
  - `DELETE /api/memory/{id}` (`routes/writes.py`, #193) — ownership check
    (404 on missing/foreign, never 403), then a real SQL `DELETE` via
    `PgMemoryRepo.delete` (**hard delete, not archive** — differs from the
    bot's `delete_memory`, which sets `is_archived`). Removing the row also
    removes its `embedding` from semantic search in the same statement.
  - `routes/weather.py` — timezone via `find_by_exact_key`.

### Model routing (from the code, not from memory)
- Haiku `claude-haiku-4-5-20251001` — `_parse_fact` (parsing a fact on
  save) and `core/memory_rag.py:rerank_memory_candidates` (relevance filter
  over the semantic-search candidates, ADR-0021).
- Sonnet `claude-sonnet-4-6` (`config.model_sonnet`) —
  `core/memory.py:_get_adhd_tip` (tip when saving an ADHD fact) and
  `miniapp/backend/routes/memory.py:_generate_adhd_profile` (ADHD profile).
- Voyage `voyage-4-lite` — embedding of facts on write and of the query on
  semantic search (`core/memory_rag.py`, client shared with `core/rag.py`).
- Read/search/deactivate/archive/delete — no LLM (pure SQL), except the
  Haiku reranker on the semantic fallback path above.

## Key decisions and trade-offs (ADR-0005)

1. **Storage: PG, not Notion.** Memory moved to PG (migration
   `j0c1d2e3f4g5`). Cost: a live PG engine is required (obtained from
   `arcana.repos.pg_sessions_repo.get_engine`), and the human-readability of
   the Notion table is lost. The parallel Notion write path that used to
   exist in `nexus/handlers/finance.py:_save_memory_entry` is gone (#145
   closed) — all memory writes go through PG.

2. **`scope` instead of a `Бот` field.** A single `scope` column
   (`global`/`nexus`/`arcana`) replaced the Notion select `Бот`. Why:
   most facts are shared (`global`), and a rare bot-specific fact does not
   require splitting memory across domains/tables. Cost: scope filtering is
   application logic in every read (`scope == X OR scope == global`), not a
   hard split.

3. **Soft-delete instead of deletion.** Two flags `is_current` (currency,
   reversible) and `is_archived` (hiding from results). Why: history is not
   lost, "стало неактуальным" can be brought back. Cost: rows accumulate,
   every read carries an activity filter; there is no real space reclamation.

4. **facts/observations split — NOT implemented (divergence with ADR-0005).**
   ADR-0005 (Decision) prescribes TWO tables: `facts` (exact
   key→value) and `observations` (free text + category + semantics).
   In reality a SINGLE table `memories` was created with both sets of fields
   (`key_name` AND `fact_text`/`category`) — exactly the
   "unified memory table" that the ADR MARKED as rejected in the Alternatives
   section. There are NO `facts`/`observations` tables in the code/migrations.
   Trade-off as built: simpler (one table, one repository), but two access
   patterns (exact key vs contains-search) are mixed in one place — exactly
   the downside the ADR wanted to avoid. The degenerate artifact of this
   decision was the never-populated `value_text` column, dropped in #146.

5. **Semantic layer: `embedding` column on `memories`, not a mirror table
   (ADR-0020).** `arcana_triplets` (ADR-0006) needed a separate table
   because triplets are a derived read-model over `sessions`; a memory row
   is already the atomic fact-level unit, so a column keeps embedding and
   fact always in sync through the same `upsert`/`update_fields` write
   path instead of risking a second table drifting out of step. Cost: two
   pgvector consumers now share one Voyage free-tier budget (3 RPM),
   mitigated by the ILIKE-first hybrid search strategy (see Read above)
   rather than querying Voyage on every search.

---

## MCP read access (ADR-0048)

`POST /api/mcp/memory/search` (token `MCP_MEMORY_READ_TOKEN`, bearer only, query in the body) reads memory through
`core.memory_search.answer(do_rerank=False, topics=scope)`. `scope.sql()` is appended to every query of the module
(FTS, vector, direct person/cat, word-in-facts) before the top-k cut; callers that pass no `topics` are unchanged.

The token uses `TrustedScope` (the owner's own agent): every category, money and health included, no word filters. Closed: service
keys (`TRUSTED_SERVICE_PREFIXES`) and data of other Arcana clients (`CLIENT_DATA_SQL`: a row that is practice AND is about a client
who is not the owner; her own practice and the self client are open). What cannot be told apart from the text is listed in ADR-0048.
`TopicScope` (a narrow list of topics with vocabulary rules on health, practice and "whose fact") stays in the code for future
agents and is bound to no token.

**Contract, version 2 (#467).** Version 1 was `query` only; it still works the same, and a question that names no subject and no
topic goes to the hybrid search as before.

`POST /api/mcp/memory/search` body (extra fields are refused; at least one of `query`, `about`, `topic`):

| Field | Meaning |
|---|---|
| `query` | the question, up to 300 characters |
| `about` | `я` (default) or the name of a person or a cat; homonyms come as separate blocks |
| `topic` | a topic code of `memory_topics` (`food`, `health`, `communication`, …); for a person `person`, `food`, `health`, `work`, `home`; for a cat `cat_care`, `cat_health`, … |
| `section` | a section code of that topic; reads exactly that section |

An unknown topic, a topic that does not belong to the subject, or an unknown section is `422` with `{code, message, allowed}`. A
section without a topic is `422` for the owner. A name nobody has gives `200` with no blocks. `about` = the owner without `topic`
falls back to `query`.

Answer: `{note, owner, blocks, also_found?}` (`also_found` — a list of facts in the shape below, present only when it is not empty): a fixed note, `owner` = `{city, utc_offset, timezone, local_time}` from `core.location.get_whereabouts`,
and blocks by subject: `{about, facts, truncated?}`; a fact is `{id, text, category, date, topic, section, section_name}` (the three
last are null for a fact with no section). The hybrid answer has at most 10 facts; a shelf has no count limit, only the ceiling. No
LLM call and no embedding on the shelf path; no query or fact text in logs.

`POST /api/mcp/memory/bootstrap` (same gate, daily limit and note; no body) is the first call of an agent about the owner. Read only,
no model, no vector: `{note, owner, who, communication, restrictions, work_now, map}`.

The selection rule is one: the **section** decides what the call offers (`about.who`, «Общение», the allergy and prohibition
sections, `work.current`), and the **mark of the fact** decides what it never offers unasked: `memories.offer_unasked = false`
(default true). A marked fact stays in its section and a direct question finds it; the call skips it. No word list and no fact
id lives in the code; `scripts/memory_bootstrap_mark.py` files facts and sets the mark (dry run, `--apply`, `--undo` by a manifest).

- `who` — `{name, pronouns, city, facts}`: the name of the owner card, the pronouns, the city of `user_settings`, and up to five
  facts of the section `about.who` («кто она, коротко»; documents and former names do not belong there);
- `communication` — the topic «Общение» in full, by section;
- `restrictions` — food allergies, «не ест», allergies outside food, by section;
- `work_now` — «Работа → где и кем сейчас» (facts with the mark off are skipped);
- `map` — topics with sections and the number of visible facts; people and cats with a role and a number. Only numbers and names of the
  lookup. Intimate facts, traumas and details of health are not in the answer: only a direct question returns them.

## MCP write access (ADR-0049)

`POST /api/mcp/memory/remember` and `POST /api/mcp/memory/undo` (token `MCP_MEMORY_WRITE_TOKEN`, bearer only, body only, no LLM call).
`remember` takes `fact` (1..300 characters, one line, no `<` `>`), `about` ("я", a person or a cat), optional `person_id`/`cat_id` (to choose
between namesakes; accepted only among the matches of `about`) and optional `category`. Every category is writable
(`TrustedScope.match_category`); another client's practice data is refused with `client_data`, an unknown category with
`closed_topic`. Owner card: saved at once, except a health/ADHD fact that names somebody else (`names_others_health`, the read filter's criterion) → `pending`. Another person: exactly one match is saved at once, except a health/ADHD fact, which gets `review_status = 'pending'`; namesakes and an unknown name write
nothing (no card is created). A cat: one
match, `cat_id`, block `unsorted`. The key is built by code (`person_<id>_<type>_<hash8>`, `cat_fact_key`), so a repeat updates the row;
`source = 'mcp'`. Every write is one transaction with a row of the journal `mcp_memory_writes` (`op` created/updated, `fact_after`, `prev`
snapshot of an update); `undo` takes its `undo_id` (not the memory id), works for the owner's own rows younger than seven days, archives a
new fact or restores an updated one, refuses with `changed_since` if the text was edited since, and a second undo changes nothing. The
chat message "🧠 Claude запомнил: …" carries the "Отменить" button, which calls the same `core.mcp_memory.undo_write`. The log group gets
the type and the id only. A written fact never changes the budget (`core/budget.py` skips `person_` / `cat_` keys). Daily limits: 50 writes and 50 undos. See ADR-0049.

## MCP observations (ADR-0050)

`POST /api/mcp/memory/propose` (the same token and gate as `remember`) takes `fact`, optional `about` (only the owner's own words are
accepted; any other name is refused with `others_not_allowed`) and optional `category`; no `person_id` / `cat_id`. The same field checks,
topics and key as `remember`, and the row is always
`review_status = 'pending'`, `source = 'mcp_observation'`, with no journal row. If the key already exists (not archived), nothing is written:
`already_rejected`, `already_pending` or `already_known` (HTTP 409); a reworded fact has another key and is not caught. The owner gets
"🔎 Claude заметил: … Верно?" with «Да» / «Нет»; `core.mcp_memory.decide_observation` is one conditional update (`pending` → `confirmed` or
`rejected`, only for `source = 'mcp_observation'`), a later press changes nothing, and a confirmed fact is indexed then. Search reads
`confirmed` only, so `pending` and `rejected` are invisible to it. Limit: 10 proposals per day, separate from `remember`. See ADR-0050.

## Import of exported facts (ADR-0053)

`scripts/import_claude_memory.py` (dry run by default) reads a JSON list of facts exported from another assistant. `core/memory_import.py`
finds the subject by code (owner card, person, cat; zero or several matches → a question, nothing written; the quote outweighs
the `about` of the file, see `core/name_mentions.py`), skips exact duplicates,
reports facts close in meaning (cosine ≥ the threshold of `core/self_dedup.py`; earlier imports are compared too) and writes the rest with a
`source` that names the import (`SOURCES` in `core/memory_import.py`, chosen by the prefix of `sources`),
`review_status = 'pending'`, `source_quote`, `import_sources` (source projects, NULL for every other row) and a code-built key.
Review: `GET /api/memory/import/groups`, `GET /api/memory/import/facts`, `POST /api/memory/import/review` (approve / reject a list or a
whole group; `reset` of given ids is the undo); the screen is `miniapp/frontend/src/people/ImportReview.jsx`, where all chats of
a ChatGPT export are one project group. See ADR-0053.

`scripts/check_fact_subjects.py` (dry run by default) compares the quote of every pending imported fact with the card it
stands on; `--apply` moves the clear cases, which stay pending.

Facts extracted from chat exports pass `core/import_filters.py` before the import (what is never taken is defined there).
`--collapse-to PATH` first merges facts of one file that say the same about the same subject.

Reserved categories and keys (`core/memory_reserved.py`: `RESERVED_CATEGORIES`, `RESERVED_KEY_PREFIXES`; the zone and the city, the budget
plan, debts, goals and the code-word dictionary have their own tables, #421) are never stored as a live Memory row. The bot parser sends such
a phrase to its table; the import and the MCP write routes store the ordinary category from `ORDINARY_FOR` instead (a fact the model filed under
«Цели», «Доход» or «Фигуранты» is not lost); the import report counts them. The database trigger `memories_reserved_guard` (migration
`e2a4c6b8d0f3`) refuses a live row with a reserved key or category on any path (an insert, an update of the key or category, an un-archive);
archived rows keep their old keys as history. The same list closes these keys to the agents' reads (`core/memory_mcp_scope.py`) and to the
Mini App list. `scripts/import_all.py` restores an archive as it was and changes no category.

## Cleanup proposals (ADR-0054)

`scripts/memory_cleanup.py` groups pending facts of one subject by stored embeddings (code) and asks the model (role `parse`)
for one summary per group; similar but different groups share a card (`card_id`) and are not merged. Thresholds and the checks
on the model's answer are constants and code in `core/memory_cleanup.py`. `--apply` stores, only where there is something to decide, rows of `memory_cleanup_groups`
(migrations `f6b8c0d2e4a6`, `a7c9e1f3b5d7`, `b8d0f2a4c6e8`), which change no fact, and writes `memories.cleanup_mark`
(`MARK_SQL`: the state of text, category and subject) for every fact that got an answer. A fact whose state equals its mark
is not sent to the model again.
`GET /api/memory/import/cleanup` lists the live proposals (all sources still pending); `POST /api/memory/import/cleanup/{id}`
takes `accept` (optional `text`, `person_id`; a proposal marked `to_self` moves to the owner card), `reject` (the proposal
only: the facts stay as they are and return to the per-fact groups), `reject_facts` (rejects the sources) or `undo`. Accepting writes a confirmed fact with
`source = 'memory_cleanup'` and hides the sources with `merged_into`. Facts on a live card are left out of the per-fact groups.

## Consolidation of old facts (ADR-0058 §12, #424)

`scripts/memory_consolidate.py` has three separate steps: the estimate (default: exact input tokens from
`count_tokens`, no generation, nothing written), `--run` (calls the model, writes the raw answers and a before/after
report to files of mode 600) and `--apply` (cards from those files, no model). `--pilot` limits the first two to three
chunks, `--same-as` takes the facts of an earlier run again. A chunk is one card of a person or a cat (a big card is
split by theme), or a topic of the owner (the size limit is a constant in `core/memory_consolidate.py`).

The model only groups record numbers, names a section and marks a group whose value changed. Code builds every text:
a marked group is ordered by date (the latest is current, the rest chain into history); otherwise the record that says
all the others say, else a list when all share one predicate, else the model's wording if it adds and loses no
meaningful word (lemmas, `core/memory_words.py`, pymorphy3), else the records joined by «;». The period of a feeling or a
status is written by code from the source dates. A fact about a person found among the owner's facts moves to that
person's card; one about the owner that concerns a person keeps «о ком». In a namesake pair a kin word next to the name
means the relative (`core/name_mentions.py`).

A section with one current value (`single_current`) is not merged by date alone. In the same model call of step 2 every fact
of such a block is sorted as a **status** of the section, a **correction** of a status («не был родственником»), an **event** or
**other**. Only statuses make the history: the latest by date is current, the older ones go to «раньше». A correction is written
after the status it corrects and never replaces it (the model names it, and code also reads a denial pattern); an event moves
to «наша история» of the person; another fact moves to the section the model names (several things true at once, such as a
place of living and property, are never a history). A fact the model did not sort stays where it is, alone. The date used for
the order and for a period is the date written in the text (`core/memory_dates.py`), else the date of the source message; for
a live record (the bot, MCP, the Mini App: `auto`, `manual`, `mcp`) the day it was written is the day the owner said it, so it
always has a date. An import has none of its own, and the day it was imported is never a date of the fact. Exactly one value of
the section is current: the latest by date, and at the same date the owner's own words win. When the latest cannot be told from
another candidate (an import with no date, or the same date from the same kind of source) the card is a question «что сейчас?»
with those candidates as options; the values that are certainly older are history whatever is picked. «Быт → с кем живу» is not
such a section: it is a set (one fact for each, repeats merged). A fact of a practice client (a debt, a payment, a
barter for a work, «клиентка практики») is never merged in the core: it is a card «в Arcana» (domain pending, ADR-0059) that
keeps the fact as it is when accepted.

A fact that is only placed in a section and is still pending is listed on the review screen by subject → section («По разделу»);
«Принять раздел» confirms exactly those facts, and the undo of the review puts them back to pending.

Facts of a domain with its own app (ADR-0059) are never merged: filed one by one, or proposed to the Atelier (profile,
care thing, routine). A description of the owner's own app is proposed for rejection.

Cards are rows of `memory_cleanup_groups` with `kind = 'consolidate'` and a `payload` (migration `a2c4e6f8b0d1`). A card
is shown only while its sources are unchanged since the model saw them. Accepting makes the result facts confirmed,
archives the sources under them, chains older values through `replaces_id`; undo restores every source row and removes
what was created, in the Atelier too. A new fact is then compared with Memory by the write path and a repeat is asked
about in the bot, never merged silently.

Step 1 of the consolidation, the section of every fact, is `scripts/memory_place.py` (`core/memory_place.py`): it
compares the sections of saved answers of earlier runs (free), shows where they disagree, and places with the model
(batches of up to 40 facts of one subject) only the facts of the chosen scope. Nothing is written to Memory.
The prompt lists every section with a one-line definition and an invented example (`core/memory_place_guide.py`)
and states the borders where sections are confused; the answer is compared with the facts earlier runs agreed on.
A section that is not in the reference, or is not a section of Memory (`drop.*`, `atelier.*`), is not a placement: the fact
is held for the owner's check, as is a fact placed under «feelings about a person» whose subject is the person himself.
The model of the placement is chosen by the script (`--model`; a one-off cleanup may use Sonnet, the bots stay on Haiku).
A compound fact (several thoughts that belong to different sections) is cut by the same call: `parts`, each placed like a
fact. Code checks the cut by words: no part has a meaningful lemma the fact does not have, and every lemma of the fact is in
some part (names of the subject and of the owner may come or go). A cut that fails the check leaves the fact whole, under
the section the model gave it for the whole, and is reported. On «go apply» the parts become new facts with the date and
the source of the original, and the original is archived with a link to them; until then nothing is written, and a cut fact
is left out of steps 2 and 3.
A part is a whole sentence with a subject (a noun or a pronoun in the nominative: a name, «Кай», он, она); the subject and the
name may be repeated in every part, a stump without a subject refuses the cut. A person's card has the sections «наша история»
(dated events between the owner and the person) and «характер и привычки» next to «кто это», which holds one current value.
`scripts/memory_place.py --reparse` reads the saved answers of the model again with the current rules (free) and `--redo`
asks again only for the facts placed in «общее» or held for check.

Applying (`scripts/memory_merge.py --cards` counts, `--apply` writes, only on the owner's «go apply» and after a dump of
`memories`). A fact that keeps its text and subject and only gets a section is **not a card**: all of them are applied as one
batch (`memory_placement_batches`, `core/repos/pg_memory_placement_repo.py`). The batch never touches the text or the review
status; a fact changed since the model read it, archived, or already in that section is left alone and counted. One row keeps
the section each fact had, and `--undo-batch ID` puts them all back (a fact whose section was moved by hand since then stays).
Every other result is a review card in the existing cleanup screen, with undo: a merge or a history is a card with the older values; a fact cut into parts is one card (`action` «split») whose
`parts` become new facts on accepting: each keeps the date, the quote and the project sources of the original and gets its
own section (and its own card when it is about the person himself or is the owner's feeling), the original is archived and
linked to the first part, and undo deletes the parts and restores the original. Notes about the analysis document are cards
that reject the fact (`drop`).

The final consolidation of facts already accepted (one thought = one fact) is not a set of cards either: it is one private plan
applied as one batch (`scripts/memory_final.py`, `core/repos/pg_memory_final_repo.py`; dry run by default, `--apply` only on the
owner's «go apply» and after a full dump, `--undo-batch ID`). The plan lists, for each group, the source facts and the facts they
become (a section, a person, «о ком», a category, history or current). Every source is compared with the state recorded in the plan
inside the transaction; one changed source stops the whole batch with nothing written. A new fact gets the newest date, the quote,
the project sources and the summed mentions of its sources; a source is archived and linked (`merged_into`), a dropped fact is
rejected, a history fact is not current and starts on the date of its source. The batch is a row of `memory_placement_batches`
whose `items` is a dict (`before`, `after`, `created`): undo restores every touched column of every source, deletes the created
facts, and stops naming the ids if a touched row changed after the batch. New facts are embedded after the commit; a failed
embedding leaves the vector empty (filled in later as everywhere).

Steps 2 and 3 are `scripts/memory_merge.py` (`core/memory_merge.py`). Step 2: inside one section of one subject the model
only names the facts that repeat each other or are items of one list, and code builds the text (one fact covers the rest →
a list → the model's wording if it passes the word check → the sources joined with «; »). Step 3: in a `single_current`
section code orders the facts by date, the latest is current, the older go to its history. Neither step writes to Memory.

## Repeated statements (ADR-0056)

The unit of a repeat is a statement: a fact cut on sentences and «;» (a compound one by the model, only when nothing is
added or lost).

- **A run** (`scripts/memory_dedup.py`, dry run by default) clusters the statements of one subject and names topics; the
  saved plan becomes open proposals with `--apply`. Accepting a cluster keeps the statement in one fact, takes it out of
  the others and hides an emptied fact (`merged_into`); statuses do not change; undo restores the text.
  `memory_statements` keeps the cut text of each fact (`original`, `base_text`, `removed_by`); `memory_clusters` keeps the
  proposals (`open` / `accepted` / `rejected`).
- **A new write** (bot, MCP, import; `core/memory_repeats.check`): the same thought in another row → no new row, the old
  one gets `mention_count` and `last_mention_date` (and is confirmed when the owner said it); close but not the same →
  written with `similar_to`. The same row (same key) is updated as before. Budget and dictionary rows are not checked.

## Access, status and marks (ADR-0058 §2, §4; #423)

### Who reads what, and the lock (`memories.locked`)

The reader's key decides; a fact has only the owner's lock for exceptions (`locked`, boolean, default false; nothing to transfer).

| Reader | Sees | The lock |
|---|---|---|
| the owner (Mini App) | everything of hers | no effect |
| her own agent (trusted token of kai-mcp, `TrustedScope`) | everything about her; service keys and the data of other clients of the practice are closed | no effect |
| the cat sitter (`cat_blocks.sitter_sql`, used by `pg_cats_repo` and `sitter_search`) | cat facts of the blocks profile, care, relations; health only «critical» | locked facts are not read |
| a foreign agent (`TopicScope.foreign(opened)`) | nothing by default; the topics opened on its token, by the topic rules | locked facts are not read |

- **The sitter's rule is live.** A cat fact whose block changes (health → care) is open to the sitter at once, and closed at once when it goes back; nothing is stored.
- **No foreign agent exists today.** No token and no screen; the rule is in the code and under tests. `TopicScope.from_setting("")` still means the whole built-in list
  (used by the tests of the topic filters); a foreign agent is built with `foreign`, where empty means nothing.
- **Only the owner's hand sets the lock:** `GET` / `PATCH /api/memory/{id}/marks` `{locked?, offer_unasked?}` (only what is given changes; another owner's fact is a 404).
  No write path, import, model or script sets it, and a test lists the files allowed to touch the column. The control on the fact card is not built.
- **A merge keeps it.** When a result is made of several facts (an accepted «merge» proposal, a cleanup summary, a consolidation card, the final plan), the lock of any
  source is on the result; undoing the merge returns it as it was, except a lock the owner changed by hand since.
- **A replacement keeps it too.** A fact whose `replaces_id` points at a locked fact is locked as well (`pg_memory_proposals_repo.inherit_lock`), on every path that makes
  the link: the write path (`settle`), an import, an acceptance in «На решении» (`retire_replaced`), a cleanup summary, a consolidation card, the final plan. It is locked
  while it waits, too. `memories.locked_from` records whose lock it is (NULL: nothing recorded; the id of the replaced fact: inherited; 0: the owner's hand decided).
  Taking the replacement back (a «replace» proposal undone or kept apart, an MCP write undone, a consolidation undone, a fact said again) releases the inherited lock
  (`release_lock`); an undo that only returns a fact to «waiting» keeps the link and the lock. A lock the owner set or cleared by hand is never released and never
  inherited over again.

### Status (`memory_statuses`, `memories.status_id`) and the current-facts fragment

`status_id` is `archived` when `is_archived`, else the `review_status` (`pending`, `confirmed`, `rejected`). A trigger keeps it in step on every insert and every change of
those two columns; the move fills the old rows. `core/memory_current.current_sql` is the one definition of «current»: confirmed, not archived, `is_current`, not erased, `valid_to` empty or in the
future, and no confirmed fact replaces it (ADR-0058 §2). It is a SQL fragment, not a view (a view over `memories` would block the `DROP COLUMN` of step 7).
The readers keep their own filters until step 7; a test pins the fragment to the rule.

### The mark «offered only to a direct question» at write (`core/memory_marks.py`)

`memory_write.settle` sets `offer_unasked = false` on a new fact that carries a sum of money (a number with a currency word or sign, one regexp) or sits in an
intimate section (`INTIMATE_TOPICS`, `INTIMATE_SECTIONS`). It only ever sets false: a mark set by hand is never turned back. No model is called.

### The move (`scripts/memory_status_move.py`)

Dry run by default (counts only), `--apply` (after the owner's «go apply» and a dump), `--undo` by manifest. It writes `status_id` only into rows that have none and, after
`--apply`, compares the status of every fact with its flags («совпало / не совпало»). Old columns are not touched; the lock has no data to move.

## Sources of a fact and the inbox «На решении» (ADR-0058 §5, §6; #422)

### Sources (`fact_sources`)

One fact has any number of sources. A row: `fact_id`, `user_id`, `platform`, `chat_id`, `message_date`, `quote`, `quote_author`,
`import_batch` (the project of an import), `created_at`; deleting a fact deletes its sources.

- The write path adds a source row **next to** the old columns (`source_quote`, `source_chat_id`, `source_message_date`, `source_author`,
  `source_platform`, `import_sources`): a dual write. The old columns are not dropped and the readers of them are not switched yet;
  `mention_count` and the first / last mention still come from the old columns.
- A summary fact made from several facts (cleanup, consolidation, final batch) gets the sources of all of them (`copy_in`).
- `scripts/fact_sources_move.py` fills the table for existing facts: dry run by default, `--apply`, `--undo` by manifest, `verify` prints
  only «совпало / не совпало». It never touches the old columns and never prints a text.

### Cards (`memory_proposals`)

Everything that waits for the owner is one row of `memory_proposals`: `kind`, `status` (`pending` / `accepted` / `rejected` / `undone`),
`payload` (ids and numbers, never a fact text), `fact_ids` (every fact the card is about, GIN-indexed), `ref` (unique per owner, set on the
cards that mirror an item of an older mechanism).

| kind | item it stands for | `ref` | made by |
|---|---|---|---|
| `import` | an imported fact on review | `fact:<id>` | import write |
| `cleanup` | a cleanup / consolidation card | `cleanup:<group id>` | cleanup run |
| `inference` | an agent's guess (`source = mcp_observation`) | `fact:<id>` | `propose_fact` |
| `similar` | a pending fact marked «looks like fact N» (`similar_to`) | `fact:<id>` | the write path (`settle`) |
| `extracted` | a pending fact the bot took out of a dialogue (no import source, no agent source, no link to another fact, not on a cleanup card) | `fact:<id>` | the reconcile after the write |
| `repeat` | a cluster of repeated statements that can still be applied | `cluster:<id>` | repeats run |
| `merge`, `replace`, `detail` | the cards of the write path | none | the write path |

The mirrored kinds follow their item: `core/repos/pg_memory_inbox_repo.reconcile(user_id)` makes a pending card for every open item, closes
the card of an item decided elsewhere (`accepted` / `rejected` / `undone`) and reopens a card whose item is open again. The writers call it
after their transaction (`sync`); reading the list calls it too, so a missed call heals itself. Something already decided never gets a card.
`scripts/memory_inbox_move.py` does the same once for the existing items: dry run by default, `--apply`, `--undo` (deletes only the cards the
last move created, by manifest), and after `--apply` it compares the number of open cards of each kind with the open items counted from the
old state («совпало / не совпало»).

An open cluster of repeats whose facts are already archived or merged (#424) cannot be applied and gets no card; a card it had is closed.
The dry run of `scripts/memory_inbox_move.py` counts those clusters apart. The `decided` list holds the mirrored kinds and the `merge` cards.

A replacement that is accepted sends the replaced fact to history (`is_current = false`); taking the acceptance back brings it again, unless
another accepted replacement of the same fact still holds it (`retire_replaced` / `revive_replaced`).

### API (no screen yet)

- `GET /api/memory/inbox?kind=&status=pending|decided&limit=&offset=` → `{counts: {total, by_kind}, cards: [...]}`; `decided` lists the newest decided
  cards so that an undo can reach them.
- `GET /api/memory/inbox/count` → `{total, by_kind}`.
- `POST /api/memory/inbox/{id}` `{action, text?, person_id?, choice?}`; `action` is one of what the card lists in `actions`. Refusals: 404 no such
  card, 409 already decided / changed since / outdated, 422 an action the kind does not offer.

### Kinds of a card: what it shows, what the buttons do

A card always shows: the kind, the age, the fact text with its subject (a person, a cat, «я») and category, and where it came from — the quote,
the day and the project(s) from `fact_sources` (the old columns while a fact has no rows there).

| kind | shows | buttons while it waits | after it was decided |
|---|---|---|---|
| `import` | the fact, the quote, the day, the project(s) of the import; the older fact it resembles if there is one | **Accept** (confirm), **Reject** | **Undo** (back to waiting; what the acceptance sent to history comes back) |
| `inference` | the fact an agent guessed, who it is about, the older fact it replaces if any | **Accept** (confirm), **Reject** | none |
| `similar` | the new fact next to the older one it looks like | **Accept** («a different thing»: confirm, the link is dropped), **Reject** | **Undo** (the link is restored, waiting again) |
| `cleanup` | the proposed summary, the facts it would replace (each with its quote and day), the subject, the facts a value changed from (history) | **Accept** (optionally with an edited text, another card via `person_id`, the current value via `choice`), **Reject** (the card only), **Reject the facts** (the facts too) | **Undo** (the facts come back, the summary goes) |
| `extracted` | the fact the bot took out of a dialogue, who it is about, the quote and the day, the older fact it replaces if any | **Accept** (confirm), **Reject** | **Undo** (back to waiting; what the acceptance sent to history comes back) |
| `repeat` | the topic, the wording kept, the facts that lose the statement | **Accept**, **Reject** | **Undo** (the statements return to their facts) |
| `merge` | the old fact, the new one, the merged text | **Merge**, **Keep apart** | **Undo** after a merge only; a pair kept apart is listed, with no button |

Rules for the screen (to discuss before it is built): one list, newest or oldest first, a filter by kind and a counter per kind; a card is
decided in place and the counter drops at once; a decided card stays reachable for an undo (the `decided` list); the buttons of a kind come
from the `actions` of the card, not from the client.

## The old columns until they are dropped (ADR-0058 §7, #425)

The old columns of `memories` stay until the last step, and the new ones (`status_id`, `subject_id`, `related_subject_id`, `fact_sources`)
are kept in step with them. Two tools watch this, read only, no model:

- **The guard** (`tests/test_memory_legacy_columns_guard.py`, counter `scripts/memory_legacy_columns.py`): the number of places that touch an
  old column, per file and per column, is pinned in `tests/memory_legacy_columns_baseline.json`: `memories.c.<col>`, `memories.<col>`, a column in an
  SQL statement on `memories` (its `SELECT` list too), an attribute `.<col>`, a keyword (`is_archived=True`) and a name as a quoted literal anywhere (`["category"]`, `getattr(m, "review_status", None)`, a tuple of names). Not seen: a
  column named by a variable, `SELECT *`, a statement built from pieces (a column list kept in a constant, such as `_FACT_COLS`, or a fragment
  glued with `%s`). The two rule fragments `core.cat_blocks.sitter_sql` and `core.memory_current.current_sql` read old columns and are not counted:
  they are changed at the drop. A new place fails the test and names what
  to read instead (`status_id` / `current_sql`, `subject_id`, `section_id`, `fact_sources`, `memory_proposals`). `key_name` and `related_to`
  are not counted (what replaces them is not decided). The flags and marks no other table has (`review_status`, `is_current`, `is_archived`, `cat_block`, `merged_into`, `similar_to`, `cleanup_mark`, the mention and import columns) count in every file; the generic names (`category`, `scope`, `person_id`, `cat_id`, `source_*`) only in a file that mentions memory (the text `memor`: an import, a name). The baseline is lowered with
  `python -m scripts.memory_legacy_columns --write` when a place goes away; a rise needs a reason in the PR.
- **The reconciliation** (`python -m scripts.memory_reconcile`, run in the bot container): status against the flags, subject against
  `person_id` / `cat_id` / `related_person_id`, the first source row against the source columns, and an erased fact (empty text) that still has a
  source row (must be 0: the erase deletes the sources with the text, `scripts/erased_sources_clean.py` clears the older ones, #481); numbers and «совпало / не совпало», no
  text and no id; exit code 1 when a check does not match. Lines «инфо» (the new definition of a current fact against the old flags) are
  numbers to read, not failures.

## Verify against code

- `scripts/memory_legacy_columns.py`, `scripts/memory_reconcile.py`, `scripts/erased_sources_clean.py`, `tests/test_erase_fact_sources.py`, `tests/test_memory_legacy_columns_guard.py`, `tests/test_memory_reconcile.py`,
  `tests/memory_legacy_columns_baseline.json` — the guard and the reconciliation of the old columns (#425)
- `alembic/versions/c6e8a0b2d4f7_memory_statuses_lock.py`, `core/memory_marks.py`, `core/memory_current.py`, `core/cat_blocks.py` (`sitter_sql`), `core/memory_mcp_scope.py`
  (`TopicScope.foreign`), `core/repos/pg_memory_marks_repo.py`, `miniapp/backend/routes/memory_marks.py`, `scripts/memory_status_move.py`, `tests/test_memory_lock.py` — status,
  the lock, marks (#423)
- `alembic/versions/b5d7f9a1c3e6_proposal_kind_extracted.py` — the card kind `extracted` (#422)
- `alembic/versions/a4c6e8b0d2f5_fact_sources_proposal_refs.py`, `core/repos/fact_sources_table.py`, `core/repos/pg_fact_sources_repo.py`,
  `scripts/fact_sources_move.py`, `tests/test_fact_sources.py` — sources of a fact (#422)
- `core/repos/pg_memory_inbox_repo.py`, `core/memory_inbox.py`, `miniapp/backend/routes/memory_inbox.py`, `scripts/memory_inbox_move.py`,
  `tests/test_memory_inbox.py`, `tests/test_memory_replace_accept.py`, `tests/test_memory_insert_guard.py` — the inbox «На решении» (#422)
- `core/repos/pg_memory_final_repo.py`, `scripts/memory_final.py`, `tests/test_memory_final.py` — the final consolidation batch (#424)
- `alembic/versions/f1b3d5e7a9c2_memory_subjects.py`, `core/repos/pg_subjects_repo.py`, `core/memory_routing.py`,
  `core/memory_route_ui.py`, `scripts/memory_subjects_backfill.py`, `tests/test_memory_subjects_table.py` — subjects (#420)
- `core/memory_repeats.py`, `core/memory_dedup.py`, `core/repos/pg_memory_repeats_repo.py`, `scripts/memory_dedup.py`,
  `miniapp/backend/routes/memory_repeats.py`, `miniapp/frontend/src/people/RepeatCards.jsx`,
  `tests/test_memory_repeats.py` — repeated statements (#393)
- `core/obraz_memory.py`, `core/memory.py` (`parse_and_store`), `tests/test_obraz_memory_routing.py` — appearance of the owner goes to the atelier (#352)
- `core/import_filters.py`, `tests/test_import_filters.py` — what is not taken from a chat export (#389)
- `core/memory_cleanup.py`, `core/repos/pg_memory_cleanup_repo.py`, `scripts/memory_cleanup.py`,
  `miniapp/frontend/src/people/CleanupCards.jsx`, `tests/test_memory_cleanup.py` — cleanup proposals (#392)
- `core/memory_consolidate.py`, `core/memory_words.py`, `core/repos/pg_memory_consolidate_repo.py`, `scripts/memory_consolidate.py`,
  `tests/test_memory_consolidate.py`, `core/memory_place.py`, `scripts/memory_place.py`, `tests/test_memory_place.py` — consolidation of old facts (#424)

- `core/memory_shelf.py`, `core/memory_bootstrap.py`, `core/query_parse.py` (`detect_topic`), `core/memory_search.py` (`_shelf_result`),
  `tests/test_memory_shelf.py` — reading by shelves and bootstrap (#467)
- `core/memory_mcp_scope.py`, `miniapp/backend/mcp_memory_auth.py`, `miniapp/backend/routes/mcp_memory.py` — MCP read access (#379)
- `tests/test_mcp_memory_search.py` — topic filter, token, logs (#379)
- `tests/test_mcp_memory_trusted.py`, `core/location.py` (`get_whereabouts`) — trusted profile, client data, `owner` (#388)
- `core/mcp_memory.py`, `core/repos/pg_mcp_memory_repo.py`, `miniapp/backend/mcp_memory_write_auth.py`,
  `miniapp/backend/routes/mcp_memory_write.py`, `nexus/handlers/memory.py` (`cb_mcp_mem_undo`),
  `alembic/versions/f2b4c6d8e0a1_mcp_memory_writes.py` — MCP write access and undo (#380)
- `tests/test_mcp_memory_write.py` — write rules, undo, button, token, logs (#380)
- `core/mcp_memory.py` (`propose`, `decide_observation`), `core/repos/pg_mcp_memory_repo.py` (`propose_fact`, `decide_observation`),
  `miniapp/backend/routes/mcp_memory_write.py` (`/mcp/memory/propose`), `nexus/handlers/memory.py` (`cb_mcp_obs`) — observations (#384)
- `tests/test_mcp_memory_propose.py` — observation rules, buttons, repeat, limit, logs (#384)
- `core/memory_import.py`, `scripts/import_claude_memory.py`, `core/repos/pg_memory_import_repo.py`, `miniapp/backend/routes/memory_import.py`,
  `alembic/versions/e5a7b9c1d3f4_memories_import_sources.py`, `tests/test_memory_import.py` — import and its review (#389)
- `alembic/versions/j0c1d2e3f4g5_core_memories_pg.py` — table migration
- `alembic/versions/bc23de45f012_drop_memories_value_text.py` — `value_text` dropped (#146)
- `alembic/versions/cd34ef56a1b2_drop_dead_notion_id_columns.py` — `notion_id` dropped (#149)
- `alembic/versions/df56a1b2c3d4_rename_user_notion_id_to_user_id.py` — user_notion_id → user_id (#144)
- `alembic/versions/y5z6a7b8c9d0_memories_embedding_pgvector.py` —
  `embedding` column + hnsw index migration
- `core/repos/memories_table.py` — SQLAlchemy Core definition of `memories`
  (no `embedding` — see Schema above)
- `core/repos/pg_memory_repo.py` — `Memory` dataclass + sync SQL + async API
  (`add`/`upsert`/`update_fields` + `_spawn_index`/`_index_embedding_safe`)
- `core/repos/memory_repo.py` — seam repository, singleton `_repo`
- `core/memory.py` — save/search/deactivate/delete/recall/context,
  `_parse_fact` (Haiku), `_get_adhd_tip` (Sonnet), `CATEGORIES`,
  `_semantic_search_memory`, `get_figurant_facts` / `figurant_prompt_block` /
  `get_figurant_dictionary` (#85), `extract_context_keywords`
- `arcana/handlers/sessions.py` — `handle_add_session` / `_handle_multi_session`
  consume the `🎭 Фигуранты` dictionary (#85)
- `core/memory_rag.py` — `index_memory`/`index_memories_batch`/
  `search_memory_semantic` + `rerank_memory_candidates` (Voyage + pgvector
  + Haiku rerank, reuses `core/rag.py`'s client)
- `core/reply_update.py` — `page_type="memory"` parse/apply
- `nexus/handlers/reply_update.py`, `arcana/handlers/reply_update.py` —
  reply dispatch, `_move_memory_to_notes` (Nexus only)
- `scripts/migrate_memory_embeddings.py` — embedding backfill (dry-run default)
- `core/budget_lines.py` — the budget plan reads and writes the `budget_lines` table (#421); Memory holds no plan row
- `core/memory_reserved.py`, `alembic/versions/e2a4c6b8d0f3_memories_reserved_guard.py`, `tests/test_memory_reserved_guard.py` — what Memory never holds (#421)
- `core/memory.py` — `_parse_debt_from_fact` / `_parse_goal_from_fact` (write-time diversion in `parse_and_store`)
- `core/repos/pg_debts_repo.py` / `core/repos/pg_goals_repo.py` — `долг_`/`цель_` targets (#6/#205)
- `core/ru_morph.py` — `strip_case_ending` (case-ending stemmer, `_normalize_word`, #136)
- `alembic/versions/e067a1b2c3d4_core_identity_user_id_owner_merge.py` — shared owner key (#202)
- `core/repos/identity_table.py`, `core/repos/pg_identity_repo.py` — `core_identity.user_id`
- `core/location.py` — sole location writer (`set_user_location`, ADR-0016)
- `core/shared_handlers.py`, `nexus/handlers/tasks.py` — `find_by_exact_key("tz_…")`
- `nexus/handlers/finance.py` — `find_by_exact_key("budget_payday")`,
  `_save_memory_entry` (PG upsert)
- `nexus/handlers/memory.py`, `arcana/handlers/memory.py` — memory handlers
- `arcana/handlers/sessions.py`, `clients.py`, `rituals.py` —
  `get_memories_for_context`
- `miniapp/backend/routes/memory.py` — `GET /api/memory`, `/api/memory/adhd`
- `miniapp/backend/routes/writes.py` — `POST /api/memory` (`parse_and_store`),
  `PATCH /api/memory/{id}` (`{is_current}`, #6), `DELETE /api/memory/{id}` (#193)
- `miniapp/backend/routes/memory.py` — `_fetch_rows` / `_group_budget_memories` /
  `EXCLUDED_KEY_PREFIXES` / semantic fallback (#6)
- `miniapp/backend/routes/weather.py` — timezone via `find_by_exact_key`
- `core/config.py` — `MODEL_HAIKU`, `MODEL_SONNET` (`claude-sonnet-4-6`)
- `docs/CASES/0005-memory-store.md` — ADR (code diverges: see the section above)
- `docs/CASES/0020-memory-rag.md` — ADR for the semantic layer
- `docs/CASES/0021-memory-rag-reranking.md` — ADR for the Haiku reranker
