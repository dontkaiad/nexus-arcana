# Architecture

> Code conforms to: `845279d` · Update in the same PR that changes the architecture.
> This is an engineering overview, not a developer spec. For the data model and
> contracts, see [`docs/specs/`](specs/) (domain specs) and the ADRs in
> [`docs/CASES/`](CASES/). Read time: ~12–15 min.

## What this is

Three Telegram bots and a web layer on a shared `core/`: ☀️ **Nexus** is my personal
assistant — tasks, finance, budget limits, ADHD-friendly nudges; 🌒 **Arcana** is the
CRM for a small esoteric practice — clients, tarot sessions, rituals, the work pipeline
that ties them together; ⭐ **Zarya** is a small booking concierge. Nexus and Arcana each
live as **two surfaces of one system**: a Telegram bot
for capturing things on the go — a quick line of text or a voice note while I'm
mid-thought — and a FastAPI + React/Vite **Mini App** for reviewing and managing them on
a real screen. That split is deliberately ADHD-shaped: the friction of *recording* a
thought has to be near zero, while *seeing* the whole picture deserves room to breathe.
I develop it through Claude Code; tests, evals and CI hold the quality bar. Claude does the
language work — intent classification, field parsing, tarot interpretations — routed by
cost, with voice and photos handled too (more in the stack).

I'll be honest about scale, because it's the context that explains every decision
here. **Today there's one user — me — and I'm both the user and the engineer.**
The bots run **24/7 in production on a VPS** — real money
moves through the finance domain, real client data lives in the CRM — so I hold a
team-grade bar regardless of headcount: versioned migrations, a test run that has to be
green before anything deploys, ADRs written *before* I commit to a decision. And there's a second thing this
system honestly is: it's where I grow as an engineer. A real production system I depend
on daily doubles as my proving ground for AI/LLM engineering — cost-aware routing,
resilient LLM plumbing, retrieval — learned by shipping and maintaining, not by
tutorial. The question I care about isn't "can it scale to a million users" — it's "can
one person keep a multi-domain production system honest, cheap, and easy to change
while learning on it." That's the discipline the rest of this document is about.

## Decisions I'm proud of

### 1. Single-owner identity hub — `clients.id` is the one place a client exists

**Context.** A client shows up across sessions, rituals, and works. The lazy version
duplicates the client's name/type onto each record, or threads relations every which
way.

**Choice.** `clients.id` is the **single hub**. Sessions, rituals, and works each carry
a nullable `client_id` FK pointing back to it; nobody duplicates client identity. When
the bot extracts a client name from a message, `core/client_resolve.py` resolves-or-
creates exactly one row and hands back its id ([CLIENTS spec](specs/CLIENTS.md)).
User identity is the same shape one level up — `core_identity` is authoritative, keyed
by the id other tables reference in their `user_id` column (renamed in #144; the primary
key keeps its legacy column name, [ADR-0024](CASES/0024-identity-pk-keeps-notion-id-name.md)).
The single owner's two Telegram accounts fold to one shared `user_id` so owner-scoped
reads never fragment across devices (#202, migration `e067a1b2c3d4`)
([ADR-0007](CASES/0007-identity-pg.md)).

**Alternatives rejected.** Denormalizing client fields onto each event record (fast
reads, but every rename/retype becomes a migration and the data drifts), and a generic
polymorphic "entity" table (flexible on paper, untyped and unjoinable in practice).

**Trade-off.** A session with no client is a legit state (a reading for myself), so
`client_id` is nullable — which means "client vs. self" is a query condition I have to
get right everywhere, not a guarantee the schema makes for me. I took that cost on
purpose: one source of truth for who a client is beats a schema that can't drift but
also can't tell you anything.

### 2. `work_id` foreign key, not a junction table (Work ↔ Session/Ritual)

**Context.** A planned **Work** (the pipeline item — "do a protection ritual for X")
gets fulfilled by a concrete Session or Ritual, which then closes it.

**Choice.** A nullable `work_id` FK on the session/ritual row, `ON DELETE SET NULL`,
indexed. Saving a performed event finds the client's open Work of that category (or
creates one), stamps `work_id`, and marks the Work done — in `core/work_relation.py`.

