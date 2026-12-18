# ☀️ Nexus & 🌒 Arcana

> Three production Telegram bots + a Mini App. Not a tutorial project — I designed,
> built, and use them every day as my personal assistant and practice CRM.
> **☀️ Nexus** is my ADHD assistant: tasks, finances, budgets, reminders.
> **🌒 Arcana** is the CRM for a small esoteric practice: clients, tarot sessions, rituals.
> **⭐ Zarya** is the booking concierge for `booking.heylark.dev`: free slots and bookings.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-Vite-61DAFB?logo=react&logoColor=white)

---

## Demo

![Nexus by day and Arcana by night: the Mini App switching between the two bots](docs/assets/nexus-arcana-demo.gif)

_☀️ Nexus by day, 🌒 Arcana by night: the sunset → moonrise animation when switching between the two bots._

---

## LLM engineering

This is the part I care about most — making LLM features that actually hold up in
daily production use, at a cost I can justify paying out of pocket.

### Cost-aware model routing

Haiku is the default for everything: intent classification, JSON parsing, spell
correction, layout conversion, ADHD tips. Sonnet is allowed only where the task
genuinely requires reasoning or empathy — tarot interpretation, budget planning,
long-form ADHD advice, vision analysis. That discipline is enforced by a test
(`tests/test_models_audit.py`) that fails if Haiku disappears from any routine
path or Sonnet appears somewhere it shouldn't. Cost decisions without enforcement
are not decisions.

