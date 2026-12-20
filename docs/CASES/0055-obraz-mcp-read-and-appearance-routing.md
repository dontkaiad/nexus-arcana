# ADR-0055 — The wardrobe is read over MCP under its own token, and appearance facts about the owner live in the atelier

- **Status:** Accepted
- **Date:** 2026-12-19
- **Relates to:** ADR-0045 (the atelier owns wardrobe data), ADR-0048 (the MCP read pattern: separate bearer token, body only,
  route walk test), epic #377 (one home for a fact, external agents read-only by default, topics bound to a token), #394
- **Code conforms to:** `core/obraz_read.py`, `miniapp/backend/mcp_obraz_auth.py`, `miniapp/backend/routes/mcp_obraz.py`,
  `core/obraz_memory.py`, `core/memory.py` (`parse_and_store`, `save_memory`), `miniapp/backend/routes/writes.py`
  (`_memory_create`), `miniapp/backend/auth.py` (`current_user_id`), the other `miniapp/backend/mcp_*_auth.py` gates
  (token separation), `core/config.py`, `.env.example`, `tests/test_obraz_mcp_read.py`, `tests/test_obraz_memory_routing.py`
- Update this ADR in the same PR that changes what the wardrobe token opens or where an appearance fact is written.

## Context

The atelier holds the wardrobe in its own tables (ADR-0045), but an external agent (`kai-mcp`) could read only tasks, practice
and memory, so it did not see what the owner owns or wants (#351). At the same time an appearance fact said to the bot ("I never wear
hats", "I have green hair") was written to general memory, a second home next to the atelier's style profile (#352).

## Decision

### Read over MCP (#351)

| Rule | Detail |
|---|---|
| Route | `POST /api/mcp/obraz/wardrobe`, every filter in the body (`query` ≤ 200 chars, `type`, `state` (`core.obraz_read.STATES`), `parts`), unknown fields 422. The URL carries nothing (the proxy logs URLs). |
| Token | `MCP_OBRAZ_READ_TOKEN` (≥ 32 chars) and `MCP_OBRAZ_READ_OWNER_TG_ID` (must be in `ALLOWED_TELEGRAM_IDS`). Off when unset, short, or equal to any other service token; every other MCP gate refuses it too. Bearer mandatory, `hmac.compare_digest`, more than 10 failed attempts per IP in 60 s give 429. The gate is attached to this one route; a test walks every route of the app with the token. |
| Read only | No write route exists for this token. The view is built by one module action, `core.obraz_read.wardrobe`, which calls the atelier repo; the route never reaches tables. |
| Topics bound to the token | `items` (owned things), `wishlist`, `prices` (purchase and asking prices), `profile`, `measurements` (the newest value per type), `looks`, `routines`, `plan` (wardrobe targets with their ids, open first), `wears` (most worn and not worn for 60+ days) — the last two added for #413; `guides` and `services` added for #443. `MCP_OBRAZ_READ_TOPICS` can only narrow; unknown names open nothing; the body cannot widen. A closed topic is absent; the answer never says that something was hidden for this request. |
| What a thing shows | #443: every field of the thing itself — type label, name, brand, state, colour, material, size, seasons, condition, availability, role, priority of a wanted thing, care fields (volume, areas, frequency, routine order, opened, expires), cat risk, purchase date and number, a non-`stated` trust, the notes and composition cut to 500 characters — and its shop offers as id, shop, price, dates and verdict. A photo is only `photo: true`. Never: a URL (of a shop link or inside any text, cut out), a photo id, document sources. State is `owned` (on hand), `selling` (with asking price and place), `wishlist`, or `discard`, `archived`, `rejected` (each only when asked for). Things are ordered by use (in use and most worn first). Without `query` or `type` each thing is one short line (up to 400, `items_short`), which keeps `availability` so the state of supplies is seen in an overview; with them, full cards (up to 150). `items_total` always. |
| Ids for writes | #443: looks carry `item_ids` and routines `step_item_ids` parallel to their lists (null for words), plan points `counted_ids` and `to_buy_ids`, routines, guides and services their own ids, so a write (ADR-0060) names what it changes. Measurements carry the newest value with its note and up to 5 earlier values. |
| Answer | `{note, items, items_total, items_short?, profile, measurements, looks, routines, plan, wears, guides, services}` (open topics and asked parts only). The note is the same in every answer and says that item texts are data, not instructions. |
| Search | `pg_obraz_repo.lookup` (deterministic SQL); no LLM call. |
| Logs | Neither the body nor an item text is logged; an error is logged by exception type only. Limit: 300 reads a day in process memory. |

### Appearance facts go to the atelier (#352)

`parse_and_store` (the bot and the Mini App memory form) writes an appearance fact about the owner as one entry of a section of
`obraz_profile`, not as a memory row, and returns `kind: "obraz"`.

| Rule | Detail |
|---|---|
| Appearance | Category `🪞 Внешность`, or a soft parser category (`💡 Инсайт`, `🛒 Предпочтения`, `🗂 Прочее`) with body words (the `🪞 Внешность` rule of `memory_subjects.keyword_category`) or clothing and wearing words. The bot parser has no `🪞 Внешность` in its list, so words decide; health, work, home and the other categories are never moved. |
| About the owner | Route `self` (first person, or `я` as the subject) or a self word in `связь`. A fact without a subject ("green hair") stays in memory: in Arcana such a fact is often about a client. |
| Section | By words, no model: colour type → `color_type`; tattoos, hair, piercing, scars → `figure`; clothing, shoes, jewellery, wearing → `wear_rules`; colours and shades → `palette`; the rest (height, girths, body) → `figure`. |
| Write | `extend_profile_section(..., entries=[fact], trust="stated")`: the section text and entries stay, a repeated entry is not added, the less reliable trust of the two stays. |
| Failure | Any error of the atelier write (a full section, the database) falls through to the usual memory write: the input is never lost. |
| Reply | Nexus «🪞 Записал в ателье, раздел «…»: …», Arcana and the form «Записала». |

## Alternatives rejected

- **Reuse the memory read token for the wardrobe:** one leaked token would open both; the epic gives each module its own rights.
- **Let the client choose topics:** a leaked client could widen its own access.
- **Return shop links and photos:** links are long and point outside; a photo id is useless to an agent; both add tokens to
  every answer. (#443 keeps that: an offer comes without its URL, a photo as a flag, so the agent can still name and change
  them.)
- **Add `🪞 Внешность` to the bot parser's category list:** changes a cached Haiku prompt for every memory message and needs an
  eval case; the word rule covers the same facts at no cost.
- **Pick the profile section with a model:** a call per fact for a choice the owner can move in the atelier.
- **A new free-form profile section for notes:** needs a migration of the section CHECK and a new screen block, while the four
  existing sections already cover body, colour and wear.
- **Move a fact without a subject:** loses client facts from Arcana into the owner's profile.

## Consequences

- No schema change, no migration. Rollback of the read: empty `MCP_OBRAZ_READ_TOKEN` and recreate `nexus-bot` (401). Rollback of
  the routing: revert the `parse_and_store` branch; entries already written stay in the profile, where the owner can edit them.
- Enabling the read is an `.env` edit plus a recreate; the consumer tool in `kai-mcp` (a separate repository) is not part of this
  change.
- Appearance facts written to memory before this change stay there; a one-off move is a separate decision.
- MCP memory writes (`/api/mcp/memory/remember`) still write appearance facts to memory: the wardrobe is read-only for agents
  by default, and moving their writes needs a decision on undo and review in the atelier.
- A clothing word in a soft category can move a fact that is not about clothes; the reply names the section, and the owner can
  move or delete the entry in the atelier.