**Alternatives rejected.** A `work_links` junction table. The relationship is
**many-to-one**: an event row belongs to at most one Work, and a reading with several
triplets stamps the same `work_id` on each of its rows. A junction table models
many-to-many; it would buy a JOIN and a second table for a degree of freedom the domain
doesn't have. If the cardinality ever changes, *that's* when the junction earns its
place — and it's a clean migration, not a rewrite.

**Trade-off.** Linking and closing are separate writes, not one transaction. A failure
there is logged and never loses the event itself, but can leave a Work open. See
[WORKS spec](specs/WORKS.md).

### 3. SQLAlchemy Core, not the ORM; sync engine wrapped in `asyncio.to_thread`

**Context.** aiogram is async; the persistence layer has to not block the event loop.

**Choice.** **SQLAlchemy Core** — explicit `select`/`insert`/`update` against Table
objects — driving a synchronous psycopg2 engine, with each repo method running its sync
block inside `asyncio.to_thread(...)`. No ORM session, no identity map, no lazy loading.

**Alternatives rejected.** The full ORM (I don't want a unit-of-work and lazy-load
surprises for what is fundamentally CRUD-with-lookups), and a native async driver like
asyncpg/SQLAlchemy-async (real benefit, but it colors the entire stack async and adds a
dependency; my query volume is tiny and `to_thread` is honest about what's actually
happening — a blocking call moved off the loop).

**Trade-off.** `to_thread` has per-call thread-pool overhead and the SQL is explicit
instead of generated. For this workload that's a feature: the queries are
legible, I see every column, and there's no ORM magic between me and Postgres. If
throughput ever demanded it, the repo modules (next decision) are where most of a driver
swap would happen.

### 4. A repository seam — queries live in repo modules

**Context.** When the storage format leaks into handlers, the backend gets painful to
change. That lesson shaped this layer.

**Choice.** `handler → repo → Table`. Handlers and Mini App routes call domain methods
(`list_open`, `set_result`, `set_props`) and get back **plain domain dataclasses** —
`Ritual`, `Client`, `Work`, `Task`, `Memory`. Several domains have a port module over a
`pg_*_repo` adapter (`nexus/repos/tasks_repo.py`, `core/repos/lists_repo.py`); others
are a single `pg_*_repo`.

**Alternatives rejected.** A full hexagonal framework with formal abstract interface
classes per port: it adds ceremony for an indirection I can already get from a module
boundary. The seam is the value, the interface scaffolding isn't.

**Trade-off.** More files and a little boilerplate per domain — and the boundary is a
convention, not something the build enforces (see *Known limitations*).

### 5. Cost-aware model routing — a call picks a role, not a model

**Context.** I pay for every token out of my own pocket. Most LLM calls here are
mechanical: classify an intent, pull two fields out of a sentence, correct a typo.

**Choice.** Every call names a **role** (`ask_claude(..., role="parse")`), and
[`core/models.py`](../core/models.py) is the one place that maps a role to a model,
thinking mode and prompt-cache TTL. **Haiku** roles cover everything routine;
**Sonnet** roles are the few that need reasoning or a personal tone: tarot
interpretations, budget analysis, photos, ADHD advice, session summaries. A model change
or rollback is an environment variable (`MODEL_<ROLE>`), not a code change. Every
Anthropic call goes through one client wrapper with retries/backoff.