→ [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

### Evals, not vibes

Retrieval, the classifier and the grounding of generated answers are each measured by a small repeatable eval; the
synthetic versions run in CI (`python -m evals offline`), the private ones on the server. A model change is decided by
the numbers: Haiku 5.5 is **~9× cheaper** on the classifier, yet the evals show it is not a drop-in for every role.
On a synthetic set, memory retrieval went **72% → 100% recall@5** by understanding the question before searching.

![evals](https://img.shields.io/badge/evals%20%28offline%2C%20synthetic%29-recall%405%20100%25%20%C2%B7%20grounding%20100%25%20%C2%B7%20classifier%20100%25-brightgreen)

| What changed | Data | Metric | Before → after |
|---|---|---|---|
| Understand the question before searching (ILIKE → hybrid FTS+RRF → + understanding) | synthetic, 9 questions | recall@5 | 72.2% → 86.1% → **100%** |
| Search by cat, not only by person | synthetic, 19 questions | recall@5 · route accuracy | 78.9% → **100%** · 68.4% → **100%** |
| Grounding validator for generated answers | 13 synthetic cases, honest and invented | accept · reject recall | **100%** · **100%** |
| Classifier Haiku 4.5 → 5.5 | 33 LLM-path messages, synthetic | type agreement · cost per 1k messages | 93.9–100% · **$2.2 → $0.27** |
| Prompt cache on the classifier | 14,252-token system prompt | latency of the 2nd call | 948 → **698 ms** |

Synthetic sets are small by design: read them as "the machinery works and regressions are caught", not as quality claims.

→ [docs/EVALS.md](docs/EVALS.md) · [ADR-0030](docs/CASES/0030-evals.md) · [why memory RAG "did not work"](docs/CASES/0031-why-memory-rag-failed.md)

### Vector semantic recall

Past tarot readings are indexed as triplets (cards · question · interpretation)
using **Voyage AI `voyage-4-lite`** embeddings (dim 1024) stored in **pgvector**,
in the same Postgres the rest of the system already runs. Cosine search returns
semantically similar past readings to ground the current interpretation in the
practitioner's actual history.

The design choice: pgvector in an existing Postgres instead of a standalone vector
database. At the scale of a personal practice — thousands of vectors, one user —
a separate service adds operational overhead and RAM cost with no benefit. The
retrieval port means swapping to Qdrant later is an adapter swap, not a rewrite.
Voyage's 3 RPM free-tier limit is handled by batch embedding: N triplets in a
session = one Voyage call, not N.

→ [ADR-0006](docs/CASES/0006-rag-vector-backend.md)

### Authored-voice RAG

Arcana has two interpretation modes. **Mode B** is the standard LLM path: generate
a reading from the deck reference, memory, and past sessions. **Mode A** is what
I reach for most: I dictate terse per-card accents ("ace — breakthrough", "lovers —
choice"), and the model *expands* those accents into full prose grounded in the deck
reference — without inventing meaning that isn't in my note or the card.

The product instinct behind this: the value of the CRM is *my* voice, not a
plausible synthesis. If the model rewrites the interpretation, the record stops
being mine. More concretely, those records feed the RAG corpus — a substituted
interpretation poisons future recall with generic LLM tarot language. Mode A
interpretations are the only ones indexed; mode B records are saved to the database
but excluded from the vector store. Corpus purity enforced structurally, not by
hoping mode B stays rare.

→ [ADR-0015](docs/CASES/0015-voice-authorship-mode-a.md)

### Deterministic card parser

The Waite deck has 78 cards with canonical Russian names. Before this, the parser
was LLM-based — which meant occasional hallucinations and non-deterministic
canonicalization. I replaced it with a decision-tree exact-match + fuzzy-match
pipeline over a hardcoded reference. The LLM is not involved; it cannot invent a
card that doesn't exist.

The principle: when the vocabulary is finite and closed, determinism beats
heuristics. LLM involvement here adds cost and variance, not value.

→ [ADR-0013](docs/CASES/0013-waite-deterministic-card-parser.md)

### Resilient LLM calls

All Claude API calls go through `core/claude_client.py` under a `retry_transient`
decorator: up to 3 attempts, exponential backoff with jitter, `Retry-After`
respected on 429s, 60-second timeout per call, SDK-level retries disabled to avoid
double-retry. Only transient errors retry (429, 5xx, timeout, connection); 4xx
client errors fall through immediately to a graceful fallback. Whisper in
`core/voice.py` follows the same pattern. A direct `client.messages.create` outside
this wrapper is a bug; `tests/test_llm_retry.py` makes it a failing test.

### Voice and vision

Voice notes are transcribed via **OpenAI Whisper** (`whisper-1`) and routed through
the same intent classification as text. Both bots handle voice input: Nexus creates
tasks and expenses from voice; Arcana records tarot sessions and client notes.

**Claude Vision** handles: receipts (expense parsing), tarot spread photos (card
identification), and Telegram profile screenshots (client onboarding). Vision is
Sonnet — one of the few cases where the model tier is non-negotiable.

---

## Architecture

The system follows a **ports-and-adapters** discipline inside a modular monolith.
Handlers never see SQL; the domain never sees the backend. This made a live migration
from Notion to PostgreSQL a controlled direct cutover per domain slice — no dual-write
period, no rollback drama.

`core/` holds all shared logic (memory, payments, reminders, preprocessing, RAG,
location). `nexus/` and `arcana/` are domain packages that only talk to `core/`
interfaces. The Mini App backend (`miniapp/backend/`) runs as a separate FastAPI
process but shares the same Postgres and `core/` modules.

**55 Architecture Decision Records** in [`docs/CASES/`](docs/CASES/) covering:
RAG vector backend and right-sizing, voice authorship and RAG corpus gating,
deterministic card parser, CI/CD forced-command deploy, single-writer location,
Notion→PG migration strategy and execution, access model, and more. Each ADR states
the rejected alternatives and the trade-offs — not just what was chosen.

**17 domain specs** in [`docs/specs/`](docs/specs/) — Tasks, Finance, Sessions,
Rituals, Clients, Memory, Lists, Grimoire, Works, Budget, Cushion, Booking, Care for
sitter, Sitter lists, Notes, Timezone, Export — each pinned to a commit hash and updated in the same PR that
changes the model.

```mermaid
flowchart LR
    TG([Telegram]) --> H[aiogram handlers<br/>Nexus · Arcana]
    WA([Mini App · React/Vite]) --> API[FastAPI routes]
    H --> CORE[core/ shared logic]
    API --> CORE
    H -. voice .-> WH[[Whisper]]
    CORE -. classify · parse · interpret .-> LLM{{Claude · Haiku default<br/>Sonnet targeted · Vision}}
    CORE --> PORT[repo seam / ports]
    API --> PORT
    PORT --> ADP[pg_*_repo · SQLAlchemy Core]
    ADP --> DB[(PostgreSQL 16<br/>+ pgvector)]
```

→ [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — full diagram, model-routing table,
state-outside-Postgres inventory, patterns & anti-patterns.

---

## Engineering practice

**CI/CD:** every push to `main` deploys to Vultr VPS via GitHub Actions. The deploy
key uses a forced command in `authorized_keys` — the key can only trigger `deploy.sh`,
nothing else. The workflow uses the runner's own `ssh` with a pinned server host key,
and a deploy is green only when the exit code is zero and `deploy.sh` has printed
`deploy done` as its final line. Telegram alert on failure.
→ [ADR-0014](docs/CASES/0014-deploy-forced-command-marker.md)

**Test coverage:** the suite covers intent classification, LLM retry logic, model
routing (Haiku/Sonnet whitelist), repo contracts, RAG indexing gates, card parsing,
CORS config, and more. Every commit runs the full suite before push; a red suite
blocks the commit.

**Single-writer location:** timezone offset and city are owned by one module
(`core/location.py`). All callers — bot handlers and the Mini App backend — write
through `set_user_location`; nothing reaches the storage keys directly. Enforces that
a location change propagates to reminders, date parsing, and weather simultaneously.
→ [ADR-0016](docs/CASES/0016-single-writer-location.md)

---

## What it does

**☀️ Nexus** — personal ADHD assistant:
- Tasks with deadlines and reminders, captured by voice, text, or photo
- Finance tracking: expenses from receipts (Vision), budget allocation with Sonnet reasoning
- Reply-to-edit: reply to any bot confirmation to amend the record in place
- Mini App dashboard for review across tasks, finances, and habits

**🌒 Arcana** — CRM for a tarot practice:
- Voice-first session logging: dictate the reading, the bot structures and stores it
- Client management with session history, payment tracking, barter support
- Ritual logging with inventory writeoff
- Semantic recall: past readings surface into current interpretation context
- Mini App with session history, client cards, practice stats, and — read/write —
  works, grimoire, and memory (create from the app, not only the bot)

**⭐ Zarya** — a third, separate bot (`@heylark_booking_bot`) that works with the
`booking.heylark.dev` web calendar: friends and tarot clients see free slots and book,
with visibility by role (guest / friend / admin).

Both bots share the same `core/` layer: memory, payments, reminders, preprocessing
(layout conversion EN→RU, spell correction), subtask handling, and message-to-record
mapping.

---

## Stack

**LLM**
- Claude API — Haiku (routing, parsing, spell), Sonnet (interpretation, reasoning, vision)
- Voyage AI — `voyage-4-lite` embeddings (RAG)
- OpenAI Whisper — voice transcription

**Backend**
- Python 3.12, aiogram 3.x, FastAPI
- SQLAlchemy Core + Alembic
- PostgreSQL 16 + pgvector extension
- SQLite — process-local pending-dialog + cache stores, TTL-swept, rebuildable

**Infrastructure**
- Docker + docker-compose, Vultr VPS
- GitHub Actions (CI/CD), forced-command deploy
- Cloudinary (media storage)

---

## Running it

Single-tenant by design (see *Status*), so this is a "clone and read" repo more than a
"deploy your own" one — but it does run from a clean checkout:

```bash
cp .env.example .env          # bot tokens, ANTHROPIC_API_KEY, DATABASE_URL, Cloudinary
python3 -m pip install -r requirements.txt
python3 -m alembic upgrade head
./run.sh                       # both bots, hot-reload via watchfiles
```

Mini App front end: `cd miniapp/frontend && npm i && npm run build` (or `npm run dev`).
Backend: `uvicorn miniapp.backend.app:app`.

Tests need Postgres + pgvector on `localhost:5432` (the `db` compose service) with the
schema at head. One command:

```bash
docker compose up -d --build db && python3 -m pip install -r requirements-dev.txt && python3 -m alembic upgrade head && python3 -m pytest tests/
```

The full suite is green and zero-skipped on every commit; a red suite blocks the push.

---

## Status

Personal production system — one user (me), running 24/7, actively developed as my
AI/LLM engineering proving ground. Architecture, specs, UX decisions, and code review
are mine; execution is AI-augmented under detailed specs, and every change ships with
a green test suite.

**Work tracking:** all tasks — bugs, features, tech debt, deferred ideas — live only in
[GitHub Issues](https://github.com/dontkaiad/nexus-arcana/issues) (labels `bug`, `feature`, `tech-debt`, `priority:*`).
There are no backlog files in the repository; decisions and their rationale are recorded as ADRs in
[`docs/CASES/`](docs/CASES/).

### Stage 1 of the harness epic: memory and rules that do not depend on one assistant

The goal of [the epic](https://github.com/dontkaiad/nexus-arcana/issues/377) is one core of data and actions that any
client, agent or model can be plugged into. Stage 1 is done:

- **Memory over MCP:** an external agent searches and writes it, under separate tokens for reading and writing, with undo
  ([ADR-0048](docs/CASES/0048-mcp-memory-search.md), [ADR-0049](docs/CASES/0049-mcp-memory-write.md)).
- **Observations and ideas:** what an agent concluded by itself waits for a one-tap yes or no; an idea is saved in one
  phrase and does not become a task ([ADR-0050](docs/CASES/0050-mcp-observations-and-ideas.md)).
- **Export and restore:** one archive with all of the owner's data, restored into an empty database; checked on the real
  data, where a second export was equal to the archive ([ADR-0051](docs/CASES/0051-owner-data-export.md)).
- **[AGENTS.md](AGENTS.md):** the project rules for any coding agent; private rules live outside the repository.

| | Before the stage | After |
|---|---|---|
| Memory and idea tools for an external agent | 0 | 7 |
| Python tests | 5656 | 6153 |
| Architecture decision records | 48 | 54 |
| Domain specs | 14 | 17 |

Issues of the stage: [#379](https://github.com/dontkaiad/nexus-arcana/issues/379),
[#380](https://github.com/dontkaiad/nexus-arcana/issues/380), [#381](https://github.com/dontkaiad/nexus-arcana/issues/381),
[#384](https://github.com/dontkaiad/nexus-arcana/issues/384), [#386](https://github.com/dontkaiad/nexus-arcana/issues/386),
[#388](https://github.com/dontkaiad/nexus-arcana/issues/388), [#389](https://github.com/dontkaiad/nexus-arcana/issues/389).

By Kai Lark ([@hey_lark](https://t.me/hey_lark))
