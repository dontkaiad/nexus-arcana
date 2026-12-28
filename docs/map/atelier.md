# Atelier: wardrobe and care

## What lives here

Clothes, cosmetics, care routines, looks, measurements, wishlist, guides and masters. Not here: everyday purchases (lists).

## Shelves

Things and wishlist, style profile, routines and their history, looks.

## Where it is

- Not in this repository and not in its database: the data and the screens are the service `dontkaiad/heylark-atelier`.
- Nexus asks its module API: `core/atelier/__init__.py:gateway`, `core/atelier/api.py`. The Atelier asks Nexus:
  `miniapp/backend/routes/modules_atelier.py`.
- The section «Ателье» of the Mini App (`miniapp/frontend/src/atelier/`, `miniapp/backend/routes/shell.py:shell_atelier`) shows
  the look of the day, the care and what is in repair; every tap goes to the Atelier, the rest is on its own page.
- Read each time, never copied: her things in the Inventory, what ran out or runs out and urgent wishes in the purchases (`miniapp/backend/routes/shell.py:shell_atelier_to_buy`).
- Cards of the care in the plan (ADR-0063): `miniapp/frontend/src/shell/moduleSteps.js`, their hours are fields of the routine there.
- Written there from the lists of Nexus (`core/atelier/care_list.py`): cosmetics and hygiene to buy become wishes, at home things.
- For a silent Atelier Nexus keeps its last answers in the data volume: the care, the look with what asks for attention, the things, the map.
- Stays in Nexus: the appearance word rules (`core/atelier/appearance.py`), «какой у меня X» (`core/atelier/answer.py`),
  photo recognition (`core/atelier/recognize.py`).
- The owner's export takes the Atelier's rows and, with `--media`, its original photos through the module API (`core/export_media.py`).
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=atelier (shelf=things or profile); a thought for it is `add_note` to=atelier. No SQL.

## Traps

- A silent Atelier is «cannot look now», never «there is nothing»: the last answer with its time, no buttons, no look of another day.
- `ATELIER_API_URL` is the address inside docker; `ATELIER_PUBLIC_URL` is the link a person opens.
- The look of the day is chosen by the Atelier and is the same on both screens: no rules about clothes in Nexus.
- `/atelier.html` here is only a redirect to the Atelier.

## Full spec (only to change the model)

[ADR-0045](../CASES/0045-obraz-wardrobe-domain.md), [ADR-0076](../CASES/0076-atelier-gateway.md)
