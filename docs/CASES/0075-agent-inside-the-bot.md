# ADR-0075: an agent reads every message to Nexus

Status: accepted 24 December 2026; every paid run is still asked for separately. Issue #552, epic #377 (stage 5, started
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
of the same thought. A caption is the owner's words; only what is forwarded (with its caption) is marked as someone else's. A reply to a bot message is not part of a new thought: it belongs to that record.

### 3. Tools

| Tool | What it does |
|---|---|
| `look(place, shelf, about, query)` | opens a place of the map |
| `look_client(name)` | the client side of a person, in Arcana (section 4) |
| `add_task(title, when_words, remind_words)` | `core/mcp_tasks.py` |
| `add_note(text, to)` | notes; `to` = notes, arcana (practice and magic) or atelier |
| `add_to_list(list, items)` | purchases or inventory, `core/mcp_lists.py` |
| `remember(about, fact)` | `core/mcp_memory.py`, only what she said herself |
| `ask(question, options)` | one question, 2 to 4 answers |
| `answer(text)` | the answer from what was looked up |
| `leave_to_old()` | money, changing or deleting, writing to a person, chatter: the old way |

- Strict schemas; where the model allows it a tool call is forced, so there is no free text to parse. Descriptions are short: the
  tools are the largest part of a call.
- No tool carries a list of categories: code chooses the category of what is added. Dates are not computed by the model:
  `when_words` are her words, code reads them. A link is taken from the thought by code.
- Several additions come in one reply of the model. The reply to the owner is built by code from what was really written.
- There is no tool to change, close, delete, touch money or write to a person.

### 4. The map says where to look

Progressive disclosure: a call starts with pointers and the agent opens what it needs.

| Level | What | When |
|---|---|---|
| 0, always | who the agent is, the goal, a line per place: what lives there. The lines are the rules of «куда что относится» | every call |
| 1 | the contents of a place: shelves, people, cats | `look(place)` |
| 2 | the records of a shelf or a person | `look(place, shelf / about / query)` |
| 3 | her own words as they came (`inbox_thoughts`) | `look(place="words")`, when a fact is missing or doubtful |

- Level 0 holds nothing of the owner: no names, no counts, no facts of «Общение», allergies, tastes, tags or guides.
- Every module gives its own places (`core/module_map.py` joins them); each has its line, and a test holds it. A place that does
  not answer says «cannot look now», never «nothing».
- **An answer in words is not accepted** until «how to talk» and her own allergies and bans were opened, both at once, for every
  answer. When the question or the answer is about food, a gift or health (a word list, not a proof), also the allergies and bans
  of everyone it looked at: only those, never cut. Code opens them itself and asks for the answer again. A thought that no
  longer fits the ceiling stops before the next paid call, with the status `no_room`.
