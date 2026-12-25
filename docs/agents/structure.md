# What is where

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## State of the project

- Every domain is on PostgreSQL (SQLAlchemy Core + Alembic). The owner key is `user_id` in every table; several telegram
  accounts of the same owner map to one `user_id`.
- Production is a VPS; deploy is automatic after a green CI (see [deploy](deploy.md)).
- Nexus reaches the Atelier only through `core.atelier.gateway()` (`local` or `api`, `ATELIER_BACKEND`;
  [ADR-0076](../CASES/0076-atelier-gateway.md)). Importing its tables or repos elsewhere fails a test.
- Three bots (Nexus, Arcana, Zarya), the Mini App, the booking site, the Atelier (wardrobe and care,
  [ADR-0045](../CASES/0045-obraz-wardrobe-domain.md)).
- Booking: free slots in both contexts (`friends`, `arcana`) are built from explicit windows; the contract is
  [docs/specs/BOOKING.md](../specs/BOOKING.md).
- RAG: spread triplets and memory facts live in pgvector (Voyage `voyage-4-lite`), reranked on top
  (ADR-0006, 0020, 0021).
- Memory: a fact has a section of a topic, a subject (the owner, a person, a cat), a status, its sources in `fact_sources`; the agent's
  guesses wait as cards in `memory_proposals`. The contract is [docs/specs/MEMORY.md](../specs/MEMORY.md),
  [ADR-0058](../CASES/0058-memory-model.md), [ADR-0059](../CASES/0059-memory-domain-ownership.md).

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

## Mini App CORS

- **Mini App CORS.** `miniapp/backend/app.py` takes origins from the env; the default covers the Telegram WebApp hosts and
  the local vite dev server. Ephemeral Cloudflare tunnels (`*.trycloudflare.com`) are allowed by a regexp, so the env need not
  change. Your own production domain: `MINIAPP_CORS_ORIGINS=https://my.example,https://other.example` in `.env` (a CSV that
  fully replaces the default). `*` is forbidden; guard: `tests/test_cors_config.py`.
