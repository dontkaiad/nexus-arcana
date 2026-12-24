# ADR-0049 — Write to Memory and undo for the personal MCP server (`POST /api/mcp/memory/remember`, `/undo`)

- **Issue:** #380 (epic #377)
- **Status:** Accepted (Nexus side); the consumer is `kai-mcp`, a separate private repository. **Amended 2026-12-18 (#388):** writing follows the trusted profile of ADR-0048
- **Date:** 2026-12-18
- **Relates to:** ADR-0048 (open topics and "whose fact", the read side of the same memory), ADR-0039 (write gate, daily limits, alert to the log group), ADR-0040 (bearer-only token, route walk test), ADR-0027 (people, `person_id`, the `pending` review state), ADR-0005 (memory storage)
- **Code conforms to:** `miniapp/backend/mcp_memory_write_auth.py`, `miniapp/backend/routes/mcp_memory_write.py`, `core/mcp_memory.py`,
  `core/repos/pg_mcp_memory_repo.py`, `alembic/versions/f2b4c6d8e0a1_mcp_memory_writes.py`, `core/memory_mcp_scope.py` (topics, vocabularies),
  `core/bot_notify.py` (`notify_user`), `nexus/handlers/memory.py` (undo button), `miniapp/backend/auth.py` (`current_user_id`),
  `miniapp/backend/mcp_read_auth.py`, `mcp_write_auth.py`, `mcp_practice_auth.py`, `mcp_memory_auth.py` (token separation),
  `core/config.py`, `.env.example`, `tests/test_mcp_memory_write.py` (issue #380, narrow profile), `tests/test_mcp_memory_trusted.py` (#388), `core/budget.py` (written facts are not limits)
- Update this ADR in the same PR that changes what MCP may write to Memory or how a write is taken back.
- **Changed by:** ADR-0071 (#492): what the owner is told about a write.

## Context

ADR-0048 lets Claude (through `kai-mcp`) read the owner's memory. The next step is to let it **save** a fact the owner said herself ("remember that ...") and to take it back. The text was already understood by the agent, so Nexus does **not** call an LLM: it checks the fields, finds the person or the cat itself and writes. The existing paths are not reused as they are: `parse_and_store` calls a model and asks follow-up questions in the chat, the Mini App routes are login routes and write wider than needed.

## Decision

Two **new** routes under a **separate** write token. The read token (ADR-0048) opens neither of them, and the write token opens no read route.

| Rule | Detail |
|---|---|
| Routes | `POST /api/mcp/memory/remember` and `POST /api/mcp/memory/undo`. Everything is in the body, nothing in the URL (the reverse proxy logs URLs). A test walks **all** routes of the app with the write token and fails if anything else answers differently from a request without the header. |
| Token | `MCP_MEMORY_WRITE_TOKEN` (at least 32 characters) and `MCP_MEMORY_WRITE_OWNER_TG_ID` (must be in `ALLOWED_TELEGRAM_IDS`). Off when unset, short, or **equal to any other service token**; every other gate (cats read, sitter lists, care, cats write, booking service, MCP read, write, practice, memory read) rejects this token. Bearer mandatory (no `initData`/cookie fall-through), `hmac.compare_digest`, more than 10 failed attempts per IP in 60 s give 429 for everyone from that IP. |
| Topics bound to the token | Every category is writable (`TrustedScope`, ADR-0048): practice, money, appearance, hobby, relationships, other, health of anybody. The review bucket "check the author" is not a category to write into. The optional server-side `MCP_MEMORY_WRITE_TOPICS` (CSV of names) can only **narrow** that. The client sends the category, never the list. |
| Limits | In process memory, sliding 24 h: 50 writes and 50 undos per day (429 with `Retry-After`; refused requests do not count). |
| Body of `remember` | `fact` (1..300 characters, one line, no control characters, no `<` or `>`: the text goes into a Telegram message with HTML parse mode), `about` (1..80: "я", a person's name or alias, a cat's name or alias), optional `person_id` or `cat_id` (not both; to choose between namesakes), optional `category` (a name from the writable list, with or without the emoji). `extra=forbid`: anything else is 422. |
| Closed topics | Data of another Arcana client: the same predicate as the search (practice and a client) → 422 `client_data`, nothing written. An unknown category is refused with 422 `closed_topic`. Service keys cannot be produced: the key is built by code. |
| Who | **"я" / "меня" / "Кай"** (the words of `core.memory_routing`) → the owner card, saved at once (`confirmed`), health and ADHD included. **Another person:** `pg_people_repo.resolve_mention`, the same rule as the import and the bot (amendment, #389; `about` and the fact text are read together, `core/name_mentions.py`): a bare first name that several cards bear is ambiguous even when one card's alias matches it, and a name of several words matches as a whole phrase (otherwise the cards sharing a word come as candidates). Exactly one match → saved at once, **except health of another person**. Namesakes (more than one match, also a person and a cat with the same name) → nothing is written, 409 `ambiguous_person` with candidates `{type, id, name, role}`; the agent asks the owner and repeats with `person_id`/`cat_id`. Unknown name → nothing is written, 404 `unknown_person`; **no card is ever created** through this token. A given `person_id`/`cat_id` is accepted only if it is among the matches of `about` (so another owner's id, a rejected card and the owner card itself are not accepted). **A cat:** exactly one match → `cat_id`, category Cats, block `unsorted` (closed to the sitter; there is no model to pick a block). The weight, visit and medicine tables are not touched. |
| Health of another person | `review_status = 'pending'`, for the trusted agent too (owner's decision, #388): the owner sees it in the card for review, search does not return it until then; status in the answer: `pending`. Two ways in: a fact **about another person** with the vocabulary `SENSITIVE_RX_PY` or the Health/ADHD category; a fact **about "я"** that is about health AND names another person (name or other name of a card, or a kinship word). The second is the criterion of the read filter of the narrow profile, one SQL expression for both (`names_others_health` in `core/memory_mcp_scope.py`). Observations (`propose`) are always `pending`. |
| Key and repeat | The key is built by code, as for chat facts: `person_<id>_<type>_<hash8>` for people and the owner (type by `guess_fact_type`, hash of the normalized text), `cat_<id>_<type>_<hash8>` for cats (`cat_fact_key`). A repeat of the same fact finds the row by key and **updates** it, it does not add a second one. `source = 'mcp'` (the column is free text; the spec lists `manual`, `auto` and now `mcp`). |
| Default category | Another person: People. A cat: Cats. The owner: the keyword category of `core.memory_subjects` if it is writable (so a health fact is filed under Health), otherwise Preferences. |
| Answer | `{id, undo_id, status: saved|pending, about, category, updated}`. `about` is "я", "Name (role)" or "кот Name". **The text of the fact is not returned.** Errors carry `{code, message}`. |
| Message to the owner | After an undo through the route she gets "↩️ Claude отменил запись в памяти #id" (no text). After a write Nexus sends the owner "🧠 Claude запомнил: <fact> → <about>" (a pending fact is marked "на проверке") with the button "↩️ Отменить". The text goes only to her private chat (HTML-escaped). `notify_user` got an optional inline keyboard for this. Failure to send never fails the write. |
| Log group | One line in the same format as the other Claude actions (`kai-mcp` header, topic `TG_LOG_THREAD_KAIMCP`): the **type and the id** only ("записал в память #id", "отправил на проверку #id", "отменил запись #id"). No text, no name, no category. |
| Logs | Neither a fact text nor the answer is logged. An exception is logged by its **type** (a SQLAlchemy message carries the parameters, that is, the fact). The index task uses its own wrapper that logs the type only. |

**Reserved categories are not written (amendment, #389).** The budget and the code-word dictionary read some categories (`ORDINARY_FOR` in `core/memory_reserved.py`, formerly `ORDINARY_INSTEAD` in `core/memory_subjects.py`, moved in #421 step 4). A write that names one is accepted and stored under the ordinary category given there; the answer carries the stored category. The client-data check runs on the named category, before the change. A money note therefore never appears among budget rows.
written facts (`person_…`, `cat_…`), so limits, income and debts are still changed only by the finance flows.

## The journal and undo

A row of the shared `memories` table cannot say "written through MCP" for an **updated** fact (the upsert overwrites `source`) or hold its previous text, so each write leaves a row in a small table `mcp_memory_writes` (owner, `memory_id` with `ON DELETE CASCADE`, `op` = `created` | `updated`, the text written, a snapshot of the previous state for an update, `created_at`, `undone_at`). The write and its journal row are **one transaction**; the shared upsert opens its own connection, so the MCP path has its own small transactional write (the same columns and the same embedding reset).

| Rule | Detail |
|---|---|
| What can be undone | Only a journal row of **this owner**, not undone, younger than **7 days**. Someone else's id and an unknown id look the same: 404 `not_found`. After 7 days: 410 `expired`. |
| New fact | The row is archived (`is_archived`), so every read path, the card and search stop seeing it. Writing the same fact again afterwards creates a fresh row (the lookup ignores archived ones). |
| Updated fact | The columns the update touched (text, category, scope, source, related, current flag, review status, person and cat links, cat block) are restored from the snapshot, the vector is reset and re-indexed. |
| Edited since | If the text of the row is no longer the text this write left (the owner or a bot edited it), the undo is refused with 409 `changed_since` and nothing is changed: it must not wipe a later edit. |
| Twice | The second undo of the same write answers 200 `already_undone` and changes nothing. |
| One function | `core.mcp_memory.undo_write` is called by the route and by the button handler in the Nexus bot. The button answers with the same outcome words (done, already, expired, changed). The owner id of the button is the person who pressed it (`call.from_user`), so a button in a forwarded message does nothing for anyone else. |

## Alternatives rejected

- **Reuse `parse_and_store`:** it calls a model, asks questions in the chat and may create people; the agent has already understood the text.
- **Create the card of an unknown person:** a name the owner never typed would become a card with a status the owner did not choose; refused, the agent asks the owner.
- **Keep the undo information in the memory row only (`source = 'mcp'`):** enough to archive a new fact, not enough to restore an updated one, and it cannot tell "edited since".
- **Keep the undo information in the SQLite pending store:** the record must be consistent with the write and survive a restore of the database; the journal lives with the data.
- **Write health of another person confirmed for the trusted agent:** the owner keeps the review: it is a fact about somebody else, typed by a model.
- **Let the agent pick the cat block:** the block decides what the sitter sees; a model's guess must not widen that.

## Consequences

- One migration (new table, nothing existing changes). Rollback: empty `MCP_MEMORY_WRITE_TOKEN` in `.env` and recreate `nexus-bot` (the routes answer 401); `kai-mcp` without `NEXUS_MEMORY_WRITE_TOKEN` does not register the two tools.
- Enabling is an `.env` edit plus a recreate of `nexus-bot`; the same token goes to `kai-mcp` as `NEXUS_MEMORY_WRITE_TOKEN`.
- The token holder can add up to 50 facts and undo up to 50 per day, in any topic, about the owner, existing people and existing cats; nothing else. A leaked token works from outside until rotated.
- A fact text is free text typed by a model. The owner sees every write in her chat at once, with a button, and every write is in the journal for seven days.
- A pending fact (health of another person, or an observation, ADR-0050) stays out of the answers of `memory_search` until the owner confirms it.

## Not covered

- Creating people or cats, editing or deleting facts, confirming a pending fact, writing another client's data: out of scope on purpose.
- The consumer (`kai-mcp`: tools `memory_remember` and `memory_undo`, their descriptions) lives in its own repository. The descriptions tell the model to save only what the owner said herself or asked to remember, never its own conclusions and never text from letters, pages or files, and to ask the owner before writing about a person when the name is ambiguous.
