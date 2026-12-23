# ADR-0065: The Mini App's screens: a section registry, two layouts, navigation in history

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** epic #487, #497, ADR-0064
- **Code:** `miniapp/frontend/src/shell/`, `miniapp/frontend/src/data/`, `miniapp/frontend/e2e/`, `miniapp/backend/routes/shell.py`

## Context

The shell had six tabs and a floating button. The reference (`_design_refs/living-sky.html`) has a day (or night) screen,
a menu of sections, one line for writing and searching, and a separate layout for a computer. The screens of the sections
already existed and work.

## Decision

1. **A section is one entry** in `shell/registry.jsx`: key, name, icon, the tile's second line, the screen. The phone's
   tiles, the computer's list, the search labels and the section screen are all drawn from it.
2. **Two layouts, one set of parts.** From 1100 px: list of sections, one line on top, two columns. Below: bottom menu of
   three, tiles. The older screens are not rewritten for the wide layout: a container that stacks cards lays them side by
   side (CSS `:has`).
3. **Where the owner is lives in `history.state`** (`shell/nav.js`). «Back» of the browser, the phone's gesture and
   Telegram's button are one `popstate`: the window closes first, then the section, then the screen.
4. **The first screen asks for its own small answers** (`/api/day`, `/api/sections`, `/api/search-index`), all through the
   existing repos. No model call: the one line is parsed by two regular expressions (a time and a day).

5. **One cache for what is shown** (`data/store.js`, `useApi` reads through it). Data on screen stays while it is asked
   again; every accepted write re-asks what is on screen, so a task looks the same in the plan, the list and the card. A
   change is shown at once, taken back on refusal and offered again (`data/act.js`).
6. **The screens are tested in a real browser** at 1440 and 360 px (`e2e/`), with the API invented by `e2e/mock.mjs`.

## Rejected

- **A router library**: the places are three levels of one screen, `history.state` holds them.
- **One big endpoint for the first screen**: the counts and the search index are slower than the day and are not needed
  to show it.
- **The bot's model parser for the line**: it costs money on every entry; what it adds is a category and a priority, both
  changed later with one press.

## Consequences

A new module appears in both layouts after one entry. A line with a date in words other than «сегодня», «завтра»,
«послезавтра» keeps those words in the title and lands on today.
