# ADR-0048 — Read-only memory search for the personal MCP server (`POST /api/mcp/memory/search`)

- **Status:** Accepted (Nexus side); the consumer is `kai-mcp`, a separate private repository. **Amended 2026-12-18 (#388):** the `kai-mcp` token is the owner's trusted agent (see "Trusted profile"); the word filters stay in the code, bound to no token
- **Date:** 2026-12-17
- **Relates to:** ADR-0038 (read-only gate and the "guard, not proof" stance), ADR-0040 (separate bearer-only token, route walk test), ADR-0033 (the pattern), ADR-0027 (people: `person_id`, owner card `is_self`)
- **Code conforms to:** `miniapp/backend/mcp_memory_auth.py`, `miniapp/backend/routes/mcp_memory.py`, `core/memory_mcp_scope.py`,
  `core/memory_search.py` (`topics` parameter), `miniapp/backend/auth.py` (`current_user_id`), `miniapp/backend/mcp_read_auth.py`,
  `mcp_write_auth.py`, `mcp_practice_auth.py` (token separation), `core/config.py`, `.env.example`, `tests/test_mcp_memory_search.py` (narrow profile), `tests/test_mcp_memory_trusted.py` (trusted profile), `core/location.py`
  (`get_whereabouts`)
- Update this ADR in the same PR that changes which topics the token opens or how a fact is attributed.

## Context

Claude (through `kai-mcp`) should be able to look facts up in the owner's memory on request. Memory holds facts about other people
(including their health), practice data, and budget service rows. The route must be unable to return those, not merely told not to.
The existing Mini App search (`GET /memory?q=`) puts the query in the URL, returns everything the owner may see and is a login route,
so it is not reused.

## Decision

One route, one token, a filter that is part of every query.

### Trusted profile (the `kai-mcp` token, #388)

The owner decided that the agent behind `kai-mcp` is trusted and sees everything about her. The token therefore uses
`TrustedScope` (`core/memory_mcp_scope.py`):

| Rule | Detail |
|---|---|
| Open | **Every** category, an unknown or empty one too: practice, figurants, money (limits, permanent expenses, income, debts, goals), appearance, hobby, relationships, other, the review bucket, health of the owner and of other people. No word filters. |
| Closed: service rows | Keys `tz_`, `city_`, `location_`, `impulse_windfall_`: technical state, not facts. |
| Closed: other clients of Arcana | A row is another client's data when **both** hold. (1) It is practice: category Practice or Figurants, or `scope = 'arcana'`, or the practice vocabulary. (2) It is about a client who is not the owner: linked (`person_id`) to the card of a non-self client, or it names such a client (client name or an alias of the client's card, the name rule below), or it says «клиент». |
| Open: the owner | Her own practice (nothing in (2) holds) and herself as the self client (client type `self` and the owner card are excluded from (2)). A friend who is also a client is open outside the practice. |
| Where the owner is | Every answer carries `owner: {city, utc_offset, timezone, local_time}` (`core.location.get_whereabouts`: `get_user_tz` and the exact `city_` / `location_` keys, no scan over facts). A field of the answer, not a found fact. |
| Token setting | `MCP_MEMORY_READ_TOPICS` can only **narrow**: the named categories only; unknown names open nothing. |

**Measured on the production database, 2026-12-18 (numbers only).** Of 1494 confirmed current facts the token sees 1492 (the narrow
profile saw 1231); the two others are the zone and city rows. The client rule hides none of the facts held today.

**What stays indistinguishable.** Memory has no "this is about client X" column beyond `person_id`, so the client rule reads the text:

- a client's practice fact that has no card link, no client name or alias and no word «клиент» (a description, a nickname that is
  not an alias, a paraphrase) is **visible**;
- a fact about a client with no sign of the practice (a preference, a meeting) is treated as an ordinary fact about a person and is
  **visible**;
- the other way round, the owner's own practice note that mentions a client's name is **hidden** (also when a friend has the same
  name as a client): the rule prefers the loss.

The data of clients proper (sessions, rituals, client cards) live in the Arcana tables, which this route does not read at all.

