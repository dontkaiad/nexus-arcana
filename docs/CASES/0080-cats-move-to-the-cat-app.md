# ADR-0080: how the cats move to the cat app

Status: accepted, 27 December 2026. Issue #600, stage 4 of epic #415. Builds on ADR-0057 (with its amendments), ADR-0033,
ADR-0059 (domain ownership), ADR-0076 (one interface, two executors), ADR-0079 (one implementation of a task action).
No code at the time of writing.

## Context

Decided on 25 December: facts about cats move to the cat app; the care schedule and care deeds stay in Nexus and are
served over an API; after the move a deed points at a cat by an id of the cat app, without a foreign key.

What holds the cats today (read from `main`):

| What | Where | Goes |
|---|---|---|
| Cards | `cats` | cat app |
| Health | `cat_weights`, `cat_vet_visits`, `cat_medications` (with `task_id` of the reminder) | cat app |
| Facts | `memories` with `cat_id` or the category of cats, with history, review state, block and embedding | cat app |
| Care | `tasks` (`cat_id`, `for_sitter`, `care_label`), `care_periods`, `care_alerts`, `task_completions` | stays |
| Sitter's lists | `sitter_visible`, `sitter_hidden` on list rows | stays |
| Photos | `cats.photo_url`, an address at a file host | the address moves, the files stay where they are |

Since the map of #600 was drawn:

