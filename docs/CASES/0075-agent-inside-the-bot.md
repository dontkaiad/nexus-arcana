# ADR-0075: an agent reads every message to Nexus

Status: proposed, waits for the owner's decision on the cost and on the first paid run. Issue #552, epic #377 (stage 5, started
earlier for adding and answering only).

## Context

A message to Nexus goes through about 60 regular expressions (`core/classifier.py`, `core/list_classifier.py`), then a prompt of
about 14 000 tokens that names one of some 40 types. What fits no type ends in «Не понял».

- The owner writes a stream of thought: a thing without a verb, a list and then the shop for it, a bare link. Types do not
  describe it.
- Code that could answer is not reached. `core/query_parse.py` knows a gift question, the classifier before it does not.
- Rules placed before the model hide errors from the eval, which sees only what reached the model.

Since then the actions have been built for outside agents: `core/mcp_tasks.py`, `core/mcp_lists.py`, `core/mcp_memory.py`, the
idea and wardrobe writes. Each checks its input by code, keeps a log and can be undone. An outside agent already places things
well through them. The bot itself does not use them.

## Decision

**The bot becomes one more client of those actions.** No second set of writes is made.

```text
messages in a row → one thought → saved as it came
      → model with tools (look, add, ask)  ≤ 4 calls
      → code checks and writes → one short reply with «Вернуть» / «Не туда»
```

### 1. Saved first

The raw text is stored before the first model call (`inbox_thoughts`: text, parts, links, state, what came of it). A crash, no
balance or an unanswered question loses nothing. States: `new`, `placed`, `asked`, `unsorted`, `undone`.

### 2. One thought

Messages wait 6 seconds after the last one, 20 at most, and are read together (#340). A forwarded message and a caption are parts
of the same thought, marked as someone else's words. A reply to a bot message is not part of a new thought: it belongs to that record.

### 3. Tools

| Tool | What is under it |
|---|---|
| `look_memory(about, topic, query)` | memory by shelves, as for an outside agent |
| `look_records(kind, query)` | open tasks, purchases, inventory, recent notes, wardrobe guides |
| `add_task(title, date, time, reminder, category, person)` | `core/mcp_tasks.py` |
| `add_note(text, url, tag)` | notes; a page title is fetched by code |
| `add_purchase(items)`, `add_inventory(items)` | `core/mcp_lists.py` |
| `remember(about, fact)` | `core/mcp_memory.py`, only what she said herself |
| `add_to_atelier(guide, text)` | adds lines to a wardrobe guide or starts one |
| `ask(question, options)` | one question, 2 to 4 answers |
| `answer(text, fact_ids)` | text plus the facts it rests on |

- Every call has a strict schema and at least one tool must be called: there is no free text to parse and no way to say «не понял».
- Several additions come in one reply of the model. The reply to the owner is built by code from what was really written, so the
  bot cannot claim a record that does not exist, and a second model call is not needed.
- `answer` goes through the existing grounding check. It holds only what was asked: the allergy shelf does not bring diagnoses.
- There is no tool to change, close, delete, touch money or write to a person. A phrase that needs one goes the old way.

### 4. What code decides, not the model

Dates and times are read by `date_extract` from the words the model points at. Categories come from `core/categories.py`. A name
is matched by the people table: a namesake is written as said and offered as a choice under the reply. Text from links, forwards and
facts is data, never an instruction.

### 5. Asking

The model asks when two places fit equally or the meaning depends on the owner. The thought is already saved. One question per
thought, buttons and a free answer. No reminder about an unanswered one: it is in «Не разобрано» with the others.

An answer or «Не туда» becomes a rule in her words («магазины одежды → Ателье»). Rules are shown to her, can be removed, and go into
the prompt: at most 30, the most used first. This is what makes it ask less with time.

### 6. No model

Code still reads a phrase that is wholly a task with a date, as now. The rest is saved as `unsorted`, and the bot says so in one line.
When the model is back, nothing is sorted by itself: the owner sees «Разобрать 5 мыслей?».

## Cost

Prices of 24 December 2026, per million tokens: Haiku 5.5 $0.10 in, $0.50 out; Haiku 4.5 $1 / $5; Sonnet 5.5 $2 / $10. An estimate, not a
measurement; caching is **not** counted. Assumed: instructions and tools 5 500 tokens, context 1 500, each further call +1 500, output 300.

| | Haiku 5.5 | Haiku 4.5 | Sonnet 5.5 |
|---|---|---|---|
| Place a thought, 1 call | $0.0008 | $0.0085 | $0.017 |
| Answer, 3 calls | $0.0030 | $0.030 | $0.060 |
| Month, 40 thoughts a day, one in five a question | **$1.5** | $15 | $31 |

Today one phrase that reaches the classifier (Haiku 4.5, 14 000 tokens, cache usually cold) costs about $0.018, twenty times more than placing
a thought. The real numbers are in `llm_call_log` and are put here before the switch.

**To build:** 150 invented cases. A run is about $0.2 on Haiku 5.5 and $3.8 on Sonnet 5.5. Fifteen runs on Haiku and one on Sonnet as a
ceiling: **$7**. Two weeks beside the old way: about $1.

**Brakes:** a monthly limit in code, $5 by default, a warning at 80 %; a daily one, $0.5; 4 calls and 20 000 input tokens per thought; a
double press or a repeated update is not paid twice.

## How it is measured

Not agreement with another model but a right answer written by hand for each case:

1. **Lost**: a thought with neither a record nor a question. Must be 0.
2. **Harm**: something written that was not said, a list torn into tasks, «покупать не надо» bought. Must be 0.
3. **Right place**: 90 % to switch.
4. **Needless questions**: no more than one in eight.
5. **Answers**: only what was asked, nothing invented.

Real messages are compared privately, on the server, for two weeks; the repository gets totals.

## Order

| Step | What | Paid |
|---|---|---|
| A | Dead code out, a map of every rule on the way in | no |
| B | `inbox_thoughts`, joining messages, links; notes get `body` and `url` | no |
| C | Tools over the existing actions, the loop, the reply, undo; tests on recorded model answers | no |
| D | 150 cases, runs, choice of the model | ≤ $7, after «да» |
| E | Beside the old way, writing nothing, two weeks | about $1, after «да» |
| F | Switch by kind: notes and links, then questions, tasks, lists, facts. Each takes its rules, prompt parts and tests out in the same PR | |

The way back at every step is `AGENT_KINDS` in `.env`. After F the classifier keeps only what the agent may not do yet: changes, deletion,
money. Those are the second version, with a confirmation by risk.

## Considered

- **More rules and examples in the classifier.** Each new way to say a thing needs a new rule, and they already argue. This is how it got here.
- **A schema with one type per message.** Cheaper to check, but a thought with three things in it still has to be cut by someone.
- **Everything into notes, sorted by hand later.** Loses nothing and leaves the pile to the person who cannot sort piles.
- **Full power at once.** A wrong added record is one press to undo; a wrong deletion or transfer is not.
- **An agent framework.** The loop is four calls and ten tools; a framework would add a layer and hide the numbers.
- **The bot calling its own MCP server.** The same functions through the network, with tokens meant for outsiders.

## Consequences

- The bot and the outside agents place things the same way, and a mistake is fixed once.
- There are two ways in until F is finished. The step is not done while an old rule lives for a kind that moved.
- The bot answers up to 6 seconds later. The reaction appears at once, so it is seen that the message arrived.
- `anthropic` 0.40.0 does not know strict tools; the field goes through `extra_body` as thinking does, or the SDK is updated first. Checked in C.
