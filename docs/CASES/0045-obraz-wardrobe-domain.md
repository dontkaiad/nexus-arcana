# ADR-0045 — Wardrobe and care as a Nexus domain with its own tables

- **Status:** Accepted
- **Relates to:** ADR-0026 (a web app served by the existing API process)
- **Code:** `core/repos/obraz_tables.py`, `core/repos/pg_obraz_repo.py`, `miniapp/backend/routes/obraz.py`

## Context

A dashboard for clothes, shoes, jewellery, perfume, hygiene and care products, with a wishlist, routines, a style profile and a history of body measurements.

## Decision

- Nexus owns the data. Routes live under `/api/obraz/*` in the existing API process, owner-only, with the shared login session. No new bot, token or container.
- Own tables (`obraz_*`, `body_measurements`). The wishlist is a `state` of an item, not a separate table, so buying something is an update.
- Search is deterministic SQL, without an LLM.

## Alternatives rejected

- **Reuse the inventory lists:** they are visible to the cat sitter by default, and an item needs fields a list row does not have.
- **Store as memory facts:** no typed fields, no prices, no history, and the data would leak into chat context.
- **A separate service:** one more container, token and deploy pipeline for a single-user feature.

## Trade-offs

The domain shares the process and the database with the bots: a heavy or broken route can affect them. Mitigated by owner-only access and by error reporting scoped to `/api/obraz/*`.