- the gate `core/cats_gate` exists and a test keeps imports behind it; twelve modules still join `cats` in SQL;
- the remaining repositories require an owner (#535);
- «done», «move», «cancel», «edit» and «create» of a task are one implementation in `core/deeds` (#648): the sitter's
  buttons and the health reminders already go through it;
- the feed «what the assistants changed» (#495) shows memory writes, so facts about cats written by an assistant are in it.

Two things the old map did not say:

- the cat app has screens for health and read-only passports, **none to edit a card or a fact**;
- the two apps embed text with different models (the sitter's search over cat facts runs on Nexus's vectors).

## Decision

### One writer at every step

Nexus gets a second executor behind `core.cats_gate`, after the model of ADR-0076, chosen by `CATS_BACKEND`:

- `local` (default): the tables here, as today;
- `frozen`: reads as `local`, every write of a card, a fact or health answers «the cats are moving, send it again in a
  few minutes»;
- `api`: everything goes to the cat app; the tables here are neither read nor written.

There is no step with writes to both sides and no background copying.

After the switch the cats live **only in the database of the cat app**: its backup is from then on the only nightly
copy of them (see the precondition of step 8).

### API

The module API of the cat app follows the Atelier's (`/api/module/v1`): its own read token and write token, one owner,
short timeouts, a write is never retried. «No answer» is never read as «there is nothing».

| Caller → callee | Token | Routes |
|---|---|---|
| Nexus → cats | cats module read | summary (bootstrap), subjects (id, names, status), facts (with block and trust), health and what is due next, feed of assistant writes, export with the list of photos |
| Nexus → cats | cats module write | propose or add a fact, record a weight, visit or course said in a chat, undo by write id |
| cats → Nexus | sitter read (exists) | care schedule (now also «last done» by label, today in `GET /api/cats`), sitter's lists, ask over lists |
| cats → Nexus | care write (exists) | done, postpone |
| cats → Nexus | care period (exists) | the period from the sitters' stay dates |
| cats → Nexus | **cat deeds** (new) | `PUT` and `DELETE /api/module/v1/cat-reminders/{key}` (token `CAT_DEEDS_TOKEN`): the reminder of a visit or a course, through `core/deeds`, idempotent by key |

After the move the card and health tokens of Nexus (ADR-0033 and the cat-health one) are removed.

**The sitter.** Today Nexus filters what a sitter may see. After the move the cat app does: blocks «profile», «care» and
«relations» only, weights and visits only when marked visible, courses unless hidden. The snapshot test of what the sitter
sees (`tests/test_cats_sitter_snapshot.py`) is copied to the cat app with the same data and must give the same answer.

### Memory

The same way as appearance and the Atelier (ADR-0059); no second mechanism. `core/memory_domains.py` gets the domain
`cats`:

- `bootstrap` takes a short summary from the cat app;
- `search`, the bot's agent and MCP take facts from it, filtered and ranked by the core; a domain that does not answer is
  named in `skipped`. A question about what a cat must not eat then says «cannot look there now», never «nothing»;
- `remember` about a cat writes to the cat app, with its id for undo in the same local journal as appearance;
- cleanup cards about a cat are written through the same calls, as Atelier cards are;
- the feed of #495 takes cat writes from the module feed, as it does the Atelier's;
- the owner's export takes `modules/cats.json` and the photo list from the module, as it does for the Atelier; an export
  fails rather than leaves the cats out silently.

Nexus keeps a last-good **read-only** snapshot of cat ids and names, to recognise a cat in a message and to name it on a
task while the cat app is down. Nothing is written to it from Nexus.

A fact keeps its vector: the cat app gets a column of the same size and embeds the sitter's question with the same model.
No re-embedding run.

### When one app is down

| Down | What works | What waits |
|---|---|---|
| cat app | tasks, care schedule, reminders, sitter's lists | reading and writing cards, facts and health: said plainly; words sent to the bot are kept as a note |
| Nexus | the cat app's cards, facts, health, passports; the last schedule it saw | «done» of the sitter is counted and sent later (exists); a reminder of a new visit or course is retried by its key |

### Medicines and reminders: no dose lost or doubled

A reminder of a course is an ordinary task in Nexus. **The move does not touch tasks**, so no reminder is moved,
recreated or cancelled. Two things could break this, and each is forbidden:

- the import copies `task_id` as it is and calls no «sync»: a new reminder is made only when somebody changes a record;
- the switch is not made within an hour of the morning reminder time.

A reminder made before the move has no key, so the first change of its record in the cat app would make a second task
next to it. The switch therefore writes a row of `cat_reminders` (the cat app's key → the existing `task_id`) for every
course and visit that has a task, and the reconciliation checks that none is left without one (step 5 writes the script).

A course past its end date must be closed by a job (before it only opening the screen did it, #674): the job ships
with the reminders API, runs hourly (the day ends at the owner's midnight) and covers both the health records here and,
after the move, the courses known by their keys. The table `cat_reminders` (key → task) makes the same request give one
task. The key is claimed before the task is written; a task left by an attempt that died or half failed is never taken
over: it is closed and made afresh.

## Steps

Each is one pull request. «Kai» and «sitter» say what changes for them.

| # | Repository | Change | Kai | Sitter | Check | Way back |
|---|---|---|---|---|---|---|
| 1 | Nexus | the gate takes every read of `cats` (the twelve joins) | nothing | nothing | boundary test with an empty join list; full tests | revert |
| 2 | Nexus | cat-reminders API and its table, hourly job for finished courses (#674), migration drops the foreign key of `tasks.cat_id` | a finished course stops reminding by itself | nothing | API tests (same key twice gives one task); migration down and up | revert; the downgrade restores the key |
| 3 | cats | tables, module API with both tokens, export back to Nexus; nothing reads them | nothing | nothing | contract tests on fictional data | revert |
| 4 | cats | screens to edit cards and facts (on before the switch), behind a flag that is off | nothing | nothing | component tests; screenshots | flag |
| 5 | both | dump from Nexus, import into the cat app, reconciliation script; dry run only | nothing | nothing | the report below, on real data, numbers only | nothing was written |
| 6 | Nexus | `ApiCats`, `CATS_BACKEND` (`local`), memory domain `cats`, feed and export through the module | nothing while `local` | nothing | the contract tests run on both executors | revert |
| 7 | cats | the sitter's view from its own tables, behind a flag; a command compares it with the Nexus answer | nothing | nothing | zero differences on imported data | flag |
| 8 | both | **the switch**, only after «go apply»; the cats tab of the Mini App becomes a link | edits cats in the cat app; the bot and assistants work as before | nothing | reconciliation, sitter comparison, one reminder per active course | the procedure below |
| 9 | both | not earlier than 7 days after: removal | nothing | nothing | full tests, export has the cats | restore from the dump of step 8 |

### The switch (step 8)

Before step 8 is asked for, one thing is checked and shown: the dump of the cat app's database is **encrypted**,
**arrives on the owner's Mac** and **restores together with the new tables** (row counts compared). Without it there is
no switch.

1. The switch script reads `care_periods` and the dates of the sitters' visits itself and **refuses to run** when a
   period is going on or starts within the next seven days; nobody is asked for dates. Not near the morning reminder.
2. `CATS_BACKEND=frozen`. Dumps of both databases.
3. Export, import, reconciliation. Any difference: `local` again, nothing else has changed.
4. Cat app flags on (sitter from its own tables, editing screens), Nexus `api`.
5. Sitter comparison against the answer saved in step 2.

Back after the switch: `frozen`, export from the cat app into the Nexus tables, reconciliation, `local`, flags off. The
reverse export is written and tried on test data in step 3.

### Reconciliation

Run before and after; prints numbers only; any difference stops the step.

| What | Compared |
|---|---|
| Every table of the cats | rows, set of ids, hash of the business columns row by row |
| Weights | count and sum of grams per cat |
| Visits | count per cat, per kind and status |
| Courses | the list of active ones with dates, times per day and `task_id`, row by row |
| Reminders | every active course has exactly one live task with its `cat_id`; the number of tasks and the highest task id do not change |
| Facts | count per cat, block, review state and «current»; embeddings present |
| Photos | every address opens; size and SHA-256 equal |
| Sitter | the whole answer, field by field |

### Removal (step 9)

Tables `cats`, `cat_weights`, `cat_vet_visits`, `cat_medications`; cat facts in `memories` and the column `cat_id` there;
subjects of kind cat; routes `/api/cats*` and `/api/cat-health*` and their two tokens; `miniapp/frontend/src/cats/`;
the `local` executor, `core/cats.py`, `core/cat_health*.py`, `core/sitter_cat_care.py`. A dump stays.

## Dependencies

- #648: step 2 starts after it is closed (its guard test on writes to `tasks` must accept the new routes, which write
  only through `core/deeds`). Nothing in `core/deeds` changes here.
- The ADR-0057 amendment also gives the cat app the needs for food and litter among purchases. It is **not** part of this
  move: #677.

## Alternatives rejected

- **Write to both for a while.** Two writers for one fact; which one is right after a failure is unknowable.
- **Facts stay in core memory, the cat app reads them.** Decided against on 25 December.
- **The cat app creates reminders itself.** Time and reminders belong to the core.
- **Queue Nexus writes while the cat app is down.** A second store of the same data; a plain refusal loses nothing.
