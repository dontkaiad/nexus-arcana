# Nexus entry map: everything that decides before the model

What happens to an incoming message before the classifier's model call: every rule, what it catches, where it leads,
which tests run through it, and where rules overlap. Written for #552 (a kind of message that moves to the agent takes its
rules, prompt parts and tests with it).

Code conforms to: cbde2def plus the dead-code cleanup of #552. Update in the same PR that changes the model.

**Verify against code:** `nexus/nexus_bot.py` (`handle_text`, `handle_voice`, `handle_photo`, `process_text`),
`core/classifier.py` (`classify`, `process_item`), `core/list_classifier.py`, `nexus/handlers/finance.py`
(`handle_budget_setup_text`, `handle_finance_pending`, `_is_other_domain_command`), `nexus/handlers/lists.py`
(`handle_list_pending`), `nexus/handlers/tasks.py` (`maybe_handle_reschedule_pending`, `_CLARIFY_RE`,
`_is_clarification_not_new_task`).

"Model" below means the classification call. Some rules call a smaller model themselves; they are marked `+LLM`.

## 1. Who receives the update

`WhitelistMiddleware` → `LlmNoticeMiddleware` → the handlers of `dp` in order of registration → the included routers.
`dp`'s own handlers run before any included router, so `F.text`, `F.voice | F.audio` and `F.photo` in `nexus_bot.py` take
every such message; routers only get what is left (their callbacks). Commands (`/…`) registered on `dp` come first.

When `NEXUS_INBOX` is on, `handle_text`, `handle_voice` and `handle_photo` also hand the message to the inbox of thoughts
([INBOX](INBOX.md)) before their own steps. It writes beside them and changes nothing below.

## 2. Gates of a typed message (`handle_text`), in order

The first gate that takes the message ends the processing.

| # | Gate | Catches | Leads to |
|---|------|---------|----------|
| G1 | budget setup state | any text while the setup is `collecting` / `adjusting` / `awaiting_debt_strategy`; with a shown plan, commands of other domains are let through (`_is_other_domain_command`) | budget dialog |
| G2 | finance pending | the answer to "split a large income" or "another limit amount" | finance |
| G3 | list pending | checklist items, expiry date and other list questions; multiselect states let text through | lists |
| G4 | receipt clarification | text while a photographed receipt waits for categories | finance |
| G5 | quick budget trigger | "покажи бюджет", "сколько могу тратить / свободных", "бюджет на месяц", anywhere in the text | budget analysis |
| G6 | rest day | "день отдыха", "передышка", "отдыхаю сегодня", anywhere | streaks |
| G7 | reschedule pending | any text while "when to remind again?" is open | tasks |
| G8 | task card pending | any text while a task preview is open; "change category / priority to X" edits the preview | tasks |
| G9 | correction of the last task | `_CLARIFY_RE` (reminder, deadline, category, priority words) within 5 minutes of a new task, not a reply to another card, and nothing but those words left | tasks (`handle_last_task_clarify`) |
| G10 | type correction | the whole message is "это доход" / "это расход" | rewrites the type of the last money record |
| G11 | category of the last money record | "change category to X" within 2 minutes of a money record | finance |
| — | layout | `maybe_convert` (EN→RU keyboard) | `process_text` |

## 3. `process_text`: between the gates and `classify`

