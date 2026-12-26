# Atelier: wardrobe and care

## What lives here

Clothes, cosmetics, care routines, looks, measurements, wishlist, guides and masters. Not here: everyday purchases (lists).

## Shelves

Things and wishlist, style profile, routines and their history, looks.

## Where it is

- Not in this repository and not in its database: the data and the screens are the service `dontkaiad/heylark-atelier`.
- Nexus asks its module API: `core/atelier/__init__.py:gateway`, `core/atelier/api.py`. The Atelier asks Nexus:
  `miniapp/backend/routes/modules_atelier.py`.
- Stays in Nexus: the appearance word rules (`core/atelier/appearance.py`), «какой у меня X» (`core/atelier/answer.py`),
  photo recognition (`core/atelier/recognize.py`).
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=atelier (shelf=things or profile); it writes nothing, a thought for it is `add_note` to=atelier.
- No SQL from here: the data is read through the gateway.

## Traps

- A silent Atelier is «cannot look now», never «there is nothing».
- `ATELIER_API_URL` is the address inside docker; `ATELIER_PUBLIC_URL` is the link a person opens.
- `/atelier.html` here is only a redirect to the Atelier.

## Full spec (only to change the model)

[ADR-0045](../CASES/0045-obraz-wardrobe-domain.md), [ADR-0076](../CASES/0076-atelier-gateway.md)
