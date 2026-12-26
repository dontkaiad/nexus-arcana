# Memory: facts about the owner

## What lives here

Facts about her: tastes, health, allergies, how to talk to her. Not here: time zone and city (`owner_settings`), budget plan
(finance), codewords of the practice (Arcana), things she owns (lists).

## Shelves

Topics and sections of a subject (the owner, a person, a cat). «Restrictions» and «communication» are what every answer needs. «tools» (setup, where things live): her own agents only.

## Where it is

- `memories`: `fact_text`, `subject_id`, `section_id`, `status_id`, `review_status`, `is_current`, `is_archived`, `valid_to`, `replaces_id`, `user_id`
- `fact_sources`, `memory_proposals`: where a fact came from; guesses waiting for a yes
- Service: `nexus` (Mini App in the same process), `arcana`. Reads: `core/memory_look.py`, `core/memory_bootstrap.py`, `core/memory_shelf.py`. Writes: `core/memory_write.py`, `core/memory.py`, `core/mcp_memory.py`.
- Her looks live in the Atelier, not in `memories` (`core/memory_domains.py`; its undo list: `data/memory_atelier_writes.db`).
- What assistants wrote, and its undo, in one feed: `core/assistant_writes.py` over `mcp_memory_writes`, `mcp_note_writes`, `nexus_lists_mcp_writes`, the appearance list and the Atelier's journal. Routes: `miniapp/backend/routes/assistants.py`. Tasks have no journal yet (#661); Arcana is left out.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=memory (shelf, query), place=limits, place=talk; writes with `remember`.
- Code: `core/memory_bootstrap.py:build`, `core/memory_look.py:search`, `core/memory_shelf.py:count_map`.

```sql
SELECT id, fact_text FROM memories
WHERE user_id = :owner AND review_status = 'confirmed' AND NOT is_archived AND is_current
  AND (valid_to IS NULL OR valid_to > CURRENT_DATE)
ORDER BY id DESC LIMIT 20
```

## Traps

- An old fact stays in the table: take only current ones (`core/memory_current.py:current_sql`).
- Old columns of `memories` (`category`, `person_id`, `scope`) are on the way out: a test counts new uses.
- Data of clients is closed to outside agents. No secrets: `core/memory_secrets.py` refuses them on every write.

## Full spec (only to change the model)

[MEMORY.md](../specs/MEMORY.md), [ADR-0058](../CASES/0058-memory-model.md)