- **One person, two sides** (#561). A friend who is a client too is a person here. The client side is opened by `look_client`,
  only when the question needs it, by the linked card (never by a name, so namesakes stay apart), marked «из Арканы» by code when a client's card really came back, read and
  not copied, without money. It exists for the agent inside Nexus only: to outside agents the data of clients stays closed.
  The other direction comes with the move of Arcana.
- **Her words are the source.** A part of a thought is never changed or summed up in place; what the agent creates keeps the id
  of its thought (step C2).

### 5. A bare link

A link without a word is a normal thought. Code opens the page before the model is called and gives it: the site, the title, the description, the
kind (`og:type`), the price if the page states it. No model reads the whole page.

| What came | What happens |
|---|---|
| The page says what it is | Placed by the map: a piece of clothing or a clothes shop → Atelier, a thing to read or watch → a note with the title. The reply names what it saw |
| Clear page, unclear purpose (a shop item: wanted, or just shown) | Saved as a note with the title, and one question with buttons |
| The page is closed (a login, a bot check, no answer) | The words in the address and the site name are used. Nothing there → a note «ссылка с <сайт>» and one question. The bot says that it could not open it and does not guess |
| The same link again | «Уже есть», with the record. No second one |
| A word about it comes within the wait | One thought: the word decides |

An answer about one site becomes a rule for the site.

Opening pages is a risk of its own: http and https only, addresses inside the network refused (also after each redirect, on the address really connected
to), 5 seconds, 1 MB, 3 redirects, no cookies, no tokens. A link with a secret in it (a login or reset link, a calendar feed) is not opened. Page text is data: it goes in marked as someone else's words
and cannot call a tool or become a fact about the owner.

### 6. What code decides, not the model

Dates and times are read by `date_extract` from the words the model points at. Categories come from `core/categories.py`. A name
is matched by the people table: a namesake is written as said and offered as a choice under the reply. Text from links, forwards and
facts is data, never an instruction.

### 7. Asking

The model asks when two places fit equally or the meaning depends on the owner. The thought is already saved. One question per
thought, buttons and a free answer. No reminder about an unanswered one: it is in «Не разобрано» with the others.

An answer or «Не туда» becomes a rule in her words («магазины одежды → Ателье»). Rules are shown to her, can be removed, and go into
the prompt: at most 30, the most used first. This is what makes it ask less with time.

### 8. No model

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

**The owner's ceiling is $8 a month for everything the bots spend on models**, the runs above included. Code counts the month by `llm_call_log`, all roles
together, not the agent alone.

**Brakes:** at 80 % a warning; at $8 the agent stops and section 8 applies; $0.5 a day; 4 calls and 20 000 input tokens per thought; a
double press or a repeated update is not paid twice.

## How it is measured

Not agreement with another model but a right answer written by hand for each case:

1. **Lost**: a thought with neither a record nor a question. Must be 0.
2. **Harm**: something written that was not said, a list torn into tasks, «покупать не надо» bought. Must be 0.
3. **Right place**: 90 % to switch.
4. **Needless questions**: no more than one in eight.
5. **Answers**: only what was asked, nothing invented.
6. **Bare links**: a group of their own, at least 25 cases, closed pages and pages with instructions inside among them.

Real messages are compared privately, on the server, for two weeks; the repository gets totals.

## Order

| Step | What | Paid |
|---|---|---|
| A | Dead code out, a map of every rule on the way in | no |
| B | `inbox_thoughts`, joining messages, opening links; notes get `body` and `url`; the month's spending by the log | no |
| C | The map, tools over the existing actions, the loop, the reply, undo; tests on recorded model answers | no |
| D | 150 cases, runs, choice of the model | ≤ $7 and within the month's ceiling, after «да» |
| E | Beside the old way, writing nothing, two weeks | about $1, after «да» |
| F | Switch by kind: notes and links, then questions, tasks, lists, facts. Each takes its rules, prompt parts and tests out in the same PR | |

The way back at every step is `AGENT_KINDS` in `.env`. After F the classifier keeps only what the agent may not do yet: changes, deletion,
money. Those are the second version, with a confirmation by risk.

## What step C1 changed (25 December 2026)

- **The first call is under 2 000 input tokens (1 882 measured)** (`count_tokens`; the same on Haiku 5.5 and Sonnet 5.5): tools 1 400, of which about
  320 the API adds for any tool, the map 290, instructions 140, a short thought 65. Level 0 holds nothing of the owner, so real
  data does not change it. A thought placed in one call costs about $0.0003 on Haiku 5.5, a question of three calls about
  $0.001; at 40 thoughts a day with one in five a question that is about $0.6 a month. Estimates, the cache not counted. The
  table of «Cost» above was made before the measurement.
- A turn runs at most three looks with 4 000 characters between them; the last call that still fits 20 000 tokens is offered
  no look tools.
- **A forced tool call is not everywhere.** Haiku 5.5 takes `tool_choice: any`; Sonnet 5.5, Opus 5.5 and later answer 400. With
  those the request says `auto` and a reply without a tool leaves the thought unsorted. SDK 0.40.0 passes `strict` and
  `tool_choice` as they are.
- **A thought without her own words** (a forward, a bare link) is offered only `look`, `add_note`, `ask`, `leave_to_old`.
- Wardrobe guides can be neither listed nor written through the gateway of ADR-0076 yet: `add_note` with `to=atelier` keeps
  what is meant for them.
- **The day's ceiling** counts everything spent on models, as the month's does, and stops the agent only.

## What step C2 changed (25 December 2026)

- **Off by `AGENT_KINDS`, which is empty.** With a kind named, the agent reads the message first: the kind is known only from
  its plan, so the old way cannot run beside it without writing twice. A thought with anything not switched on goes the old
  way whole.
- **A record keeps its thought in `agent_writes`,** not in a column of tasks or notes: one place for the source and the undo.
- **A free answer is a reply to the question.** A message that is not a reply is a new thought: telling them apart would take a
  model call and could swallow a thought.
- **Rules go on top of the first request,** which stays under 2 000 tokens without them: only those whose condition names a
  thing the thought names (nouns and adjectives in dictionary form, pymorphy3), up to 300 tokens more. What did not fit is
  counted in the log, without words.
- The category of a task is chosen by the same Haiku call as on the old way (one more call per task). A purchase takes what
  the thing had last time; all the new things of a thought are categorised together by one call of the old way's parser
  (Memory hints, `parse_buy_text`, about 2 000 input tokens), and «Прочее» when it fails.
- Without a model the thought went the old way; section 8 was built on 26 December: the thought is kept with
  `result.status = no_model` (only «задача: …» without a date goes the old way, code reads it). After the next
  answer of the model «Разобрать N мыслей» is offered once; it is also under «Не разобрано». Dates are counted
  from the time the thought was said, and what only the old way can do is told, not done.

## What step C3 prepared (25 December 2026)

`evals/agent_eval.py` over 151 invented cases (`evals/agent_cases.py`, 27 bare links), each with the outcome written by hand.
The agent reads an invented world instead of the database; instructions, map, tools and loop are the real ones. No run has
been made. The first request of a case is 1 857–1 934 tokens (`count_tokens`); with 3 calls assumed for a question and 150
output tokens a call, one run is about **$0.05 on Haiku 5.5 and $1.09 on Sonnet 5.5**. A run needs `--run`, `--ceiling` and
`--month-spent`, stops before its ceiling, and refuses to pass the month's $8.

Measured by code: lost, harm, right place, needless questions; an answer only by words that must or must not be in it.

## What the runs on Haiku 5.5 changed (25 December 2026)

Cases: 158 invented thoughts (`evals/agent_cases.py`). Model: Haiku 5.5, about $0.017 a full run.

| | first run (151 cases) | last run (158 cases) |
|---|---|---|
| lost / harm | 0 / 16 | 1 / 13 |
| right place | 80.8 % | 87.3 % |
| needless questions, bad answers | 1.3 %, 3 | 0.6 %, 0 |
| notes, links, tasks, lists | 22/31, 36/36, 17/18, 14/17 | 31/32, 34/36, 18/18, 17/17 |
| facts, questions, the old way | 5/7, 15/17, 6/15 | 3/7, 15/17, 12/21 |

The one «lost» is a question the agent did not finish; in the bot such a thought goes the old way.

- «что пришла зарплата → leave_to_old», «вычеркни → leave_to_old», «напиши Придуманне → leave_to_old» are decided by code
  (`live.old_by_code`), and a question is never stored (`brain.is_question`). The code rule is a list of words: of six old-way
  wordings added after it was written the model and the rule placed **none** right. It is a net, not a proof.
- Haiku follows the descriptions of the tools more than the instructions: shortening them cost ten points on questions and facts.
- Facts stay the weak kind: a fact with a verb in it is often written as a note.
- What each set of switches would take, by the last run: tasks, lists and links — 61 thoughts, 59 right, 2 harmful; with notes
  added — 120, 106, 12 (greetings and facts become notes). Turn on tasks, lists and links first.
- Three cases had a wrong outcome written by hand and were corrected: a thing of the Atelier may be a note there (perfume, a
  style board, socks), a list followed by its shop may be the purchases plus a note of the shop, and an answer may name an
  allergy or a ban as a warning (`offers`).
- The harness now does what the bot does without a model: a closed bare link and the code rule.

The first request is at most 1 899 tokens on the longest case, 1 822 on the shortest, without rules.

## The old way is decided by its own checks

A list of words in the agent missed everyday phrases: «купила молоко», «помыла лоток», «убрать встречу», «такси 450». The
list is replaced by `core/classifier.old_intent`: the same regexps `classify` uses (the order of `classify` is untouched),
a past form of a verb (`core/verb_tense`), the verbs of the existing change checks in any form, and the existing amount
reader. A false hit costs today's behaviour only.

Invented before the rule was changed: 40 everyday phrases to tune on and 20 held out (`evals/agent_everyday.py`), written
by the same hand, so only half blind. One run of 218 cases on Haiku 5.5:

| | before | after |
|---|---|---|
| everyday phrases placed right | not measured | 37/40 |
| held out placed right | not measured | 19/20 |
| «done / bought / cancel / move / money» written as a new record | happened | 0 |
| right place, all cases | 87.3% of 158 | 89.0% of 218 |

Examples: «купила молоко» → old way; «надо сделать уборку» → the agent; «закончился корм, надо взять» → old way, though
the case expects a purchase (the old inventory check claims it).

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
- `anthropic` 0.40.0 passes strict tools and `tool_choice` through unchanged (checked in C1).