**Alternatives rejected.** Sonnet everywhere (simpler, and several times the price for
no quality gain on a field-extraction task), and per-call model strings (they drift the
instant someone copy-pastes a call, and can't be rolled back from outside).

**Trade-off.** A rule I have to keep honest, so I made it executable:
**`tests/test_models_audit.py` fails the build if a call has no known role, if a model
name appears outside the routing layer, or if a Sonnet role is used in a file that isn't
on its allow-list.** A cost decision that isn't enforced is a cost decision that
regresses on the next refactor.

### 6. Vector semantic recall — pgvector + Voyage, in the Postgres I already run

**Context.** I wanted past readings searchable by *meaning*, not keyword — so the
interpretation prompt can surface a client's own similar history and keep my voice
consistent. The vectors used to live in a Qdrant container that belonged to a
*neighbouring* bot, reached over an external Docker network; when that bot was down the
network vanished and recall silently became a no-op.

**Choice.** I decoupled it: reading triplets (cards · question · interpretation) are
embedded with Voyage `voyage-4-lite` (dim 1024) and stored in **pgvector, in the same
Postgres** the bot already runs — one store, no extra service. History is backfilled,
and the whole path is graceful: no Voyage key / DB down / pgvector absent → warning +
no-op, never a failed reading. Embedding is batched (one reading = one Voyage call) to
respect the free tier's 3 RPM.

**Alternatives rejected.** Staying on the neighbour's Qdrant (made recall hostage to an
unrelated bot's uptime, and Qdrant's real zone — millions of vectors — is a scale this
personal practice will never reach), and keyword-only recall (the deterministic layered
prompt assembly already covers context-by-key; it can't do similarity by meaning).

**Trade-off.** pgvector + HNSW is right-sized for thousands of vectors, not millions; at
that scale I'd re-open the choice ([ADR-0006](CASES/0006-rag-vector-backend.md)).

The same store serves **memory**. A question is first parsed without an LLM
(`core/query_parse.py`); if it names a person and a fact type, that is a direct query.
Otherwise `core/memory_search.py` runs Postgres full-text search and vector search,
merges them with reciprocal-rank fusion and optionally reranks with Haiku
([ADR-0020](CASES/0020-memory-rag.md), [ADR-0028](CASES/0028-query-understanding.md)).
Without a Voyage key it degrades to full-text only. Destructive commands ("forget X")
never use fuzzy search.

A fact is more than a string. It sits in a section of a topic, belongs to a subject (the
owner, a person or a cat: table `subjects`), has a status (lookup `memory_statuses`) and
keeps its sources in `fact_sources`; what the bot is unsure of waits as a card in
`memory_proposals`, and the owner can lock a fact. The read-only MCP routes
(`/api/mcp/memory/search` and `/bootstrap`) read by shelves when the subject and the topic
are known: direct SQL by section, no vector and no model (`core/memory_shelf.py`); an agent
writes through one path. Time zone and city are not facts: they live in `owner_settings`
([ADR-0058](CASES/0058-memory-model.md), [ADR-0059](CASES/0059-memory-domain-ownership.md),
[ADR-0048](CASES/0048-mcp-memory-search.md), [ADR-0049](CASES/0049-mcp-memory-write.md)).

## How it's built

```mermaid
flowchart TD
    TG([Telegram]) --> H[aiogram handlers<br/>Nexus · Arcana]
    TG --> Z[Zarya<br/>booking concierge]
    WA([Web · React/Vite<br/>Mini App · booking]) --> API[FastAPI<br/>inside the Nexus process]

    H --> CORE[core/ shared logic]
    API --> CORE
    Z --> CORE

    H -. voice .-> WH[[OpenAI Whisper]]
    CORE -. classify · parse · interpret · photos .-> LLM{{Claude API<br/>role → model}}
    CORE -. embeddings .-> VY[[Voyage]]
    CORE -. media .-> CDN[(Cloudinary)]

    CORE --> REPO[repo modules<br/>SQLAlchemy Core]
    REPO --> DB[(PostgreSQL 16 + pgvector)]
```

**Stack.** Python 3.12; aiogram 3.13 (bots); APScheduler 3.11; FastAPI 0.115 + React 18 /
Vite 5 (web); PostgreSQL 16 with pgvector; SQLAlchemy 2.0 Core + Alembic. Claude API
(defaults in `core/models.py`: Haiku 4.5, with a few roles already on Haiku 5.5, and
Sonnet 4.6), Voyage `voyage-4-lite` for embeddings, OpenAI `whisper-1` for voice notes
in Nexus and Arcana, Cloudinary (signed upload) for photos. Exact pins are in
[`requirements.txt`](../requirements.txt) and
[`miniapp/frontend/package.json`](../miniapp/frontend/package.json).

**Wardrobe and care** live in a service of their own, the Atelier (`dontkaiad/heylark-atelier`,
[ADR-0045](CASES/0045-obraz-wardrobe-domain.md)); Nexus asks it over its module API
([ADR-0076](CASES/0076-atelier-gateway.md)).

**Modules.**

| Path | What lives there |
|---|---|
| `nexus/` | Nexus bot (`nexus_bot.py`), its handlers; task and note repos |
| `arcana/` | Arcana bot (`bot.py`), its handlers; client, session, ritual, work, grimoire repos |
| `zarya/` | booking concierge bot, its own image and compose service |
| `core/` | everything shared: LLM client and roles, classifier, memory and retrieval, reminders, reply-editing, client resolution, payments, ops alerts |
| `core/repos/` | finance, lists, memory, identity, people, cats, idempotency |
| `core/booking/` | free/busy and slot engine, `.ics` feed |
| `miniapp/backend/` | FastAPI app: `routes/` per domain, booking web front, MCP endpoints |
| `miniapp/frontend/` | Mini App (`src/App.jsx` shell, `nexus/`, `arcana/`, `ui/`, `sheets/`, `people/`, `cats/`) |
| `alembic/` | migrations |
| `evals/` | offline evals on synthetic data ([EVALS.md](EVALS.md)) |
| `scripts/`, `tools/` | tests, deploy, one-off data jobs |

Domains beyond tasks, money and the practice: **people** with facts about them
([ADR-0027](CASES/0027-people-domain.md)), **cats** and care instructions for a sitter
([ADR-0032](CASES/0032-cats-subject.md), [ADR-0034](CASES/0034-sitter-ask.md)),
**booking** ([ADR-0026](CASES/0026-booking-architecture.md)), and narrow token-guarded
**MCP** endpoints ([ADR-0038](CASES/0038-mcp-read-tasks.md),
[ADR-0039](CASES/0039-mcp-write-tasks.md), [ADR-0040](CASES/0040-mcp-arcana-practice.md),
[ADR-0048](CASES/0048-mcp-memory-search.md), [ADR-0049](CASES/0049-mcp-memory-write.md),
[ADR-0061](CASES/0061-lists-mcp-inventory.md)).

Booking is a separate bot because the Nexus whitelist middleware drops messages from
anyone but the owner, so a group-chat concierge can't live inside it. Roles (owner /
friend / guest) are keyed on the sender's `tg_id`, from a `grants` table in a separate
auth database shared across heylark products; free/busy is computed from internal tasks
and works.

