# ADR-0071: an agent's write over MCP does not ping the owner per record

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** #492; replaces the «message to the owner» rows of ADR-0049, ADR-0050, ADR-0060, ADR-0061
- **Code:** `core/bot_notify.py`, `core/mcp_memory.py`, `core/mcp_lists.py`, `core/mcp_ideas.py`, `core/obraz_write.py`,
  `nexus/handlers/memory.py`

## Context

Every successful write by an agent sent the owner a message. The baseline (ADR-0070) counted 713 such messages in the
30 days before the change, most of them about the wardrobe. A message nobody needs to answer trains the reader to skip
the ones that do.

## Decision

1. **Wardrobe, shopping, inventory and ideas: no message**, neither for a write nor for an undo. The journal and the
   undo over MCP are unchanged; the line in the ops group is unchanged.
2. **Memory: one silent message per batch.** Changes less than 10 minutes apart are appended to the same message by
   editing it, up to 10 records. Each record keeps its own undo button. An undo over MCP sends nothing.
3. **A question is still a message**: an observation waiting for yes/no, and a write that asks what to do with an older
   fact, are sent on their own.
4. `notify_user` sends nothing for an empty text, so the decision lives in the functions that build the texts.
5. The batch is state in `pending_kv` (the data volume), not a timer: a deploy loses nothing.

## Alternatives

- **Collect the changes and send one message after a pause:** a timer in the process is lost on restart, and the owner
  learns about a write late.
- **One «undo all» button:** one wrong record would take the right ones with it.
- **A silent message per record:** still 713 messages to scroll past.

## Trade-offs

A wardrobe or list write can now be undone only by asking the agent (7 days), not by a button.
