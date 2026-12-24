# ADR-0061 — The Nexus inventory and shopping list over MCP: read and add, with undo

- **Issue:** #429 (shopping: #461)
- **Status:** Accepted (Nexus side); the consumer is `kai-mcp`, a separate private repository
- **Date:** 2026-12-20
- **Relates to:** ADR-0060 (wardrobe changes over MCP, the same journal-and-undo shape), ADR-0050 (ideas over MCP), ADR-0039
  (daily limiter, bearer-only token, route walk test)
- **Code conforms to:** `core/mcp_lists.py`, `core/repos/pg_nexus_lists_mcp_repo.py`, `core/repos/lists_table.py`
  (`nexus_lists_mcp_writes`), `alembic/versions/c7e9a1b3d5f2_nexus_lists_mcp_writes.py`,
  `alembic/versions/f1c3e5a7b9d2_nexus_lists_mcp_writes_shopping.py`, `miniapp/backend/mcp_lists_auth.py`,
  `miniapp/backend/routes/mcp_lists.py`, `nexus/handlers/lists.py` (`on_mcp_lists_undo`), `miniapp/backend/auth.py` and every
  MCP gate (token separation), `core/config.py`, `.env.example`, `tests/test_mcp_lists.py`
- Update this ADR in the same PR that changes what an agent may do with the lists or how an addition is undone.
- **Changed by:** ADR-0071 (#492): what the owner is told about a write.

## Context

An agent can go through a box of things with the owner and reach a clear result («keep these cables, this switch, these SD
cards»), but the result still has to be typed into «Списки → 📦 Инвентарь» by hand, one line at a time. The inventory is what
keeps her from buying the same thing twice, so it is worth filling from the conversation where the decision was made.

## Decision

A gate of its own, `MCP_LISTS_TOKEN` (≥ 32 characters, owner in `MCP_LISTS_OWNER_TG_ID`, which must be in `ALLOWED_IDS`). The
token equals no other service token, and every other MCP gate refuses it.

| Route (`POST /api/mcp/lists/…`) | What it does |
|---|---|
| `inventory` | The live inventory (`list_type = инвентарь`, not archived), newest first; a part of the name narrows it. |
| `inventory/add` | 1..30 new rows: name, quantity, category, location, note. A name already in the live inventory (case and runs of spaces ignored, also within the batch) is skipped and returned in `skipped_existing`. |
| `shopping` | The open shopping list (`list_type = покупки`, not bought, not archived), newest first; a part of the name narrows it (#461). |
| `shopping/add` | 1..30 new rows: name, quantity, category, note, optional priority (`можно_потом`, `важно`, `срочно`). A name already on the open list is skipped; a bought or archived row is not a duplicate (#461). |
| `undo` | Undoes one addition of this token, once, within 7 days: removes the rows it created; a row the owner has changed since (`updated_at` moved) stays. All changed → `changed`, 409; nothing left → `gone`. |

- Narrow on purpose: no change or delete of an existing row, only the inventory and shopping types (no Checklist), no Arcana.
  (#445: the Arcana inventory is reachable under the practice token instead, ADR-0040, with the same journal; the lists undo
  route only undoes `inventory_add` and `shopping_add` rows, the practice one only `arcana_inventory_add`.)
  Categories are the Nexus ones from `core.list_manager.LIST_CATEGORIES`; practice categories and barter are refused (barter
  never lives in `nexus_lists`). Default category «💳 Прочее»; `remind_days` follows `REMIND_DEFAULTS` as a hand addition does.
- The body is strict (`extra=forbid`); text is one line without < or >, because the owner's message goes to Telegram as HTML.
- The rows and their journal row (`nexus_lists_mcp_writes`: the ids created) are written in one transaction. Nothing new →
  no journal row, no message, the call does not count towards the daily limit.
- The owner gets «📦 Claude добавил в инвентарь (N): …» (shopping: «🛒 Claude добавил в покупки (N): …») in Nexus with «↩️ Отменить» (the first 15 names, then a count); the
  button and the route call the same `core.mcp_lists.undo`.
- 50 additions and 50 undos per 24 h; refused requests do not count. Logs get the exception type only; the log group gets the
  action, an id and a count, never a name.

## Alternatives considered

- **Reuse the ideas or wardrobe token:** a leaked token of one domain would then write into another.
- **Go through the bot's free-text parser (`core.list_manager.add_items`):** it calls an LLM and asks back in the chat; the
  agent already has clean fields, and a parser in the middle can only lose them.
- **An undo per row:** one addition is one decision in the conversation; one button for the batch matches how it was made,
  and rows she has touched since are kept anyway.
- **Updating a row whose name already exists (adding to its quantity):** silently changing her own rows is exactly what the
  narrow channel avoids; the agent gets the skipped names and can tell her.

## Consequences

- One additive table and migration; rollback of the feature is an empty `MCP_LISTS_TOKEN` and a recreated `nexus`.
- kai-mcp needs tools for these routes under the new token.