**Data flow.** Input arrives as text, a voice note (→ Whisper → text) or a photo
(→ Claude vision, e.g. a receipt or a tarot spread). Both bots fix the keyboard layout.
Arcana then runs guarded spell-correction (`core/preprocess.py`) before routing. Nexus
classifies the **original** text: regex pre-filters first, Haiku only when none match.
The domain handler parses fields, resolves the client or person, writes through a repo,
and replies, often with inline buttons and a reply-to-edit hook. The Mini App also keeps
a write outbox for offline use, deduplicated by idempotency key
([ADR-0025](CASES/0025-offline-write-queue-scope.md)).

**Lookup tables over enums.** Statuses, priorities, types, payment sources, outcomes
live in FK'd lookup tables, not string columns or Python enums
([ADR-0008](CASES/0008-lookup-tables.md)) — so adding a category is a row, the labels
are canonical, and the schema enforces them.

**Deploy.** A push to `main` runs the **Tests** workflow (frontend lint, tests and build;
migrations on a fresh Postgres; pytest; offline evals). Only when it is green does
**Deploy** connect over SSH, where a forced command runs `deploy.sh`
([ADR-0014](CASES/0014-deploy-forced-command-marker.md)): pull, build the images, dump
the database (no dump, no deploy), `alembic upgrade head`, `docker compose up -d`.
Success is the `deploy done` marker in the output. Compose runs four services —
Postgres, Nexus (which also serves the web app), Arcana, Zarya; SQLite state sits on
per-bot volumes. The source of the server script is
[`scripts/deploy.sh`](../scripts/deploy.sh), installed on the server by hand. A **Caddy**
reverse proxy, configured outside this repo, terminates TLS under my own domain,
**heylark.dev** — which I bought partly so I could reach the system comfortably from my
laptop, not only inside the Telegram Mini App. Local test runs use a throwaway Postgres
(`scripts/test.sh`), and prod is backed up nightly.

## How it evolved

It didn't start on Postgres. Notion was the first backend; I moved to PostgreSQL one
domain at a time with a **direct cutover** and no dual-write, because during the move
there was no live traffic to protect and nothing to reconcile
([ADR-0010](CASES/0010-migration-direct-cutover.md)).

Two other things grew alongside the backend. The **Mini App came after the bots** — once
the data was rich enough to be worth *seeing*, not just typing at. It has its own
character: the animations, the holo-foil "self-client" card, and the day/night identity
of the two bots — switching from Nexus to Arcana plays as a literal sunset into moonrise
(☀️ → 🌒), the sun going down as the moon comes up, and back again the other way. I care
how the thing feels to use, not only how the backend is built.