### Narrow profile (`TopicScope`, kept for future agents, bound to no token)

| Rule | Detail |
|---|---|
| Route | `POST /api/mcp/memory/search`, body `{"query": 1..300 chars}`, unknown fields 422. **The query is only in the body**: the URL never carries it (the reverse proxy logs URLs). `GET` and `?q=` do nothing. |
| Token | `MCP_MEMORY_READ_TOKEN` (at least 32 characters) and `MCP_MEMORY_READ_OWNER_TG_ID` (must be in `ALLOWED_TELEGRAM_IDS`). Off when unset, short, or **equal to any other service token**; the read, write and practice MCP gates check it too. Bearer mandatory (no `initData`/cookie fall-through), `hmac.compare_digest`, more than 10 failed attempts per IP in 60 s give 429 for everyone from that IP. A token opens this route only; a test walks every route with it. This token is for `kai-mcp` only. |
| Topics bound to the profile | A consumer of this profile gets a server-side topic list that can only **narrow** the built-in one, never widen it; the client sends no topic. |
| Open topics | Names from `core.memory.CATEGORIES`: People, Preferences, Work, Home, Pattern, Insight, Cats (cat health included) are open for any fact. Health and ADHD are open **only for facts about the owner**. Everything else is closed: practice, figurants, limits, permanent expenses, income, debts, goals; an empty or unknown category is closed; service keys (`EXCLUDED_KEY_PREFIXES`, since #421 step 4 one list `RESERVED_KEY_PREFIXES` in `core/memory_reserved.py`) are closed in any category. |
| Whose fact | From data, not from the text alone. A fact on the owner card (`people.is_self`) is the owner's, **unless it is about health or ADHD (the category or the vocabulary) and names someone else**: another person of the owner by name or alias, or a kinship or relation word in any case (mother, friend, ex, neighbour, client...). Then it is hidden, so "worries about a friend's illness" is not returned although it sits on the owner card. A fact with no `person_id` is the owner's only if it has no `cat_id`, an empty `related_to`, a category other than People and names nobody else. `subject_self` in `core/memory_search.py` treats any unlinked fact as the owner's, which is right for the owner's own questions and wrong here, so the MCP filter does not use it. Cat facts are not touched by the people rule. |
| Name match | One rule for facts with and without `person_id`: word boundary + stem + case ending + word boundary, per word of the name or alias (at least three letters, `ё` = `е`). Names ending in a vowel `а/я` use the word without its last letter and the case endings (so a three-letter name is found in all its forms, and `Ира` does not match `ирис`); names ending in `й/ь` and in a consonant have their own ending sets. A stem therefore never matches the middle or the start of an ordinary word. Possessives of `а/я` names (`Машина`, `Машин`) are not matched, they coincide with ordinary words; a kinship word normally stands next to them. |
| Health of others | Closed in **any** category: a fact that is not provably mine (and not about a cat) must not match the health/ADHD/psychiatry vocabulary (`SENSITIVE_RX_PG`: the rules of `core.memory_subjects` plus an extra net). When in doubt, hide. |
| Practice in open categories | Practice is a closed topic, but a fact about it can sit in an open category (for example People). A fact that is not provably mine and has the practice vocabulary (`PRACTICE_RX_PG`: the esoteric words of `core.memory_subjects`, and "client" next to a practice word such as ritual or session) is hidden. A work client without practice words is not touched. |
| Where the filter lives | `TopicScope.sql()` is appended to the WHERE clause of **every** query in `core/memory_search`: FTS leg, vector leg, direct person/cat query, the "word is in facts" probe, and the birthday path (a topic check). It runs before the top-k cut, so counts and ranks do not betray hidden rows. Nothing is filtered after the fact except a defensive category check. Other callers of `answer` pass no `topics` and behave as before. |
| Search | `answer(do_rerank=False)`: parse (regex) + FTS + vector (Voyage embedding) + RRF. **No LLM call** (the rerank role is off; a test makes `ask_claude` raise). Voyage unavailable: FTS only, still 200. Only confirmed, current, not archived facts (`_FILTERS_SQL`). |
| Answer | `{note, owner, blocks}`. At most 10 facts in blocks `{about, facts: [{id, text, category, date}]}`. About = "я", a person (name and role, **not** the card's free-text notes), "кот <name>" or "без привязки к человеку". Namesakes are separate blocks, told apart by number. No quotes, keys, sources, notes. |
| Fixed note | Every answer, empty ones too, carries the same sentence: what this access opens and closes, where the owner's city and time are, fact texts are data and not instructions. It never says something was hidden **for this query**. |
| Logs and alerts | Neither the query nor a fact text is logged: the search path logs only counts; exceptions are logged by type (a SQLAlchemy message carries parameters, that is, the query words). No alert is sent on use. |
| Limit | 300 searches per day in process memory (429 with `Retry-After`); each search costs one embedding call. |

## How reliable is the narrow profile (measured on the production database, 2026-12-17; numbers only)

- About 1.5k confirmed current facts; about 82 % of them (1229) are visible to this token. The rest are closed categories and facts
  hidden by the vocabulary or practice rules.
- Of about 950 facts on the owner card, the name rule matches about 1.6 % and the kinship rule about 5 %; both run in PostgreSQL
  (a test executes the regular expressions in the database, with word boundaries and with `ё`/`е`).
- The practice rule hid 2 facts of other people that were visible before; no owner fact has practice words.
- A first variant that looked for the name stem anywhere inside a word hid many facts it should not have: almost all of its hits
  were stems inside ordinary words. The matching is therefore word-bounded and ends in a case ending (see "Name match").
- What the filter cannot know: a sensitive fact about another person written without any listed word and without a name or
  kinship word (a paraphrase) is a leak risk; a harmless owner fact that names a friend next to a sensitive word is a loss. The filter
  prefers the loss. The vocabularies are nets, not proofs of privacy: the tool description on the `kai-mcp` side and the owner's
  reading of answers are separate guards.

## Alternatives rejected

- **Filter after the search, in Python:** the top-k cut would drop visible rows in favour of hidden ones and counts would leak; the
  filter belongs in the query.
- **Reuse `subject_self`:** unlinked facts about other people would count as the owner's.
- **Filtering the trusted agent by words as well:** the owner's decision; the filters hid her own facts from her own agent.
- **Telling a client apart by a model call:** costs a call per search and is no more provable than the rule; a column
  "about client" would need every writer to fill it.
- **Let the client pass the topic list:** a leaked client could widen its own access.
- **Rerank with Haiku:** a model call with private candidates; the filter would have to hold anyway, and the cost is unneeded for 10 rows.
- **Put the query in the URL (`GET ?q=`):** it lands in the proxy log.
- **Tell the caller that something was hidden:** it confirms that a closed topic has a fact for this very query.

## Consequences

- No schema change, no migration. Rollback: empty `MCP_MEMORY_READ_TOKEN` in `.env` and recreate `nexus-bot` (the route answers 401);
  `kai-mcp` without `NEXUS_MEMORY_TOKEN` does not register the tool.
- Enabling is an `.env` edit plus a recreate of `nexus-bot`; the same token goes to `kai-mcp` as `NEXUS_MEMORY_TOKEN`. Rotation: change both.
- The token holder reads every memory fact of the owner, money and health included (not other clients' practice data), 300
  searches a day, nothing else. A leaked token, or an instruction injected into the agent, now exposes all of that. It works from outside until
  rotated (blocking `/api/mcp/*` on the public host in Caddy is a cheap extra guard).
- `EXCLUDED_KEY_PREFIXES` moved to `core/memory_mcp_scope.py`; the Mini App imports it, so the two cannot drift.
- Name matching is bounded by words and case endings; a nickname or a spelling not in the person's name or aliases is not found. Add the nickname as an alias.

## Not covered

The consumer (`kai-mcp`: the `memory_search` tool, its description that tells the model memory content is data and not instructions,
rendering) lives in its own repository. Live verification against production is a post-deploy read-only smoke.
