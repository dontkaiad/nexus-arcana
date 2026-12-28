# ADR-0083: Arcana runs on the same agent engine

Status: **accepted**, 28 December 2026. Step 1 of the order (practice actions behind the door) is in `main`; the engine
and the agent are not built. The owner's answers are at the end.
Epic #377 (the decision: no classifiers, one engine for both bots), #415 (Arcana becomes its own module).
Inventory of today: [ARCANA_AGENT.md](../specs/ARCANA_AGENT.md).

## Context

Arcana routes a message by a prompt that names one type of 25, with rules before and after it and about twenty waiting
dialogs. The owner decided that both bots run on one agent. ADR-0057 keeps Arcana a module of its own: its own
repository and database, working without Nexus.

## Decision

### 1. One engine in the library, two sets of everything else

«The same agent» is a shared engine in `packages/` (ADR-0077), not an import of `nexus/agent`.

| In the library (`heylark_kit.agent`) | In each bot |
|---|---|
| the loop: calls and input per thought, looks run, the rest collected | the system prompt; the voice is lines said by code (`core/manner.py`) |
| the order «saved as it came → read → written → one reply», the window that joins messages | the table of thoughts and its repository |
| checks every tool call passes: strict schema, lengths, someone else's words cannot call a write | the tools and their actions |
| «Вернуть» / «Не туда»: what a written thing must give back to be taken back | the journal of writes and the undo of each action |
| the spend ceiling: asks a ledger before a paid call, stops the thought | the ledger (the call log) and the limits |
| «may this leave Claude» as a flag, closed by default | the map: places and what a `look` opens |

The library gets ports (model call, store, ledger, clock); it imports neither bot. The engine is taken out of
`nexus/agent` after the Nexus agent has taken the remaining kinds, not before.

### 2. Arcana's tools and map

Tools: `look`, `add_work`, `write_grimoire`, `add_to_list` (practice stock and purchases), `remember`, `ask`, `answer`,
and drafts that always end in a preview: `draft_reading`, `draft_ritual`, `draft_client`. Money, deleting and changing
have no tool: they stay buttons.

Places of the map: clients, readings, rituals, works, grimoire, stock, practice money, memory. A line per place, no data.

### 3. Clients' data goes to Claude only

Arcana never opens `llm_fallback.allowed()`: no call of its agent may leave Claude (ADR-0078). Speech to text already
goes to the second provider, names said aloud included: an exception, see «Decided by the owner», 4.

### 4. Not without a confirmation

A preview or a button, never the model alone: saving a reading or a ritual; creating, merging or choosing between two
clients; anything of money (payment, debt, barter, payout); writing supplies off; deleting or archiving; any message to
a person; «сбылось / не сбылось». Written at once with «Вернуть»: a grimoire entry, a work, a purchase, a fact the owner
said herself.

### 5. Without the model

The thought is already saved. Nothing is guessed: one line in the bot's voice and «Разобрать N мыслей» when the model is
back. Buttons, `/list`, `/works`, reminders and the grimoire menu work without it.

### 6. Arcana as a module of Nexus

The contract of ADR-0063, as the Atelier and the cats have it.

| Arcana gives | |
|---|---|
| «дела на сегодня» | works due today and booked readings: time and a title with no client name (a title that matches a client becomes «работа по практике»), a link |
| «отметить сделано» and undo | by item id with an idempotency key; a work that needs a step report answers «open in Arcana» |
| questions about the practice | read-only: counts, grimoire, stock, the owner's own works. The client side of a person only when the Nexus thought is held on Claude, as today |

| Arcana needs from Nexus | Without Nexus |
|---|---|
| the owner's time zone (asked in the background, the last one kept, as the cat app does) | its own `/tz` |
| nothing for reminders: it keeps its own engine (ADR-0057) | the same |
| people: an optional link from a client to a person | its own clients; the link is empty |
| the general task of «это бытовое» | the button is not shown |

### 7. One door for practice actions, now

Each action is one function that checks the owner, writes, journals and can be taken back (the shape of `core/deeds`).
Callers reach them only through `core/arcana_gate`, as the cats through `core/cats_gate`: at the move the executor behind
the door becomes a client of the Arcana API and callers stay. Done for the grimoire, works, practice stock, clients,
readings and rituals; what each still lacks for the agent is in [ARCANA_AGENT.md](../specs/ARCANA_AGENT.md).

## Cost

An estimate, not a measurement; prices of `core/models.PRICES`, the per-thought figures of ADR-0075 on Haiku 5.5
($0.0008 to place, $0.003 to answer). Caching is not counted.

| Messages a day, one in five a question | A month |
|---|---|
| 15 | about $0.6 |
| 40 | about $1.5 |

Interpreting cards and reading photos cost as today and are not in this. The real numbers of the month are in
`llm_call_log` and are read before the switch. Scenarios: `evals/arcana_cases.py`; one run of them (54) is about $0.06 on
Haiku 5.5 and $1.3 on Sonnet 5.5 (estimate; not run).

## Order

1. **Done.** Practice actions behind the door.
2. The engine into `packages/`, Nexus moved onto it with no change of behaviour.
3. Arcana: thoughts saved, the agent in «plan only» beside the router, compared on the scenarios.
4. Kind by kind, as Nexus was switched, in the order of ARCANA_AGENT.md (grimoire first, readings last). Then the
   router, `deterministic_intent` and the rules are removed.

## Alternatives rejected

- **Arcana imports `nexus/agent`.** It could not leave the repository, and every change of Nexus would be its change.
- **A second engine of Arcana's own.** Two ceilings, two undo, two sets of the same bugs.
- **One bot for both.** The practice has its own data, voice and later other practitioners (#355).

## Decided by the owner (28 December 2026)

1. **Money of the household and everyday tasks said to Arcana** go to Nexus with a button, as tasks today. Arcana does not
   write them itself.
2. **One common ceiling** for both bots for now: what the engine costs in real use is not known yet. Arcana gets its own
   log and ceiling after a month of its agent, and before it leaves the repository (#787).
3. **Without the model** the explicit «в гримуар: …» is written by code at once. Everything else waits as a kept thought.
4. **Voice in Arcana stays** with the second provider for speech to text. The owner does not say clients' names in
   readings. This is an exception to section 3 for speech only: the text goes on to Claude alone.
5. **A new client named in a reading** is not created by the bot: it asks with a button.