And the box it runs on was a decision, not a default. First of all it had to get *off my
MacBook*: the bot is where I capture things the instant they occur, so the system can't
depend on whether my laptop is awake. I first planned a **Raspberry Pi 3** — cheap, mine,
always-on, enough for two bots. As the system grew (two bots + Mini App + Postgres + LLM
routing) I moved to a **VPS** on purpose: right-sized to the actual load rather than
over-provisioned from day one or wedged onto hardware it had outgrown. Always-available
first, then right-sized — I'd rather upgrade infrastructure when the system earns it than
pay for scale I'm only guessing at.

The specs in [`docs/specs/`](specs/) follow one rule: each documents the code as it
*is*, carries a conforms-to hash, and points at the files you can check it against — no
aspirational data models, no "known limitations" prose (those are issues). A spec that
describes the ideal instead of the real is a lie with a nice font.

## Reference

Onboarding-level detail: where the model calls go, what state lives outside Postgres,
the patterns worth learning once, and the mistakes the codebase has already made.

### Model routing

A call names a role; [`core/models.py`](../core/models.py) maps it to a model (decision 5).
[`tests/test_models_audit.py`](../tests/test_models_audit.py) guards the routing.

| Role | Tier | Used for |
|---|---|---|
| `classify` | Haiku | Nexus message classifier |
| `route` | Haiku | Arcana intent router, Zarya |
| `parse` | Haiku | JSON field parsers and short extractions |
| `spell` | Haiku | typo correction over a guarded vocabulary |
| `short_text` | Haiku | daily digest, nudges, tips, short summaries |
| `memory_rerank`, `memory_answer` | Haiku | memory search and grounded answers ([ADR-0029](CASES/0029-memory-generated-answer.md)) |
| `categorize` | Haiku | one-off labelling scripts |
| `narrative` | Sonnet | tarot interpretation and its corrections ([ADR-0015](CASES/0015-voice-authorship-mode-a.md)) |
| `analysis` | Sonnet | budget analysis ([ADR-0022](CASES/0022-budget-arithmetic-determinism.md) keeps the *arithmetic* deterministic) |
| `vision` | Sonnet | receipts, bank screenshots, spread and client photos |
| `wellbeing` | Sonnet | ADHD advice and profile, weather tip |
| `summary` | Sonnet | reading summary in the Mini App |

Some things need no model at all, or only as a fallback: keyboard-layout conversion
(`core/layout.py`) is a deterministic map, and the Waite card parser
(`core/waite_cards.py`) resolves the 78-card closed set in code, asking Haiku only about a
phrase the dictionary can't read ([ADR-0013](CASES/0013-waite-deterministic-card-parser.md)).

Every call goes through `core/claude_client.py` (`retry_transient`: 3 tries, backoff+jitter,
`Retry-After` honoured, 60 s timeout, SDK retries off). A raw `client.messages.create`
outside it is a bug — [`tests/test_llm_retry.py`](../tests/test_llm_retry.py) enforces it.
Tokens, cache hits and latency are logged per call (`core/llm_usage.py`).

### State outside Postgres

Postgres is the source of truth for the domains. **Process-local SQLite files** hold
dialog state and caches, created on first run. Anything that must survive a deploy lives
in `data/` on a volume ([ADR-0040](CASES/0040-sqlite-state-in-data-volume.md),
`core/data_paths.py`).

**Pending-dialog stores** (a bot question is open, waiting for the next message /
button):

| File | Flow | TTL |
|---|---|---|
| `pending_tarot.db` | Arcana session parse / preview / intent & client disambiguation | 1 h |
| `pending_works.db` | Arcana work preview-flow (`work_preview.py`) | 30 m |
| `pending_tasks.db` | Nexus task preview & deadline/clarification | 30 m |
| `pending_budget.db` | Nexus budget setup / shown plan | 60 m / 15 m |
| `pending_lists.db` | «📋 Подзадачи» checklist input (`subtasks_handler`) | 30 m |
| `pending_clients.db` | Client info-collection dialog | 10 m |
| `pending_client_photo.db` | `/client_photo` name + photo flow | 10 m |
| `pending_writeoff.db` | Ritual consumables write-off edit | 30 m |
| `pending_barter.db` | «Что в бартере?» reply | 30 m |
| `pending_grimoire_search.db` | Grimoire search query input | 10 m |
| `pending_note_edit.db` | Nexus note tag edit | 10 m |
| `pending_kv.db` | shared key-value store for button dialogs and Zarya's conversation memory (ADR-0066) | per call |

