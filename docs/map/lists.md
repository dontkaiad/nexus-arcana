# Lists: purchases, inventory, checklists

## What lives here

What to buy, what there is at home, checklists of a task. The stock of the practice is a table of its own. Not here: money
spent (finance), wardrobe and care (Atelier): cosmetics and hygiene said to a list go there (`core/atelier/care_list.py:place`).

## Shelves

Purchases, inventory, checklist; categories from `core/categories.py`.

## Where it is

- `nexus_lists`: `name`, `list_type`, `status`, `category`, `quantity`, `store`, `group_name`, `task_id`, `user_id`
- `arcana_inventory`: `name`, `category`, `quantity`, `user_id`
- `nexus_lists_mcp_writes`: what an agent added, for undo; `item_names` keeps what was added (Nexus lists only)
- Service: `nexus`, `arcana`. Reads: `core/repos/pg_nexus_lists_repo.py`, `core/repos/pg_nexus_lists_mcp_repo.py`. Writes: `core/mcp_lists.py`, `nexus/handlers/lists.py`, `arcana/handlers/lists.py`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=purchases and place=inventory; writes with `add_to_list`.
- Code: `core/mcp_lists.py:list_shopping`, `core/mcp_lists.py:list_inventory`, `core/mcp_lists.py:add_shopping`.

```sql
SELECT name, category, quantity, list_type, status FROM nexus_lists WHERE user_id = :owner ORDER BY id DESC LIMIT 20
```

## Traps

- Barter checklists and practice supplies are in `arcana_inventory`, never in `nexus_lists`.
- «Бьюти» is a category of money only. What the Atelier did not take stays in the list as «Прочее».
- A new category is added in `core/categories.py`, not invented at the call site.

## Full spec (only to change the model)

[LISTS.md](../specs/LISTS.md)
