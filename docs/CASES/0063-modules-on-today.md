# ADR-0063: One Today screen over many modules

- **Status:** Accepted; the contract is a draft until the first module (the Atelier) is connected
- **Date:** 2026-12-22
- **Changed 2026-12-28:** the care steps are drawn in the «Ателье» section only, not on the day (the owner: it draws the eye away
  from the plan). The contract, the tick through Nexus and the queue stay as written
- **Changed 2026-12-28, later:** the care also stands in the plan of the day and of the week as cards, see «Cards in the plan»
- **Relates to:** ADR-0057 (clients leave the monorepo), ADR-0059 (one home per domain), ADR-0025 (offline write queue),
  ADR-0043 (reminder engine), epic #377 (harness), epic #415
- **Code:** first module, the care steps: `miniapp/backend/routes/today_modules.py`, `miniapp/frontend/src/shell/ModuleSteps.jsx`, `core/atelier/care_day.py`; the offline queue holds a tick on 424

## Context

The owner's apps each know something about her day: the cat app knows that food runs out, the Atelier knows the care steps
for the evening, the job-hunter agent has cards waiting for a decision, Arcana has a spread to finish. Opening five apps to
learn what to do now does not work, above all with ADHD. Copying this data into Nexus gives two truths: a step ticked in one
place stays open in the other.

ADR-0059 answers who owns the facts. This one answers how the owner sees and does the work of every module in one place.

## Decision

1. **Nexus is the brain and the one screen; a module is the home of its data.** Today asks every live module what it has for
   the day and shows it next to the core's own tasks.
2. **A tick on Today is written in the module.** Nexus passes the action on and shows the module's answer. It keeps no state
   of a module's item. A tick made in the module's own app is seen on Today the same way.
3. **One contract for all modules:**
   - *read*: the items of a day. An item has an id, a kind (`task`, `steps`, `purchase`, `decision`; extensible), a title, a
     time or a part of the day or neither, the steps with their state when there are any, the actions it accepts, and a
     link that opens it in the module;
   - *act*: item id, step id when there is one, the action (`done`, `undo`), the day it is for, and an idempotency key. A
     double tap or a retry counts once.
4. **Kinds decide the look, not the module.** Nexus draws a kind it knows; a new module needs no new screen code. An unknown
   kind is drawn as a title with a link.
5. **A pile is one line.** Many cards to review come as one `decision` item with a count and a link («N cards to review»),
   never as N lines. The module's own screen is where they are worked through.
6. **A module that does not answer never breaks Today.** Its last known items are shown with their time, a tick waits in the
   queue (ADR-0025) with its day and key, and the rest of the screen works. A module has a short timeout.
7. **Agents use the same contract** through the core, with the audiences of their token. Items of Arcana carry no client
   data outside Arcana.
8. **A module works alone.** Its own app and its other users (the cat sitter) do not depend on Nexus.
9. **A new module** is a row in `domains` (ADR-0059), a token and these endpoints.

## Cards in the plan

A long list of steps on the day drew the eye away from the plan; a card is one line of the plan, with its hour and its length.

- **Nothing is copied.** The cards are built from the module's answer each time they are drawn: «Уход: утро» holds every routine of
  the morning, «Уход: вечер» every other one of the day, and the steps are their subtasks. A routine changed in the module is
  changed in the plan. The week asks for seven days in one request (`POST /plan` of the module).
- **An item may say how it stands:** `card` (a card of its own, like changing the linen), `time`, `minutes`, `about` (`cats` gives the
  colour of the cats). All optional: without them the morning stands at 11:00, the evening at midnight, ten minutes each.
- **What belongs to the daytime has no card:** those are rules for the whole day, not a deed.
- **A card is moved for one day only.** Nexus keeps the hour in `pending_kv` for the care day it was moved on; the module hears
  nothing, and every other day stands at the usual hour. This is the only thing Nexus keeps about an item, and not its state.
- **The day of the care ends at four.** Till then the evening of yesterday stands over the hours of the new day.
- A card is marked with the name of its module and does not ring.

## Alternatives rejected

- **Repeating tasks in Nexus with the steps as subtasks.** The steps differ from day to day, so every change of a routine would have
  to be written twice, and a tick would live in two places.

- **Copy module items into core tasks and sync.** Two writers of one state; repeats, snoozes and undo would have to be kept
  equal on both sides.
- **Links only.** Honest and cheap, but the owner still has to visit every app for a two-second tick.
- **Embed the modules' pages.** Five designs and five loading states on one screen, and nothing can be sorted by time.

## Open

- Who sends reminders of a module's items. The owner is not happy with notifications as they are; this is decided together
  with their review. Until then a module keeps its own, and an item must not be announced twice.
