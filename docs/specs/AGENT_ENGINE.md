# The agent engine in `packages/`: the plan of the move (#377, ADR-0083, order, step 2)

A plan, no code moved. Read from `main` on 28 December 2026. `nexus/agent` is still changing: before stage 0 the file table
is read again.

## Where it goes

`packages/heylark-kit/src/heylark_kit/agent/`, the library of ADR-0077. The library imports neither `core` nor a bot,
knows no aiogram, no database and no Russian words of a bot; all of that comes through ports.

## What moves and what stays

| File today | To the library | Stays in the bot |
|---|---|---|
| `brain.py` | `plan`: the loop, calls and input per thought, the last call without looks, looks run and the rest collected, one question per thought, one action said twice written once; wrapping of foreign text; rules that fit a token budget | `SYSTEM`; `is_question`, `reads_as_task`, `as_tasks`, `needed_before_answer`, the word lists; small talk |
| `tools.py` | the strict-schema builder; the sets «looks», «writes», «allowed without the owner's own words» as fields of a tool set | the tools and their descriptions |
| `look.py` | the runner: caps, the cut mark, «cannot look» against «nothing found», keeping a look at client places home | the places and their readers |
| `act.py` | the context of a thought, dispatch with a failed line, journaling of a write, `undo` (newest first, put back what stayed) | `add_task`, `add_note`, `add_to_list`, `remember`, categories, how each kind is taken back, the card of a record |
| `live.py` | the window that joins messages, grouping into thoughts, the guard that returns her words on a failure, the decision «write, ask, old path, keep for later», the answer to the question, «Разобрать», the sweep | `old_by_code`, bare links, `PLACES`, the kinds and their switch, keyboards and the text of replies, faces and reactions |
| `job.py` | the pass «plan only» | its switch and schedule |
| `nexus/repos/agent_repo.py`, `pg_inbox_repo.py` | only the port they satisfy | the tables and SQL |

## Ports

| Port | Methods, after what the code calls today | Nexus gives it from |
|---|---|---|
| `Model` | `ask_tools(messages, system, tools, max_tokens)` → calls, blocks, usage, model, stop reason; «unavailable» | `core/claude_client` |
| `Providers` | a scope for a thought, `keep_home()`, `on_backup()`, `home_only` | `core/llm_fallback`; Arcana: a stub that is always home |
| `Ledger` | `may_run()`, the price of a call | `core/llm_budget`, `core/llm_prices` |
| `Thoughts` | get, move (from → to), written, add_write, take_writes, put_back, rules, offer and take waiting, forgotten, claim_for_plan, set_result, question link | `agent_repo`, `pg_inbox_repo` |
| `Inbox` | thought_of, drain, hold | `nexus/handlers/inbox`, `inbox_repo` |
| `Map` | render, the looks by place code, which places are a client's | `core/module_map` |
| `Tools` | the tool set; `run(ctx, name, args)` → line; `take_back(kind, ref)` | `act.py` |
| `Policy` | system prompt; «goes the old way»; actions fixed after planning; what must be read before an answer; is a question | functions of `nexus/agent` |
| `Channel` | say (text, buttons as data), say in place, react; the voice line by key | aiogram and `core/manner` |
| `Clock` | now; the owner's time zone | `core/location` |

Buttons cross the border as data (`label`, `callback`): the bot builds the keyboard.

## What proves that Nexus behaves the same

1. **The agent tests stay as they are** (`tests/test_agent_brain.py`, `_hands`, `_small_talk`, `_eval`, `_docs`). They fake
   the model at the HTTP client and read the database, so most of them do not care where the code is. They patch `look.run`,
   `look._open`, `brain.plan`, `live._old_path`, `live.WAIT`, `act.parse_buy_text` and `act._haiku_task_category`: these
   names stay patchable in `nexus/agent`, or the patch line is the only change in a test.
2. **A transcript test, added before anything moves** (stage 0): scripted model replies for one thought of each path
   (writes, looks then answer, a question and its answer, old path, no model, failure after a write, undo, «Не туда»,
   «Разобрать»). It keeps every request body sent to the model, every row written and every reply with its buttons. The
   kept file is not regenerated in the pull requests that move code.
   It is `tests/test_agent_transcript.py` and `tests/agent_transcript/`; a deliberate change of behaviour (the prompt, the
   tools, the map, what is written or said) rewrites the files with `AGENT_TRANSCRIPT_UPDATE=1`, as its docstring says.
   `tests/test_agent_transcript_kept.py` seals the files: rewriting them also changes the seal there.
3. **The border test:** `heylark_kit` imports nothing of `core`, `nexus`, `arcana`, `miniapp`.
4. **Tests of the library** with fake ports: the ceilings of a thought, one question, undo order.
5. **The offline evals** (`tests/test_agent_eval.py`) stay green. A paid run of `evals/agent_cases.py` proves nothing the
   transcript does not (the prompt and tools are byte for byte the same) and is not asked for.

## Stages, one pull request each

| # | What | Risk |
|---|---|---|
| 0 | the transcript test on today's code | none |
| 1 | `brain`: loop and ports `Model`, `Providers`, `Ledger`, `Policy` | low: pure, well covered |
| 2 | the look runner and the tool set | low |
| 3 | dispatch, journal of writes, undo | medium: writes |
| 4 | `live`: window, decision, answer, «Разобрать» | the largest: aiogram is cut off here |
| 5 | `job` | low |

After each stage the bot runs on the library. A stage is a plain revert if it misbehaves: no migration, no data.

**Starts when** the second agent no longer changes `nexus/agent` and the kinds it is switching are on.

## Not moved

The prompt, the map, the tools, the actions, the tables, the voice. Arcana writes its own set after stage 5 (the table of
thoughts first): [ARCANA_AGENT.md](ARCANA_AGENT.md).

What the old classifier still does and what would replace it: [CLASSIFIER_REMOVAL.md](CLASSIFIER_REMOVAL.md).
