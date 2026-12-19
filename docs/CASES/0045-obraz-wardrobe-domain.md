# ADR-0045 — Wardrobe and care as a Nexus domain with its own tables

- **Status:** Accepted
- **Relates to:** ADR-0026 (a web app served by the existing API process)
- **Code:** `core/repos/obraz_tables.py`, `core/repos/pg_obraz_repo.py`, `miniapp/backend/routes/obraz.py`, `core/obraz_photo.py`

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

## Dashboard UI

- The dashboard is a second page of the Mini App's Vite build (`miniapp/frontend/atelier.html`, `src/atelier/`): same dependencies, CI job and Docker stage, separate bundle and stylesheet.
- The API process serves the built page only through the gated root of the atelier host; the static mount never returns it. The hashed bundles are public and hold no data.
- **Rejected:** a single hand-written HTML file (as for booking) — forms, filters and four screens are too much for it; a section inside the Mini App — it is a Telegram surface with its own navigation and themes.
- Totals for the overview screen come from one `summary` call. List filtering happens in the browser: one user, a small collection, and no request per keystroke.

## Measurement types

- A dictionary (`obraz_measure_types`) holds the name and the single unit of a measurement; a record is (type, value, date, note). Free text per record let one measurement end up with two units or two spellings.
- Common types are rows with no owner, seeded by the migration as names and units only; a user adds their own. Seeding on first read was rejected: a GET would write.
- The migration is additive: the former text columns stay, optional, so the previous code still runs after a rollback.
- Values are limited per unit to catch typos. The UI shows values and their change only: no targets, ranges or advice, and nothing about the body outside the profile screen.


## Wear log, a look for today, a question from the bot

- **Wear log** (`obraz_wears`, `core/repos/pg_obraz_wear_repo.py`): one row per thing and day, so a second tap on the same day changes nothing and a wrong mark is one row to delete. A look marks all its things at hand at once and keeps its id on the rows. Only an owned thing can be worn, and not in the future. The cost of one wear is the paid price in rubles over the count, shown only where the price converts. **Rejected:** a counter on the item (no dates, so no rest period and no undo of one mark).
- **A look for today** (`GET /api/obraz/looks/random`): chosen at random among the outfit formulas, never generated. A formula fits when its own words name the occasion, its seasons include the season (a formula without seasons is not tied to one) and its words match the weather code. A formula with a line still to buy is not offered. Things worn within the rest period (`gap`, default 7 days) rest; when every fitting formula rests, the one rested longest is offered and the answer says so. **Rejected:** assembling an outfit from single items (items carry no slot such as top or shoes, so the result would be noise) and a model call (the filters are fixed words; code matches them).
- **A question from the bot** (`core/obraz_answer.py`): «какой у меня X» / «что у меня из X» is answered from the Atelier by code, before memory search and before the model, and only when the Atelier has such a thing; otherwise the message goes on exactly as before. Questions about tasks, money and stored numbers are never taken. The bot only reads the Atelier. «Есть ли у меня X» stays with the inventory.

## Item photos

- An item keeps only `photo_public_id`. The photo is a private Cloudinary asset (delivery type `authenticated`): the plain delivery URL does not open it.
- Every item the API returns carries `photo_url` (the whole picture, at most 1200 px) and `photo_thumb` (a 320 px square), signed by the server over the transformation and the id. Only these two sizes open; the original and any other size need a signature only the server can make.
- A photo comes from a file (`POST /api/obraz/items/{id}/photo`, image only, up to 10 MB) or a direct link to an image (`…/photo/url`). Cloudinary fetches the link itself, so the API process never opens an address the owner pasted.
- Replacing or removing a photo, or deleting the item, deletes the old asset, best effort: a failed delete leaves an orphan asset, never a broken request.
- The Nexus bot adds an item from a photo through the same module (`core/obraz_photo.py`): one vision call fills type, name, brand, colour, material and seasons (`trust = ai_generated`), the owner sees a preview, and nothing is written before the button. The item is kept when storage fails; the photo can be added later in the dashboard.
- **Rejected:** public delivery with an unguessable id (a leaked URL opens the original for good, at any size); expiring token URLs (a paid Cloudinary feature, and a photo in the owner's own dashboard does not need to expire); proxying images through the API process (every list would stream images through the process the bots share).
