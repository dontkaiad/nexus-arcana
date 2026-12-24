# ADR-0060 — Wardrobe changes over MCP, each with undo

- **Issue:** #414, widened by #432, #441, #443 and #452 (related: #394, #410, #413)
- **Status:** Accepted (Nexus side); the consumer is `kai-mcp`, a separate private repository
- **Date:** 2026-12-20
- **Relates to:** ADR-0055 (wardrobe read over MCP), ADR-0050 and ADR-0049 (an agent's write with a journal and undo), ADR-0039 (daily limiter, bearer-only token, route walk test)
- **Code conforms to:** `core/obraz_write.py`, `core/repos/pg_obraz_mcp_repo.py`, `core/repos/obraz_tables.py` (`obraz_mcp_writes`),
  `alembic/versions/e5a7c9b1d346_obraz_mcp_writes.py`, `alembic/versions/b4d6f8a0c2e3_obraz_mcp_writes_more_actions.py`,
  `alembic/versions/f1a3c5e7b9d2_obraz_mcp_writes_target_uncount.py`, `alembic/versions/d8f0b2c4e6a9_obraz_mcp_writes_all_fields.py`,
  `core/obraz_read.py` (look ids, profile keys), `miniapp/backend/mcp_obraz_write_auth.py`, `miniapp/backend/routes/mcp_obraz_write.py`,
  `nexus/handlers/atelier_photo.py` (`on_mcp_undo`), `miniapp/backend/auth.py` and every MCP gate (token separation), `core/config.py`,
  `.env.example`, `tests/test_obraz_mcp_write.py`
- Update this ADR in the same PR that changes what an agent may change in the wardrobe or how a change is undone.
- **Changed by:** ADR-0071 (#492): what the owner is told about a write.

## Context

ADR-0055 lets an agent read the wardrobe. Planning style through an agent then stops at advice: every result (a thing to
buy, a changed plan, a look, a thing put up for sale) still has to be typed into the Atelier by hand.

## Decision

A write gate of its own, `MCP_OBRAZ_WRITE_TOKEN` (≥ 32 characters, owner in `MCP_OBRAZ_WRITE_OWNER_TG_ID`, which must be in
`ALLOWED_IDS`). Reading and writing are different rights: the token equals no other service token, the read token included,
and every other MCP gate refuses it.

| Route (`POST /api/mcp/obraz/write/…`) | What it does | What the undo puts back |
|---|---|---|
| `wishlist` | A wanted thing: name, type, colour, size, why, priority, shop link and price. `trust = ai_generated`. The answer names similar things already there (#410). | Removes the thing, unless it has since been bought or moved by hand (`changed`, 409). |
| `target` | Quantity, spec or note of a live plan target. | The target's previous values. |
| `target/count` | Counts a thing towards a target as a hand link does. | The link as it was, or no link. |
| `target/uncount` (#441) | Takes a counted thing out of a target as a hand removal does: the link stays, marked `excluded`. A thing not counted there is refused (404). | The link as it was. |
| `look` | A look from her things (`item_id`) or words; `trust = ai_generated`. | Removes the look; things stay. |
| `condition` | An owned thing's condition; `selling` with asking price, currency and place. | The previous condition and sale fields. |
| `item` (#432) | A thing she already has: owned, in use, `trust = ai_generated`; the answer names similar things. | Removes the thing, unless it has changed since (`changed`, 409). |
| `item/edit` (#432) | Fields of a thing in any state (name, type, brand, colour, size, material, seasons, notes and the like; `clear` empties a field). #443: every field of the thing itself (`pg_obraz_mcp_repo.EDITABLE_ITEM_FIELDS`), availability, role, care fields, composition, cat risk, purchase date, price and number included; `item` takes the same fields. | The old value of each field changed (and the fixed purchase rate when price, currency or date changed). |
| `item/bought` (#432) | A wishlist thing becomes owned, dated today unless a date is given, with price and size if named. Pays nothing. | Back to the wishlist with its old purchase fields. |
| `profile` (#432) | One profile section: list entries added or removed (exact text), the text replaced. | The section as it was, or no section. |
| `measurement` (#432) | A value of a measure type already in the dictionary, by name; the same type and day replaces the value. #443: with a `unit`, a name not in the dictionary creates the owner's own type. | The old value of that day, or no value; a type this call created goes when nothing else uses it. |
| `target/add` (#432) | A new plan point; a point with the same name and spec is refused. | Takes the point off the plan as a removal by hand does. |
| `look/edit` (#432) | A look's title, scenario, seasons, weather, notes, or its whole formula. | The look and its formula as they were. |
| `item/state` (#443) | Moves a thing to the archive, rejects a wanted one, brings one back. A wanted thing becomes owned only through `item/bought` (`use_bought`, 409). | The previous state, condition and purchase fields. |
| `wear` (#443) | «Надела»: one owned thing (`item_id`) or every owned thing of a look (`look_id`) on a day, today by default, never in the future. A day already marked stays. | Removes only the marks this call made. |
| `link` (#443) | A shop link of a thing: address, shop, price, dates, verdict; `trust = ai_generated`. | Removes the link. |
| `link/edit` (#443) | A link's address, shop, price, dates or verdict; `clear` empties one. | The old value of each field changed. |
| `routine` (#443) | A care routine: name, steps (each text, optionally a thing), schedule, condition, notes; `trust = ai_generated`. | Removes the routine. |
| `routine/edit` (#443) | Name, the whole step list, schedule, condition or notes; `clear` empties one. | The routine as it was. |
| `guide` (#452) | A guide: title, markdown text (line breaks kept, no `<`), tags, category, her thing or routine; `trust = ai_generated`. | Removes the guide. |
| `guide/edit` (#452) | Title, the whole text, tags, category, thing or routine; `clear` empties tags, category, thing or routine. The whole guide is checked as a new one. | The old value of each field changed. |
| `service` (#452) | A master, salon, atelier or clinic: name, page, address, price note, valid until, status, notes; `trust = ai_generated`. | Removes the service. |
| `service/edit` (#452) | Any of those fields; `clear` empties page, address, price note, date or notes. | The old value of each field changed. |
| `undo` | Undoes one change of this token, once, within 7 days. | — |

- The read answer (ADR-0055) carries each look's id and each profile section's key, so the agent can name them.
- Not allowed: deleting anything, paying. The body is strict (`extra=forbid`); text fields are one
  line without < or >, because the owner's message goes to Telegram as HTML. Field limits and choices are the repo's.
- Each action and its journal row (`obraz_mcp_writes`: action, record, `before` snapshot) run in one transaction.
- The owner gets «🪞 Claude …» in Nexus with «↩️ Отменить»; the button and the route call the same `core.obraz_write.undo`.
- 200 changes (#441: one cleanup of cards, plan and looks takes more than 50) and 50 undos per 24 h; refused requests do not count. Logs get the exception type only, the log group the action
  and an id.

## Alternatives considered

- **#432, why widen the list:** with only the first five actions the owner still typed every correction into the Atelier
  by hand, which defeated the point of planning her style in a chat. Each new action keeps the same shape (one record,
  a `before` snapshot, an exact undo); deleting stays out because an undo of a delete would have to recreate rows other
  records point to.
- **#443, why archive and reject instead of delete:** the owner asked for every part of the Atelier to be reachable; a state
  change keeps the row and everything that points to it (looks, plan, wear log), so the undo stays exact. The wear mark and
  a shop link are the agent's own new rows, so their undo removes only those.
- **#441, why 500 a day and not unlimited:** every change still sends the owner a message with an undo button; the cap
  keeps a runaway agent from flooding her chat, while a full pass over every card (about 250 writes) fits in one day.
- **Reuse the read token with a write flag:** a leaked read token would then also change data.
- **A generic PATCH of any field:** too wide for an agent; a narrow list of actions keeps the undo exact and the owner's
  message readable.
- **Write through the Atelier's own routes with a service cookie:** those routes are built for the owner's session and include
  deletes; a separate gate keeps the agent's reach small.

## Consequences

- One additive table and migration, and three migrations that only widen its CHECK on `action` (#432, #441, #443); rollback of the feature is an empty `MCP_OBRAZ_WRITE_TOKEN` and a recreated `nexus`.
- kai-mcp needs tools for these routes under the new token.
