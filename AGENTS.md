# AGENTS.md

Rules for any coding agent (and any human contributor) working in this repository.
Tool-neutral: "the agent" means whatever assistant is making the change.
Commands are written from the repository root.

The repository is **public**. Read "Privacy" before writing anything into it.

## Workflow: issues first

- **Issues** track every bug, feature, non-trivial or deferred task. Bug: describe it, `gh issue create` with a label
  and a type, get `#N`, commit with `fixes #N`. Feature: issue with acceptance criteria, `closes #N` in the commit that implements it.
- **Tasks live only in GitHub Issues.** No `BACKLOG.md` or any other to-do file in the repo (root or `docs/`). Deferred work or
  "when its turn comes" → `gh issue create` (label `tech-debt` / `feature` / `bug` plus `priority:*`). Anything private
  (servers, dumps, backups, dated reminders) is not put into Issues: hand it to the owner as a list.
- **A trivial chore** (tool init, a config or doc file, a small fix) needs no issue: a conventional commit is enough
  (`chore(scope): subject`, `docs(scope): subject`, `feat(scope): subject`).
- `fixes #N` / `closes #N` only in the commit that really closes a tracked issue. "What" goes in the commit message,
  "why" goes in an ADR under `docs/CASES/`.
- The backlog: https://github.com/dontkaiad/nexus-arcana/issues

## Commit authorship

Every commit is authored by one identity: **`Kai Lark <noreply@heylark.dev>`**, author and committer. There is no other
address and no personal email. History is not rewritten.

- Forbidden in a commit message: a `Co-Authored-By` trailer or a "Generated with …" signature of any AI tool, any mention
  of an AI assistant or model as a co-author, a robot emoji as a signature. If a tool adds a signature on its own, rewrite
  the message before pushing.
- Format: `type(scope): subject (fixes #N)`. The body, if needed, does not mention tools.
- Before committing, check both identities, one variable per call (`GIT_AUTHOR_*` / `GIT_COMMITTER_*` environment variables
  override `git config`):
  `git var GIT_AUTHOR_IDENT && git var GIT_COMMITTER_IDENT` must show exactly this author.
- A pull request is merged by a local squash (`git merge --squash`, push to `main`, close the PR with the hash): the
  GitHub button takes the author address from the account settings, not from this rule.
- This applies in every environment: local, web, mobile, scheduled and cloud sessions.

## Privacy: the repository is public

Never write into any tracked file (README, `docs/`, any `.md`, code, tests, fixtures), a GitHub Issue, a PR or a commit message:

- legal, financial or medical details of the owner or of anyone else; real amounts (income, expenses, debts, rent, any money);
- real names of people other than the owner's public pseudonym «Кай» (relatives, friends, creditors, clients, third parties);
- real telegram ids, phones, emails, addresses, hosts, IPs, server paths, home directories of a machine;
- brands of real purchases and shops;
- texts of real messages of the owner or of the owner's clients;
- tokens, keys, `.env` content.

May be mentioned publicly: the name «Кай», the handles @hey_lark, @nexus_kailark_bot, @arcana_kailark_bot, @dontkaiad;
ADHD-friendly UX as a design principle; architecture, technologies, patterns; generic feature descriptions («debt tracking»,
«budget data», «category limits»).

- Fixtures and examples use fictional names only (for cats: Тучка, Пончик, Рыжик) and neutral placeholders. In a commit
  message generalise: «a message with Latin brand names», not the text.
- Private material lives in `.env` (ignored), in `CLAUDE.local.md` (ignored), and in the owner's memory outside the repo.
- Run every new issue, document and commit through these rules **before** publishing. When in doubt whether a fact may
  be mentioned: do not mention it.
- If private data reaches a pushed commit, tell the owner at once and propose the fix; do not wait to be noticed.

## State of the project

- Every domain is on PostgreSQL (SQLAlchemy Core + Alembic). The owner key is `user_id` in every table; several telegram
  accounts of the same owner map to one `user_id`.
- Production is a VPS; deploy is automatic after a green CI (see "Deploy").
- Nexus reaches the Atelier only through `core.atelier.gateway()` (`local` or `api`, `ATELIER_BACKEND`;
  [ADR-0076](docs/CASES/0076-atelier-gateway.md)). Importing its tables or repos elsewhere fails a test.
