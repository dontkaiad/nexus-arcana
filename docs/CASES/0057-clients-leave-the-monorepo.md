# ADR-0057: Arcana, Zarya and the Atelier leave the monorepo as clients of the Nexus core

- **Status:** Accepted
- **Amends:** ADR-0002 (modular monolith with a shared kernel), ADR-0045 («a separate service» rejected), epic #377
  (principle 8: a new domain plugs in as a module)
- **Epic:** #415
- **Code:** none yet; each step is an issue of the epic

## Context

- Epic #377 makes Nexus the single source of truth: bots, apps, the web and external agents are only entries to it.
- This repository holds three more products that do different jobs and ship on different cycles: Arcana (practice CRM),
  Zarya (booking bot and booking site) and the Atelier (wardrobe and care). Every push to `main` tests, builds and deploys
  all of them, one deploy produces several notifications, and all of them share one Alembic chain: two parallel sessions
  already produced two migration heads in one day.
- Other projects of the owner already live in their own repositories and reach Nexus only over its API.
- ADR-0002 rejected separate apps because shared identity, timezone, memory and calendar would have to be duplicated and
  synced. That reason no longer holds: the core now serves them over an authenticated API with a token and scopes per
  client (ADR-0039, ADR-0048, ADR-0049, ADR-0055), so a client reads them instead of copying them.
- Arcana keeps the data of other people (clients). In a shared database its isolation rests on filters in code.

## Decision

1. **This repository becomes the core.** Identity, timezone and location, memory, people, cats, deeds (tasks and works),
   lists, time and reminders, notifications, finance, the harness and MCP access stay here.
2. **Arcana, Zarya and the Atelier each get their own repository**, own CI and deploy, own database or schema, own ops
   topic and one deploy notification. They reach the core only through its API with their own token and scopes. No
   client reads or writes core tables.
3. **What moves with each client** (the exact table split is decided in the client's step issue, from a measured map of
   its dependencies):
   - Arcana: clients, spreads, rituals, grimoire, practice money, the interpretation corpus. The owner's own practice
     stays visible to the core through the API.
   - Zarya: the booking bot, the booking site, booking tables and slot logic. Busy time comes from the core API.
   - Atelier: wardrobe tables, routes and frontend. MCP wardrobe tools call the Atelier API. Appearance facts stored as
     memory stay in the core.
4. **Shared code is not copied.** A small shared library (a client of the core API, the ops alert template, the LLM call
   wrapper) is versioned and pinned by each repository. The rules of AGENTS.md (privacy, authorship, alerts, LLM
   resilience, model roles) apply to every new repository.
5. **Order: one client at a time.** For each: map its dependencies on `core/` and core tables → switch it to the API
   while it is still here, with a guard test that forbids imports of core tables from its package → move it. Zarya goes
   first: it is the smallest and it checks that the core API is enough. Then the Atelier, then Arcana. A move starts
   only when the core API of #377 covers what the client needs.
6. **Issues follow their owner.** When a client moves, its open issues are transferred to its new repository. ADRs that
   concern only that client are copied there with a link back to this repository.

## Alternatives rejected

- **One repository with module boundaries and per-product Alembic branches.** Removes the migration clash, but keeps one
  release cycle, one deploy and one failure domain for products that have nothing in common but the core.
- **Separate repositories over one shared database.** Hides schema coupling across repositories: a migration in one
  breaks another without any test seeing it.
- **Move before the core API exists.** Every client would be rewritten twice: once to move, once to stop reading tables.
- **Copy `core/` into each repository.** The copies drift; a fix lands in one of four.

## Consequences

- A network hop and a token per client. The core API becomes a contract: versioned, tested, documented in `docs/specs/`.
- Foreign keys across domains (a work that points at a client) become ids resolved over the API.
- Single-pane views (the agenda) read core deeds; client-specific detail is fetched from the client.
- Each client move carries a data migration with a dump before it and a dry run first.