`pending_kv.db` is the generic version of the pattern (`core/pending_kv.py`): one table
keyed `(uid, kind)`, JSON value, per-call TTL — new pending flows use it instead of
hand-rolling a store or an in-memory dict.

**Caches and mappings:** `message_pages.db` — `chat:msg_id → record` so a reply to a bot
message edits that record (30 d); `task_reminder_msg.db` — reminder messages (47 h);
`session_cache.db` — session summary cache; `spell_whitelist.db` — spell-correction
whitelist (1 h, invalidated on client create); `ru_calendar.db` — RU work-calendar
holidays (30 d); `adhd_cache.db` — Mini App profile cache.

**Not a cache:** `nexus_streaks.db` holds per-task and daily streaks
([ADR-0023](CASES/0023-streaks-out-of-scope-for-arcana-works.md)); deleting it loses them.

### Patterns worth learning once

Both bots are sisters — most UX primitives are shared and live in `core/`. Reimplementing
one per-bot is treated as a bug.

- **Preview-flow** (`arcana/handlers/work_preview.py`) — parse → show a preview with
  `[✅ Сохранить]` → only then write. Nexus tasks ask first only when something is missing;
  a task with a named date is saved at once and edited from its card.
- **`known_or_ask` / `resolve_self_client`** (`arcana/handlers/new_client.py`, `core/client_resolve.py`) — a client
  name extracted from a session, ritual or work is looked up; a name with no card is asked about with buttons and the
  parsed record is held until the answer (ADR-0083). No card is created without a tap.
- **`work_relation.link_practice_record`** (`core/work_relation.py`) — on a done
  session/ritual with a client, find the open Work of that category *or create one*,
  link the event's `work_id`, close the Work.
- **`message_pages` + `reply_update`** — the reply-to-edit spine. `message_pages.db` maps
  a bot message back to its record; `core/reply_update.py` parses the reply and applies a
  field-level patch: tasks, works, sessions, rituals, clients, memory, lists.
- **Reminder engine** (`core/reminder_scheduler.py`) — one APScheduler flow with an adapter
  per bot ([ADR-0043](CASES/0043-unified-reminder-engine.md)). Jobs are in memory and
  **restored from the columns on startup and every 90 s**; a fired one-off reminder nulls
  its column so a restart can't re-send it (#206). A parity test keeps the adapters equal.
- **Subtasks factory** (`core/subtasks_handler.py`) — one `make_subtasks_router()` factory,
  not one Router mounted twice (aiogram forbids that).
- **Lookup tables, not enums** — a new status/category is an INSERT, and the schema
  enforces the set ([ADR-0008](CASES/0008-lookup-tables.md)).

### Anti-patterns (the codebase has made these)

- **Handler writes SQL itself** — persistence detail back in business logic, the
  coupling the repo seam exists to prevent.
- **Parallel per-bot implementation** of a shared primitive — if Arcana seems to need
  different UX than Nexus, that's a question for the owner, not a fork.
- **Pending state in an in-memory dict** — vanishes on restart / redeploy; use
  `core/pending_kv.py` (or a dedicated `pending_*.db`).
- **Deleting a "dead" code path on a guess** — prove it unreachable first (grep the
  runtime, check the production config), then remove.
- **Sonnet where a regex or Haiku would do**, or a bare `client.messages.create` — both
  fail a guard test.
- **A spec that describes the ideal instead of the real** — every spec pins a commit hash
  and a file list you can check it against.

## Known limitations

- Data is isolated by `user_id`, enforcement in progress ([#367](https://github.com/dontkaiad/nexus-arcana/issues/367)).
- The repository seam is a convention: some handlers and routes reach Postgres directly
  ([#368](https://github.com/dontkaiad/nexus-arcana/issues/368)).
- Some confirmation dialogs wait in process memory and are lost on restart
  ([#369](https://github.com/dontkaiad/nexus-arcana/issues/369)).

## What's next

The backlog lives in [GitHub Issues](https://github.com/dontkaiad/nexus-arcana/issues),
not in this document.

The through-line, and where I'm taking this: **AI/LLM engineering** — cost-aware routing,
resilient LLM plumbing, and retrieval, done with the same honesty as the rest of this
system, and treated as something I'm actively *learning* on a system that has to keep
working while I do. I'd rather ship a small thing I fully understand than a big one I'm
pretending to.
