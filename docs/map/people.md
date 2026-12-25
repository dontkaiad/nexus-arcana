# People

## What lives here

A card per human: friends, family, the owner herself; birthdays, accounts. Facts about a person live in Memory with that
person as the subject. The client side of the same human lives in Arcana and is linked, not copied.

## Shelves

One person is one card; namesakes are two cards.

## Where it is

- `people`: `name`, `aliases`, `birthday`, `relation`, `notes`, `is_self`, `status`, `user_id`
- `person_accounts`: `platform`, `external_id`, `username`
- Service: `nexus`, `arcana`. Reads: `core/repos/pg_people_repo.py`, `core/people_links.py`. Writes: `core/repos/pg_people_repo.py`, `core/people.py`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `look` place=people (about); the client side only by `look_client`.
- Code: `core/repos/pg_people_repo.py:resolve_mention`, `core/repos/pg_client_links.py:clients_by_person`.

```sql
SELECT id, name, relation, birthday FROM people WHERE user_id = :owner ORDER BY name LIMIT 20
```

## Traps

- Never match a client to a person by name: only by the linked card (`clients.person_id`).
- A name may match several cards: tell them apart by the number, do not merge.
- `core/auth_grants.py` has a `people` table of its own (names by telegram id, in the auth database): another thing.

## Full spec (only to change the model)

[MEMORY.md](../specs/MEMORY.md), [CLIENTS.md](../specs/CLIENTS.md)
