# Arcana before the agent: what it does through messages today (#377, ADR-0083)

Read from the code on 28 December 2026. `A/` = `arcana/handlers/`. «Common» = one action for both bots; «practice» =
Arcana's own.

## How a message is routed today

1. «в гримуар» about the words just asked about (`A/intent_resolve.handle_to_grimoire`).
2. A reply to a bot message: barter words, then an edit of that record (`A/barter_prompt`, `A/reply_update`).
3. A photo: a client photo, else a reading (`A/client_photo`, `A/sessions.handle_tarot_photo`).
4. Spell correction (a model call), then the waiting dialogs below, in the order of `A/base.route_message`.
5. `deterministic_intent` (starts with «ритуал / расклад / сеанс»), else `ROUTER_SYSTEM` (one word from the model), then
   rules over the answer: a place of practice, the tense of the verb (`core/verb_tense`), «is it practice at all».
6. No type: four buttons «Не поняла».

## Actions

| Action (router type) | Code | Nexus has it | Common or practice |
|---|---|---|---|
| Create a client (`new_client`) | `A/clients.handle_add_client`, collecting mode | no (Nexus has people) | practice; the human is common |
| Client's dossier (`client_info`) | `A/clients.handle_client_info` | reads it: `look_client` | practice |
| Debts of clients (`debt`) | `A/clients.handle_debts` | own debts, other data | practice |
| Client photo | `A/client_photo` (`/client_photo`) | no | practice |
| Reading, done (`session_done`), from text, voice or photo | `A/sessions.handle_add_session`, `handle_tarot_photo` | no | practice |
| Find past readings (`session_search`) | `A/sessions.handle_session_search` | no | practice |
| Interpret cards (`tarot_interp`) | `A/sessions.handle_tarot_interpret` | no | practice |
| Edit a saved reading (reply, button) | `A/sessions.correct_triplet_by_id` | edit by reply: yes | practice |
| Ritual, done (`ritual_done`) | `A/rituals.handle_add_ritual` | no | practice |
| Reading or ritual, planned (`*_planned`) → a work | `A/works.handle_add_work`, `A/work_preview` | tasks (`core/deeds`) | common shape, own table |
| Work done (`work_done`), with a step report for a ritual | `A/works.handle_work_done`, `A/work_report` | task done | common shape |
| Open works (`work_list`, `/works`) | `A/works.handle_works_list` | `/tasks`, `/today` | common shape |
| Reschedule, drop from a reminder | `A/work_reminder_kb` | same for tasks | common (engine shared) |
| Payment of a reading or ritual: money, gift, debt, barter | `A/payment`, `A/barter_prompt` | no | practice |
| Writing supplies off after a ritual | `A/ritual_writeoff` | no | practice |
| Practice money of a month (`finance`), pay yourself («выплати…») | `A/finance` | own money | practice; the payout is written to common money |
| Grimoire: add, menu, search (`grimoire*`) | `A/grimoire` | no | practice |
| Came true or not (`verify`), accuracy (`stats`, `/stats`) | `A/stats` | task stats, other data | practice |
| Delete readings or rituals (`delete`); undo only for rituals | `A/delete` | delete | common shape |
| Memory: save, find, deactivate, delete (`memory_*`) | `A/memory` → `nexus/handlers/memory` | yes | **common, already shared** |
| «Это бытовое» → a task in Nexus | `A/intent_resolve._create_nexus_task` → `core/deeds` | yes | common |
| Lists: show, tick, checkout (`/list`, buttons) | `A/lists` | yes | common shape (LISTS_ACTIONS.md) |
| Voice, time zone, follow-up buttons, subtasks | `bot.py`, `core/*` | yes | common, already shared |

**Dead code:** `A/lists` has `handle_list_buy`, `handle_list_done`, `handle_list_check`, `handle_list_inv_add`,
`handle_list_inv_search`, `handle_list_inv_update`, `handle_list_subtask`, and no message reaches them: the router has no
list types. «Купить свечи» in Arcana does not add a purchase today.

## Waiting dialogs

| Dialog | Where it is kept | What it waits for |
|---|---|---|
| «Не поняла» buttons | `pending_kv` `arcana_unknown_clarify`, 5 min | a type |
| Words asked about («в гримуар») | `pending_kv` `asked_about`, 1 day | the place |
| «Бытовая задача?» | `pending_kv` `nexus_redirect:<slug>`, 1 day | practice or Nexus |
| «Практика или общая?», «запланировать или сделала?», «уточнение или новое?», «себе или клиенту?», the client's name | `pending_tarot` (`*_pending`, `awaiting_ritual_client_name`) | a button or a name |
| Ritual needs a detail | `pending_tarot` `awaiting_ritual_clarification` | text |
| Reading: preview, edit, which client, whose it is | `pending_tarot` | a button or text |
| Payment sums and barter | `pending_tarot` `awaiting_payment_amount`, `awaiting_debt_amount`, `awaiting_barter_*` | a sum or words |
| Step report of a ritual work | `pending_tarot` `work_report` | text or «пропустить» |
| Work preview | `A/work_preview` | «Сохранить», or a change in words |
| New time of a work | `A/work_reminder_kb` | a time |
| Collecting a client's data | `pending_clients` | text, photo, contact, «Готово» |
| Client photo | `A/client_photo` | a name or a photo |
| Grimoire search; «одной записью или разбить?» | `pending_grimoire_search`; `pending_kv` `grimoire_split` | a query; a button |
| Supplies to write off, list sums and subtasks | `A/ritual_writeoff`, `A/lists` | text or a button |
| A photo without a caption | memory of the process, 2 min | what it is |

## How Arcana differs from Nexus

- Types and rules decide before and after the model; Nexus gives the message to an agent with tools (ADR-0075).
- Nothing is saved before the model: with no model a message is lost.
- Messages are read one by one; Nexus joins messages sent in a row.
- No «Вернуть» (only deleted rituals), no «Не туда», no learned rules.
- Cannot answer a question in words over what is written; it has search by type.
- Readings, rituals and works have a preview or a question before the write; Nexus writes and offers undo.

## What Nexus can do and Arcana cannot

The owner wants Arcana to do all of it, plus its own (#377, 28 December).

| Nexus | State in Arcana |
|---|---|
| Keep the raw message, «Разобрать N мыслей» | none |
| Several messages or several things in one go | none |
| Answer a question from what is kept (the map, `look`) | only search by type |
| «Вернуть» on what was written; «Не туда» and rules from it | none |
| Add purchases and inventory by words, checkout by a sum | handlers exist, unreachable |
| Ideas and notes; a link read and placed | none (grimoire has its own notes) |
| Tasks: create, done, cancel, edit, «в работе», repeat by words | works only; general tasks through a button |
| «Мой день» (`/today`) | none |
| Money: expenses, income, budget, limits, debts, cushion, goals | practice money only (by design?) |
| Forwards read as somebody else's words | none |
| A backup model when Claude is down (ADR-0078) | none, and not to be: clients' data |

Money of the household and the Atelier's photo flow belong to Nexus itself; whether Arcana «does them too» is a question
of ADR-0083.