- Three bots (Nexus, Arcana, Zarya), the Mini App, the booking site, the Atelier (wardrobe and care,
  [ADR-0045](docs/CASES/0045-obraz-wardrobe-domain.md)).
- Booking: free slots in both contexts (`friends`, `arcana`) are built from explicit windows; the contract is
  [docs/specs/BOOKING.md](docs/specs/BOOKING.md).
- RAG: spread triplets and memory facts live in pgvector (Voyage `voyage-4-lite`), reranked on top
  (ADR-0006, 0020, 0021).
- Memory: a fact has a section of a topic, a subject (the owner, a person, a cat), a status, its sources in `fact_sources`; the agent's
  guesses wait as cards in `memory_proposals`. The contract is [docs/specs/MEMORY.md](docs/specs/MEMORY.md),
  [ADR-0058](docs/CASES/0058-memory-model.md), [ADR-0059](docs/CASES/0059-memory-domain-ownership.md).

Sources of truth: code → [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (overview), [docs/specs/](docs/specs/) (domain contracts),
[docs/CASES/](docs/CASES/) (ADRs), [docs/EVALS.md](docs/EVALS.md). Old specs from outside the repo are not code: when
they disagree, the code is right.

## Do not break what works

Mandatory before writing code:

1. Read the current version of the file, not what you remember of it.
2. Read **all related tests**: `grep -rn "name" tests/`.
3. Find every caller of the function or class you change: `grep -rn "function_name(" arcana/ nexus/ core/ miniapp/`.
4. Check the task is not already done: the last ten commits and the current code.
5. Read the open [GitHub Issues](https://github.com/dontkaiad/nexus-arcana/issues).

After the change: every test you ran is green (not "the new ones are green, the old ones failed before"), and the frontend build is clean.

## Nexus and Arcana are sisters

The two bots deliberately share most UX patterns and logic primitives.

1. **Before writing any UX** (inline buttons, deadlines, reminders, date parsing, pending state, reply handling, message
   format, layout converter, spell correction, preview flow) find the analogue in the sibling bot.
2. **An analogue exists → reuse it.** Move common code into `core/`.
3. **If Arcana seems to need different UX than Nexus: do not do it on your own.** Explain it to the owner and ask.
4. **A parallel implementation is a bug, not a feature.** Before implementing anything in `arcana/`, check `nexus/` and
   `core/` (date and time parsing, deadlines, reminders, tz, long input, pending/clarifications, JSON parsing of LLM answers):
   `grep -rn "<keyword>" nexus/ core/` first, code second.

Voice of the bots: **Nexus is masculine, Arcana is feminine** in their texts. Every prompt inside a bot is written in
Russian, in the feminine form, and addresses the owner as Кай; this holds for Haiku and Sonnet prompts alike.

The time zone and the city are not facts of Memory: they live in the `owner_settings` table, one row per owner, whatever number of telegram accounts
she writes from ([docs/specs/TIMEZONE.md](docs/specs/TIMEZONE.md)). Read the zone only through `core/location.py:get_user_tz`, write it only through
`set_user_location`; Memory refuses a row with a `tz_` / `city_` / `location_` key (`core/memory_reserved.py`).

### Shared primitives (all already in `core/` or `nexus/`)

- deadlines and reminders through apscheduler: `core/reminder_scheduler.py`
- text preprocessing (layout + spell): `core/preprocess.py:normalize_text(text, *, user_id)` — EN→RU layout
  (`core/layout.py:maybe_convert`) and spell correction behind a whitelist guard (tarot cards, esoteric terms, client names
  from the database); a new client calls `invalidate_whitelist` itself
- date parsers from text: the Haiku prompts of the Nexus tasks
- reply-to-update: `core/reply_update.py` + `core/message_pages.py` (page_id mapping in SQLite, TTL 30 days)
- inline buttons: `core/utils.py:cancel_button` / `secondary_button` (Bot API 9.4)
- pending state: `core/pending_kv.py` for new flows; the older `pending_*.db` are listed in
  [ARCHITECTURE.md](docs/ARCHITECTURE.md) → "State outside Postgres"
- work relation: `core/work_relation.py` (automatic Work ↔ Ritual / Spread relation)
- payment: `core/payment.py:write_payment` for sessions and rituals
- preview flow: `arcana/handlers/work_preview.py` (pattern from Nexus tasks: pending → preview → [✅ Save] → write)
- client from text: `core/client_resolve.py:resolve_or_create` (for the owner's own sessions: `resolve_self_client`) finds
  the client, creates one if missing (default type «Платный») and sends «Создала клиента X» with a `message_pages` mapping,
  so a reply changes the type. Use it **everywhere** a parser extracted `client_name` (sessions, rituals, work preview).
  **Never** leave a client record without `client_id` (an orphan).
- the «Подзадачи» button: `core/subtasks_handler.py:make_subtasks_router()`. One handler for both bots (a factory,
  because aiogram forbids one `Router` in two Dispatchers). The checklist goes into lists linked to the task or work.
- intent ambiguity dialogs: `arcana/handlers/intent_resolve.py` — `ask_practice_or_nexus`, `ask_clarify_or_new`,
  `ask_ritual_disambiguation`, `ask_ritual_self_or_client`

## Data (PostgreSQL)

- Layers: `handler → repo → pg_*_repo → Table`. **A handler never calls the PG adapter and never writes SQL.** Writing to
  tables around the repo layer is a bug.
- SQLAlchemy Core (not ORM), a sync engine used through `asyncio.to_thread`.
- Statuses, priorities and types are lookup tables with foreign keys, not enums and not strings
  ([ADR-0008](docs/CASES/0008-lookup-tables.md)). A new category is a row in a migration.
- Every schema change is an Alembic migration.
- Spreads and rituals keep money (amount / paid / source) in their own record; they do **not** write to finance
  (`core/payment.py`). The Arcana cash register is `core/cash_register.py`; the self client is excluded from income.
- Client types: Self / Paid / Free.
- Canonical card names: `core.preprocess._tarot_card_names_ru()`.
- JSON from an LLM: `data.get("key") or default`, not `data.get("key", default)`.

## Alerts and logs

- A bot error is written by `core/error_log.py:log_error` to the Python logger (`docker logs` on the server) and, if enabled in
  `.env`, mirrored to the ops group in Telegram.
- Every message to that group is built by **`core/ops_alert.py`**: one template, one topic per bot (Nexus, Arcana, Zarya,
  kai-mcp), set by `TG_LOG_CHAT_ID` and `TG_LOG_THREAD_*`.
- An ordinary error alert carries **no user data**: no message text, no model answer, no exception repr, only the exception
  class, the code, the place in code and counters. The full text stays in the container logs.
- Details: [ADR-0004](docs/CASES/0004-error-logging.md), [ADR-0042](docs/CASES/0042-ops-alerts-template.md).
- Access for external agents over MCP: [ADR-0039](docs/CASES/0039-mcp-write-tasks.md),
  [ADR-0040](docs/CASES/0040-mcp-arcana-practice.md), [ADR-0048](docs/CASES/0048-mcp-memory-search.md),
  [ADR-0049](docs/CASES/0049-mcp-memory-write.md), [ADR-0055](docs/CASES/0055-obraz-mcp-read-and-appearance-routing.md),
  [ADR-0060](docs/CASES/0060-obraz-mcp-write.md), [ADR-0061](docs/CASES/0061-lists-mcp-inventory.md).

## Money: model routing, cache, resilience

The owner pays for every token. A call picks a **role**, not a model: `ask_claude(prompt, role="parse")`. Roles, their
models, thinking mode and cache live in `core/models.py` — the only place. A rollback or a move to a new model is the env
`MODEL_<ROLE>`, with no code change.

- **Haiku roles**: everything that does not need deep reasoning — classifier, routing, JSON parsers, spell, short live
  text, rerank and the answer from memory.
- **Sonnet roles**: only tarot interpretations (`narrative`), budget analysis (`analysis`), photos (`vision`), ADHD advice and the
  weather tip (`wellbeing`), spread summary (`summary`). Allowed files: `SONNET_ROLE_FILES` in `tests/test_models_audit.py`.
- **Opus: never** without the owner's explicit permission. A new Sonnet call site needs the owner's decision.
- A `claude-…` literal outside `core/models.py`, `core/config.py`, `core/claude_client.py` is forbidden. Guard: `tests/test_models_audit.py`.
- Prompt caching of the system prompt is set by the role (`cache_ttl` in `core/models.py`, env `CACHE_TTL_<ROLE>`).
  No duplicate queries to the database or to an LLM.
- **Not allowed**: Sonnet for parsing one or two fields; Sonnet for intent classification; an LLM where a regexp does it;
  whole long files pulled into context.

### Resilience of LLM calls (mandatory)

Every Anthropic call goes **only** through `core/claude_client.py` — `_create_message` under the `retry_transient` decorator: up to 3
attempts, exponential backoff with jitter, `Retry-After` respected for 429, 60 s timeout per request, the SDK's own
retries off (`max_retries=0`). Only the transient is retried (429 / 5xx / timeout / connection); other 4xx are not retried and
fall back gracefully (`""` / `{}`). Whisper in `core/voice.py` follows the same pattern.

Any **new** LLM call (any provider) goes through this wrapper or repeats its pattern. A direct `client.messages.create` outside
`core/claude_client.py` is a bug. Guard: `tests/test_llm_retry.py`.

Voice messages are enabled in both bots: OpenAI Whisper through `core/voice.py` (needs `OPENAI_API_KEY`).

## ADR — architecture decision records

Each significant architectural decision is an ADR in `docs/CASES/`: what was chosen, which alternatives were considered and
why they were rejected, trade-offs, rationale. An ADR is a pure engineering artifact.

- **Privacy rule**: an ADR contains only engineering rationale. Never interview answers, "here I am unsure" notes, or any
  meta about gaps in the author's knowledge. Personal preparation material does not live in the repo.
- **Evals rule**: any change touching evals (dataset, metrics, thresholds) is recorded as a case in `docs/CASES/` (same format as
  the existing ones): what is checked, metrics before and after, 2–3 examples «input → expected output»; fictional names only
  (Тучка, Пончик, Рыжик).

## Multi-provider

This repository uses Anthropic Claude (Haiku and Sonnet) by design: Nexus and Arcana contain only use cases that are
clean for that provider. Other projects of the owner may use other providers for other tasks, depending on each provider's
compliance. When adding a feature, check that the use case does not violate the Anthropic Usage Policy. There is no
multi-provider strategy document in the repo.

## Deploy

`push` to `main` → workflow **Tests** (lint, frontend tests and build, migrations, pytest, offline evals) → if green, workflow
**Deploy** over SSH → `deploy.sh` on the server ([ADR-0014](docs/CASES/0014-deploy-forced-command-marker.md)):

1. `git pull`, build images;
2. a database dump before the migration (no dump → the deploy stops);
3. `alembic upgrade head`, `docker compose up -d`.
4. after a successful `up -d`: remove the build cache unused for 24 hours, cap the rest at 5 GB, remove unnamed images (no `-a`, no `--volumes`; a failure here does not fail the deploy).

- Success is the line `deploy done` in the output.
- The script's source is `scripts/deploy.sh`, but the copy on the server is installed by hand: editing the script in the repo
  does not reach production by itself.
- Compose services: `db` (Postgres 16 + pgvector), `nexus` (the Mini App backend runs in the same process), `arcana`, `zarya`.
- A manual redeploy is the `workflow_dispatch` of Deploy (no tests, deliberately).
- Whatever must survive a deploy on disk lives in `data/` (a volume): take the path from `core/data_paths.py:data_db_path`.

Compliance on the VPS:
- Allowed: the bots and the backend with `ANTHROPIC_API_KEY`, Postgres, scripts through an API key.
- **Not allowed**: an agent CLI logged in with a personal subscription (OAuth), headless sub-agents under a subscription,
  third-party harnesses. Devops flow: the agent works on the owner's machine → SSH → the VPS.

## What this repo is

Telegram bots and web on a shared `core/`:
- ☀️ **Nexus** (@nexus_kailark_bot, masculine) — personal assistant
- 🌒 **Arcana** (@arcana_kailark_bot, feminine) — CRM of a tarot practice
- ⭐ **Zarya** (@heylark_booking_bot) — booking concierge bot

Repository: **public** GitHub `dontkaiad/nexus-arcana`. Never commit tokens, keys, `.env`.

### Stack

- Python 3.12 (production, CI, local `.venv312`)
- aiogram 3.13, APScheduler (versions in `requirements.txt`)
- PostgreSQL 16 + pgvector, SQLAlchemy Core, Alembic
- SQLite only for dialog state and caches
- Claude API (roles, above), Voyage (embeddings), OpenAI Whisper, Cloudinary
- FastAPI + React/Vite (Mini App, booking web, Atelier)
- pytest; locally `scripts/test.sh` (a throwaway Postgres, as in CI)

### Structure

```
.
├── nexus/
│   ├── nexus_bot.py        # entry point, dispatch, /budget
│   ├── handlers/           # tasks, finance (+ budget analysis), lists,
│   │                       # notes, memory, reply_update, streaks, delete
│   └── repos/              # tasks, notes
├── arcana/
│   ├── bot.py              # entry point
│   ├── handlers/           # base (route_message), intent_resolve, sessions,
│   │                       # rituals, works, work_preview, clients,
│   │                       # client_photo, barter_prompt, ritual_writeoff, …
│   └── repos/              # clients, sessions, rituals, works, grimoire
├── zarya/                  # booking bot, own Dockerfile and compose service
├── core/                   # shared by everything
│   ├── models.py, claude_client.py   # LLM roles and the call wrapper
│   ├── classifier.py                 # Nexus message classifier
│   ├── repos/                        # finance, lists, memory, identity,
│   │                                 # people, cats, obraz, …
│   ├── memory*.py, rag.py            # memory and retrieval
│   ├── booking/                      # free/busy and slots
│   ├── reminder_scheduler.py, message_pages.py, reply_update.py
│   ├── preprocess.py, layout.py, client_resolve.py, subtasks_handler.py
│   ├── ops_alert.py, error_log.py    # alerts to the ops group, error logging
│   └── payment.py, cash_register.py, work_relation.py, pending_kv.py
├── miniapp/
│   ├── backend/            # FastAPI: routes/, booking_web/ (the booking site)
│   └── frontend/src/       # App.jsx (shell) + nexus/, arcana/, ui/, sheets/, people/, cats/, atelier/
├── alembic/                # migrations
├── evals/                  # python -m evals offline
├── scripts/                # test.sh, deploy.sh, one-off scripts
├── tools/                  # one-off import of people
├── tests/
└── run.sh                  # local run of the bots: auto-pull + watchfiles
```

### Infra

- `*.db` is in `.gitignore`; SQLite files are created on first run.
- Cloudinary credentials are in `.env`: `CLOUDINARY_URL=cloudinary://<key>:<secret>@<cloud>`.
- `run.sh` runs locally: auto-pull every 30 s + watchfiles (hot reload).
- `.claude/` and `CLAUDE.local.md` are in `.gitignore`: a tool-specific folder is added to the repo with `git add -f`.
- **Mini App CORS.** `miniapp/backend/app.py` takes origins from the env; the default covers the Telegram WebApp hosts and
  the local vite dev server. Ephemeral Cloudflare tunnels (`*.trycloudflare.com`) are allowed by a regexp, so the env need not
  change. Your own production domain: `MINIAPP_CORS_ORIGINS=https://my.example,https://other.example` in `.env` (a CSV that
  fully replaces the default). `*` is forbidden; guard: `tests/test_cors_config.py`.

## Telegram reactions

Only these are supported: ⚡🔥👌🏆✍️💅🫡🌚❤️‍🔥🤓😈🤔🤡👀. Any other reaction fails with a `ValidationError`.
Reactions are bound to intents in `arcana/handlers/reactions.py:ARCANA_REACTION_MAP`.

## Common mistakes

- ❌ A handler calls the PG adapter directly, skipping the repo.
- ❌ Pending state in a memory dict → lost on restart.
- ❌ A SQLite file in the repo root instead of `data/` → wiped by a deploy.
- ❌ Registering handlers on a router when they belong on `dp`.
- ❌ A parallel implementation of an existing pattern.
- ❌ Sonnet where Haiku does it; a model name in code instead of a role.
- ❌ `parse_error` in the error log for a short user input — send a clarifying question through the bot instead.
- ❌ A database write BEFORE the confirmation of a preview flow.
- ❌ A client record without `client_id` (an orphan).
- ❌ `allow_origins=["*"]` in CORS — there is the env `MINIAPP_CORS_ORIGINS`.
- ❌ Attaching one `Router` to two Dispatchers — aiogram refuses; make a factory `make_xxx_router()`.
- ❌ Running scripts from `scripts/` / `tools/` that change production data (`--apply`) without the owner's explicit "go apply".

## Working rules

### Before changing a file

1. Read the current version of the file.
2. Read all related tests in `tests/`.
3. If the task touches Nexus **and** Arcana, read **both** sides.
4. If the task resembles something already done, find it and reuse it.

### Tests: which ones, when

- **While working** run only the tests related to the change (`scripts/test.sh tests/test_x.py -q`, or `-k`): the files you touched and the callers
  found by `grep -rn "name" tests/`. A run of a few files is one process; it is fast.
- **The full run is CI's job.** It runs on the pull request (parallel, see below), and with no green CI there is no merge and no deploy. A full
  local run (`scripts/test.sh` with no paths) is mandatory **only** for a change to **migrations** or to **`tests/conftest.py`** (fixtures, the clock,
  the per-process database): those change what every test stands on.
- **After the reviewer's remarks** run locally only the tests of what was touched by the fix; CI repeats the rest.
- **CI on `main` after a merge stays**: the Deploy workflow starts from its green run.
- A change only in the Atelier (`miniapp/frontend/src/atelier/`, `core/obraz*`, `core/repos/*obraz*`, `miniapp/backend/routes/obraz.py`, their tests): locally
  `scripts/test.sh tests/test_obraz_*.py tests/test_atelier_*.py -q` and `cd miniapp/frontend && npm run lint && npm test && npm run build`.
- A change to the frontend: `cd miniapp/frontend && npm run build` (and `npm run lint && npm test`).
- If a test that you ran fails and it failed before your change, say so explicitly.

How the full run is parallel (`pytest-xdist`, `-n auto --dist loadfile`: one file stays in one process): every process works in **its own database** (a copy of
the migrated one, made by the controller: `CREATE DATABASE … TEMPLATE …`) and in **its own `DATA_DIR`**. So a test must not depend on the order of files or
on rows left by another file: it cleans what it counts (a test that reads a whole table owns the whole table), and it never takes an event loop that
an earlier test left (`async def` test, not `asyncio.get_event_loop()`). A test that fails only in a parallel run is **fixed, not skipped**; a test is never
marked `skip` for speed. The clock is frozen once per process and moved back to the default instant before each test (`tests/conftest.py`).

### How to work

- No TODO in code of the kind "the owner will finish this". If you are stuck, hand the question back as a question with a list of options.

## Reviewer before merge

`.claude/agents/pr-reviewer.md` (a sub-agent that reads the PR in a clean context: the issue, the ADR, the diff and the callers, not the author's report; it only reads) is **mandatory** for a PR that has a migration,
changes who may see data, moves data with a script, or touches money. For anything else do not run it: it spends subscription limits. It answers the owner in at most five lines
(merge or not, what will break, what she decides) and gives the author the file, the line and the scenario of each finding; a remark without a scenario is not a finding. A PR is merged
when it says «можно сливать» and CI is green; remarks are fixed and it is run again. It is not run in CI or on the VPS (see Deploy).

**At most two rounds per PR.** The first round, the fixes, the second round. If the second round still has remarks, the author stops and asks the owner
(what is left, what it would cost, merge as it is or go on): no third round on her own. A counter or a check that can never be a proof (a text guard, a
ratchet) is told so in the brief, and a blind spot the spec already names is not a finding.

## Spec conventions

Rules for every spec under `docs/specs/` and for any new doc:

- All docs and specs are written in English.
- A spec describes the data model and the contract, not a snapshot. No tech-debt or known-limitations section: fixes are
  tracked in Issues and referenced as (see #N).
- Enumerations (statuses, categories, lookup codes) are NOT restated in full: point to the code constant or migration that owns
  them; examples are marked non-exhaustive.
- The header carries «Code conforms to: <hash>» and the rule «update in the same PR that changes the model».
- Every claim is verifiable from the «Verify against code» file list. No guessed issue references, no completeness claims
  without a grep or check.