| # | Step | Catches | Leads to |
|---|------|---------|----------|
| P0 | the agent, only with `AGENT_KINDS` set | every message that got this far (and a reply to the agent's question) | [INBOX.md](INBOX.md) → «The agent at work»; back here with `agent=False` when it does not handle it |
| P1 | spell correction (`normalize_text`) `+LLM` | every message | the corrected text is used by P2 and P3 only |
| P2 | reply to a reminder | a "done" word | task done; any other text → reschedule |
| P3 | reply to a bot card, or to her own message that became one task (`handle_reply_update`) | replies with a page mapping | edit of that record (a bare link goes into the note of the task without a model); otherwise the quoted text is added as context |
| P4 | link to a note | a URL together with "в заметки" / "запиши" / "сохрани" / "заметка" | note, no classification |
| — | `classify(original_text)` | everything else | section 4 |

`classify` receives the text **before** spell correction.

## 4. Rules inside `classify`, in order

The first match returns. "Bulk" = three or more line breaks; rules marked ¬bulk skip such text. "¬buy-task" = the rule
is off when the phrase is a task that starts with "buy" (`is_buy_task`: a task or reminder word, or a day or time).

Tests column: files (without `test_` and `.py`) that reach the branch through `classify`, measured by running the whole
suite; "pattern" = the expression is also asserted directly; "evals" = `evals_offline`, `cat_block_eval`.

| # | Rule | Catches | Type → handler | Tests |
|---|------|---------|----------------|-------|
| 1 | `_DEACTIVATE_RE` | starts with "неактуально" | `memory_deactivate` → memory | evals; pattern: regex_filters |
| 2 | `_NOTE_DELETE_RE` | starts with "удали [все] заметк…" | `note_delete` → notes | evals; pattern: regex_filters |
| 3 | `_MEMORY_DELETE_RE` | starts with "забудь"; "удали / убери / стёр" + "из памяти / факт / запись" | `memory_delete` → memory | evals; pattern: regex_filters |
| 4 | `_TASK_QUESTION_RE` (not `_TASK_EXPLICIT_RE`) | "стоит ли у меня задача…", "есть ли напоминание…" | `question` → task search | task_edit_context |
| 5 | `_THEY_OWE_CMD_RE` ¬bulk | lent, "мне должны", "X вернул" | `they_owe_command` → budget | pattern only: they_owe_cutover |
| 6 | `_CUSHION_CMD_RE` + a digit, ¬bulk ¬buy-task | "подушк…" with a number | `cushion_command` → budget | budget_cushion, evals |
| 7 | `_DEBT_CMD_RE` ¬bulk | close, new, repay a debt | `debt_command` → budget | pattern only: regex_filters, they_owe_cutover |
| 8 | `_GOAL_CMD_RE` ¬bulk | new, remove, reached, bought a goal | `goal_command` → budget | pattern only: regex_filters, budget_cushion |
| 9 | `_LIMIT_OVERRIDE_RE` ¬bulk | "лимит [на] word number" | `limit_override` → budget | pattern only: regex_filters |
| 10 | `_ONE_TIME_EXPENSE_RE` | starts with "разовые расходы" / "разовые:" | `one_time_expense` → finance | one_time_expense |
| 11 | `_looks_like_med_inventory` | 3+ lines, 2+ with a dose or a count | `list_inventory_add` → lists | inv_add_batch |
| 12 | `_BUDGET_RE` | the whole message is a budget request | `budget` → budget | pattern only: regex_filters |
| 13 | `_MEMORY_SAVE_RE` | starts with "запомни", "сохрани/запиши в память", "лимит", "поставь лимит", "обязательный/постоянный расход", "цель X", "долг X" | `memory_save` → memory | evals, one_time_expense; pattern: regex_filters, budget_cushion |
| 14 | `_EDIT_NOTE_RE` | change tag or category of a note | `edit_note` → notes | pattern only: regex_filters |
| 15 | `_EDIT_RE`, `_RENAME_RE`, `_SHARE_RE` `+LLM` | change a field, rename, move a date, share or hide | `edit_record` → tasks | duration_shared_edit, edit_record_native_repro, evals; pattern: regex_filters, task_auto_reminder |
| 16 | `_CANCEL_RE` | "отменил X", "отмени … задачу", "удали задачу" | `task_cancel` → tasks | regex_filters, evals |
| 17 | `_done_signal` (not "запомни", no currency, not an explicit add, not pet health) | past-tense "did it" verbs, "готово", "сделано"; off for a negation and for text starting with an infinitive | `task_done` → tasks | task_create_vs_done_negation, classifier_pet_health, regex_filters, evals |
| 18 | `_TZ_RE` without `_TASK_KEYWORDS_RE` | "UTC+N", "я в X", "переехала в X", "у меня HH:MM" | `timezone_update` → location | pattern only: regex_filters |
| 19 | `_STATS_RE` | "сколько потратила", "расходы за…", "сводка", "статистика…" | `stats` → stats | lists_v1_2, evals; pattern: regex_filters |
| 20 | `_LIST_SUM_RE` | starts with "сумма / сколько / итого / подсчёт" | `list_sum` → lists | lists_v1_2, evals |
| 21 | `_LIST_DONE_RE` | "купил(а) … number + currency", "чек …" | `list_done` → lists | list_classifier_v1_2_1 |
| 22 | `_LIST_BUY_RE` ¬buy-task | "купи(ть)", "надо купить", "добавь в список / group:" | `list_buy` → lists | list_classifier_v1_2_1, buy_vs_task_path, evals |
| 23 | `_LIST_BUY_CONTINUE_RE` without the block list ¬buy-task | "ещё X" / "X ещё" | `list_buy` → lists | list_buy_continue_marker |
| 24 | `_SUBTASK_RE` | "разбей задачу…", "подзадачи для…" | `list_subtask` → lists | **none** |
| 25 | `_LIST_CHECK_RE` | "список:", "чеклист" | `list_check` → lists | **none** |
| 26 | `_LIST_INV_UPDATE_RE` | "осталось N", "закончился" | `list_inventory_update` → lists | **none** |
| 27 | `_LIST_INV_SEARCH_RE` | "есть X?", "что есть от…" | `list_inventory_search` → lists | inventory_search_phrases, evals |
| 28 | `_LIST_INV_ADD_RE` | "дома есть:", "… в инвентарь" | `list_inventory_add` → lists | evals; pattern: list_classifier_v1_2_1, inv_add_batch |
| 29 | wardrobe question (only with a user, and only if the Atelier finds the thing) | "какой у меня X" | `obraz_question` → Atelier | core.atelier.answer |
| 30 | `_MEMORY_SEARCH_RE` | "что ты помнишь…", "расскажи про…", "какой у меня … номер / код / почта" | `memory_search` → memory | memory_e2e_message, evals; pattern: regex_filters |
| 31 | `_TASK_EXPLICIT_RE` without a date or time `+LLM` (category) | "добавь задачу X", "задача: X" | `task` → tasks | task_create_vs_done_negation, task_explicit_fastpath_datetime_guard; pattern: regex_filters |
| 32 | leaked-answer guard | text that starts like a model refusal | `unknown` | **none** |

Only after rule 32 is the classification model called. Its answer is then adjusted by `_as_buy_task` (rules 22/23 skipped,
model still said "purchase") and by the practice-income guard in `process_item` (`_is_practice_income` → Arcana).

## 5. Other ways in skip some gates

| Input | Gates applied | Skipped |
|-------|---------------|---------|
| typed text | G1–G11, then section 3 | — |
| voice | G7, G3, then section 3 | G1, G2, G4–G6, G8–G11, layout |
| photo with a caption and no receipt | G7, then section 3 | G1–G6, G8–G11 |
| photo "в ателье" / "в гардероб" | Atelier | everything else |

So the same phrase can go different ways typed and spoken: a spoken answer to a budget question, to an open task preview
or a spoken "это доход" goes to `classify`.

## 6. Overlaps

Measured by applying every rule of section 4 to all Russian strings in `tests/` and `evals/` (about 8400). The earlier rule
wins.

| Winner | Also matches | Shape of the phrase | Note |
|--------|--------------|---------------------|------|
| 9 limit | 13 memory save | "лимит <category> <amount>" | 13 lists "лимит" but gets only limits without a number |
| 4 task question | 22 list buy | a question about a task whose title has "buy" | order saves it |
| 15 edit | 22 list buy | "share / hide the task <buy …>" | order saves it |
| 19 stats | 20 list sum | "how much did I spend …" | order saves it |
| 12 budget, 5 they-owe, 17 done | 20 list sum | any question starting with "сколько" | 20 takes every "сколько …" that no earlier rule took, including ones not about lists |
| 6 cushion | 13 memory save | "goal: cushion <amount>" | order saves it |
| 6 cushion | 7 debt | a debt phrase that also names the cushion and a number | the cushion wins |
| 22 list buy | 24 subtask | "split the task <buy …> into subtasks" | **wrong winner**: the phrase becomes a purchase (not so if it names a day or a time) |
| 11 med list | 28 inventory add | "add to inventory" + a list of doses | same destination |

Overlaps between the layers:

- G5 catches the phrases of rule 12 anywhere in the text, so for typed text rule 12 is unreachable; it works for voice and captions.
- G9, G11 and rule 15 all read "change category / priority"; which one answers depends on the time since the last record.
- G8 has its own "change category / priority" parser, separate from rule 15.

## 7. Rules with no test through `classify`

5, 7, 8, 9, 12, 14, 18 are asserted only as expressions (the order around them is not). 24, 25, 26, 32 have no test at
all. Among the gates, the rest day (G6) and the type correction (G10) have no test that names their phrases. Moving one of
these kinds to the agent needs a test of its behaviour first.
