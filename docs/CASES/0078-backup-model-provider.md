# ADR-0078: a backup model provider for the Nexus agent

Status: accepted 26 December 2026 by the owner; the paid run and the switch to `auto` are asked for separately. Issue
#644, epic #377 (stage 2).
`auto` was switched on in production on 26 December 2026 by the owner's decision.

## Context

When Claude is not available (an outage, an empty balance, a rejected key) the agent keeps the thought and writes
nothing. The project already holds a key of a second provider, used for speech.

## Decision

Claude stays the main provider; OpenAI is the backup, `gpt-6-luna`.

- **A layer under `ask_tools` and `ask_claude`** (`core/llm_fallback.py` decides, `core/llm_openai.py` speaks). The shape
  of a call stays that of Claude; callers do not change. A third provider is one more module in `BACKUPS` and a model in
  `core/models.BACKUP_MODELS`.
- **Closed by default.** A call may leave Claude only inside `llm_fallback.allowed()`, opened by the Nexus agent: the plan
  of a thought (`brain.plan`) and the two category calls of its writing. A role alone does not open it: `parse` is shared
  with Arcana. The repeat check of Memory reads old facts and stays on Claude.
- **Client data stays on Claude.** A look at the client side of a person, at Arcana or at the booking keeps that thought
  at home; on the backup those looks are refused and the mark «есть сторона клиента» is not told. A thought with a
  forwarded message is planned on Claude only: it may be a client's words. No rule is made from such a thought, since a
  rule goes into later prompts.
- **Known limit:** a task or a note made earlier from a forwarded message is an ordinary record. A later thought on the
  backup that opens tasks or notes sends its title.
- **Switch on:** 429, 5xx, timeout or a broken connection after the usual retries, an empty balance, a rejected key. Any
  other 4xx is our bug and does not switch.
- **The old way knows Claude only.** While Claude is left alone, a thought planned on the backup that would need the old
  way waits under «Разобрать N мыслей» instead.
- **Only before the first write** of a thought. The plan writes nothing, so it may move between two calls.
- **Back by itself:** Claude is left alone for 5 minutes after an outage, 30 after billing or auth, then the next real
  call tries it. No probe is paid for by itself.
- `LLM_PROVIDER` = `claude` (default) | `auto` | `openai`.
- Neither answers: the thought waits under «Разобрать N мыслей», as before.
- One log (`llm_call_log`), one ceiling ($0.5 a day, $8 a month) for both. One alert to the log group on switching and
  one on return; the bot says nothing about it.

## What goes to the second provider

In backup: the owner's message, the instructions and the map, and what the agent opens for that thought: facts of Memory
(hers, about people and cats), tasks, purchases, inventory, notes and her earlier words. Her own words may name a client:
that goes with them. Cards, readings, rituals and bookings of clients do not. Speech to text already goes there.

By the provider's documentation (26 December 2026, developers.openai.com/api/docs/guides/your-data): API data is not used
for training unless opted in; abuse-monitoring logs are kept up to 30 days; requests are sent with `store: false`.

## Model and price

`gpt-6-luna` (developers.openai.com/api/docs/models/gpt-6-luna): $0.10 input, $0.01 cached input, $0.125 cache write,
$0.50 output per million tokens, the price of Claude Haiku 5.5. Function calling with strict schemas; in Chat Completions
only with `reasoning_effort: none`. A run of `evals/agent_eval.py` (218 cases) is estimated at under $0.10; a month of the
agent at about $0.6 on either provider (40 thoughts a day, ADR-0075), so in `auto` the backup costs what the outages are.

## Considered

- **A router service or an agent framework.** One more dependency and one more party that sees the words.
- **A local model.** The server cannot hold one that places thoughts well.
- **Every role at once.** Client data would follow.
- **The Responses API.** It keeps state by default and needs reasoning items passed back; four calls with reasoning off
  need neither.
- **An SDK of the second provider.** One endpoint over `aiohttp`, as speech to text is called already.
