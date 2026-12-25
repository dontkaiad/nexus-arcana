# Atelier: wardrobe and care

## What lives here

Clothes, cosmetics, care routines, looks, measurements, wishlist, guides and masters. Not here: everyday purchases (lists).

## Shelves

Things and wishlist, style profile, routines and their history, looks.

## Where it is

- `obraz_items`: `name`, `type`, `brand`, `state`, `condition`
- `obraz_routines`, `obraz_care_marks`, `obraz_wears`: routines and what was done
- `obraz_looks`, `obraz_look_items`, `obraz_profile`, `body_measurements`
- Service: `nexus` (Mini App in the same process). Reads: `core/repos/pg_obraz_repo.py`, `core/atelier/local.py`. Writes: `core/repos/pg_obraz_repo.py`, `miniapp/backend/routes/obraz.py`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=atelier (shelf=things or profile); it writes nothing, a thought for it is `add_note` to=atelier.
- Code: `core/atelier/__init__.py:gateway`.

```sql
SELECT name, type, state FROM obraz_items ORDER BY name LIMIT 20
```

## Traps

- Nexus reaches the Atelier only through `core/atelier/__init__.py:gateway` (`ATELIER_BACKEND`): a test fails otherwise.
- A silent Atelier is «cannot look now», never «there is nothing».
- With `api` the tables and routes listed above are frozen: the data lives in `dontkaiad/heylark-atelier`, `/api/obraz` and
  `/api/mcp/obraz/write` here answer 410, `/atelier.html` redirects (`miniapp/backend/atelier_page.py`).
- With `api`, `ATELIER_API_URL` is the address inside docker; `ATELIER_PUBLIC_URL` is the link a person opens.

## Full spec (only to change the model)

[ADR-0045](../CASES/0045-obraz-wardrobe-domain.md), [ADR-0076](../CASES/0076-atelier-gateway.md)
