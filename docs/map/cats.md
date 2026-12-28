# Cats

## What lives here

The cats: weight, vet visits, medicines, what they eat and must not. Facts about a cat are in Memory with the cat as the subject.
Care chores are tasks with `cat_id`.
Supplies live in the cat app (#677): the purchases show what is due, read live (`core/cats_gate/__init__.py:supplies`).

## Shelves

Food and dislikes, health (weights, visits, medicines), care for a sitter.

## Where it is

- `cats`: `name`, `aliases`, `status`, `user_id`
- `cat_weights`: `grams`, `weighed_on`
- `cat_vet_visits`: `visit_on`, `next_due`
- `cat_medications`: `name`, `dose`, `starts_on`, `ends_on`
- `cat_reminders`: `key`, `cat_id`, `task_id`, `ends_on` (which task a reminder of the cat app is; `core/cat_reminders.py`) The move (ADR-0080): `scripts/cats_move.py`, `core/repos/pg_cats_move_repo.py`.
- Service: `nexus`, `arcana`. Reads: `core/repos/pg_cats_repo.py`, `core/repos/pg_cat_health_repo.py`, `core/cat_health.py`. Writes: `core/cat_health.py`, `core/cat_health_chat.py`.

## How to look

- The agent of the bot: `look` place=cats (about).
- Code: `core/cats_gate/__init__.py:gateway`, `core/repos/pg_cats_repo.py:resolve_cat`.

```sql
SELECT c.name, w.weighed_on, w.grams FROM cats c JOIN cat_weights w ON w.cat_id = c.id
WHERE c.user_id = :owner ORDER BY w.weighed_on DESC LIMIT 20
```

## Traps

- «Does not eat» is a ban on food although its kind is a dislike (`core/memory_map.py`).
- A sitter sees only rows marked visible: `sitter_visible`, `sitter_hidden`. `cats.photo_url` is an address: the file is in the export only with `--media`. Hosts and server paths are not here.
- The rest of Nexus reaches the cats only through `core/cats_gate` (a test fails otherwise): they are going to move out (ADR-0080). No SQL names `cats`: it joins `cards_sql`. `CATS_BACKEND` picks the executor: local, frozen, api.

## Full spec (only to change the model)

[SITTER_LISTS.md](../specs/SITTER_LISTS.md), [CARE_FOR_SITTER.md](../specs/CARE_FOR_SITTER.md)
