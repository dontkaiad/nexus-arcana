# Removing the old classifier: what goes, what replaces it, what nothing replaces

A list, no code removed. Read from `main` on 29 December 2026. Nexus only: Arcana and Zarya have classifiers of their own.
«Old classifier» here: `core/classifier.py` (`classify`, its prompt, `process_item`), the filters of
`core/list_classifier.py` it calls, and the branches of `nexus/nexus_bot.py` that exist to serve it.

| Mark | Meaning |
|---|---|
| **yes** | an agent kind does it |
| **part** | a kind does some of it; what is missing is named |
| **no** | nothing replaces it; numbered `G…`, a decision for the owner ([proposal](CLASSIFIER_GAPS.md)) |
| **stays** | not classification: another part of the bot needs it |

«Yes» and «part» are read from the code of the agent. How the model behaves on a phrase was not measured: no paid runs.

## Before anything is deleted: what others take from these files

| Symbol | Who uses it | Where it can go |
|---|---|---|
| `old_intent`, `only_records`, `about_memory`, `plain_money`, `about_ledger`, `about_plan`, `asks_budget`, `reads_task_by_code` and the regexps behind them | `nexus/agent/live.py`: who takes a message | `nexus/agent/` |
| `finance_post_save`, `today_moscow` | `nexus/agent/money.py`, the buttons of a finance question | a module beside the finance repo |
| `_haiku_task_category`, `_CATEGORY_SYSTEM`, `_TASK_CATS` | `nexus/agent/act.py`, `miniapp/backend/routes/mcp_tasks.py`, `core/reply_update.py` | `core/categories` or a module beside it |
| `_LIST_BUY_RE`, `_LIST_DONE_RE`, `_LIST_SUM_RE` | `nexus/handlers/finance_budget_setup.py`: what interrupts the budget setup | with that handler |
| `extract_inventory_query`, `_PHARM_MARKER_RE` | the list handlers of Nexus and Arcana | stay in `core/list_classifier.py` |

The agent leans on these checks to decide what it takes, so deleting `classify` is a move of the checks first.

## The filters of `classify`, in their order (no model)

| # | Rule | Agent | What is missing |
|---|---|---|---|
| 1 | «неактуально …» → a fact is switched off | **yes**, `memory` | |
| 2 | «удали заметку про …», «удали все заметки» | **part**, `changes` | one note at a time; «all» → **G1** |
| 3 | «забудь …», «удали из памяти …» | **yes**, `memory` | |
| 4 | «стоит ли у меня задача …» | **yes**, `questions` (look `tasks`) | |
| 5 | three lines or more: the money filters below are skipped | goes with the filters | |
| 6 | «купить … завтра», «напомни купить …» is a task, not a purchase | **yes**, `tasks` (`brain.reads_as_task`) | |
| 7 | «мне должны», «дала … 5к», «… вернул» | **yes**, `debts` | |
| 8 | «подушка …» with a number | **yes**, `debts` (cushion) | |
| 9 | debt commands | **yes**, `debts` | |
| 10 | goal commands | **yes**, `debts` (goal) | |
| 11 | «лимит на … N» | **yes**, `budget` | |
| 12 | «разовый расход», «разовые:» with several lines | **part**, `budget` | several lines in one message → **G2** |
| 13 | a list of medicines by its units → inventory | **part**, `lists` (have) | the model reads it; shelf life and place are not fields → **G3** |
| 14 | «покажи бюджет», «сколько могу тратить» | **stays**: `live` and `handle_text` open the screen by code | |
| 15 | «запомни …», «сохрани в памяти …» | **yes**, `facts` | |
| 16 | «обязательный/постоянный расход …», «убери/измени постоянный …» (a line of the budget, through Memory) | **no** | **G4** |
| 17 | «измени тег заметки …» | **yes**, `changes` (tag) | |
| 18 | «поменяй …», «переименуй … в», «перенеси … на», «расшарь …» (a second model call, `_parse_edit_record`) | **part**, `changes`: move, rename, category, priority | status → **G5**; duration, note of a task → **G6**; sharing → **G7**; a finance record → **G8** |
| 19 | «отмени/убери задачу …», «отменила …» | **yes**, `changes` | |
| 20 | «сделала …», «… готово» | **yes**, `changes` | |
| 21 | health of a cat is not «done» | **part**, `facts` about the cat | that the cat app makes its record and reminder from the agent's fact was not checked → **G9** |
| 22 | «я в …», «часовой пояс …» | **part**, `memory` (`set_zone`) | a town the code does not know goes the old way, which asks the model → **G10** |
| 23 | «сколько потратила …», «расходы за месяц», «сводка» | **no**: the agent has no place to look at finance | **G11** |
| 24 | «сумма по …», «сколько по …» (a sum of a group of a list) | **no** | **G12** |
| 25 | «купила … 89р», «чек …» | **part**, `money` crosses off what was named whole; `changes` marks bought | a receipt split by categories → **G13** |
| 26 | «купи …», «добавь в список» | **part**, `lists` | a named group and prices are dropped → **G14** |
| 27 | «кофе ещё» | **yes**, `lists` | |
| 28 | «разбей задачу на подзадачи» | **no** | **G15** |
| 29 | «список: …», «чеклист» | **no** | **G16** |
| 30 | «закончился …», «осталась 1 пачка» | **part**, `changes` can delete from the inventory | the quantity is not updated → **G17** |
| 31 | «есть ли … дома», «что есть от …» | **part**, `questions` (look `inventory`) | the look matches words; the old way asks a model which things fit a purpose → **G18** |
| 32 | «дома есть: …», «в инвентарь» | **yes**, `lists` | |
| 33 | «какой у меня шампунь» → answered from the Atelier by code | **part**, `questions` (look `atelier`) | answered by a paid call instead of code → **G19** |
| 34 | «что ты помнишь о …», «какой мой …» | **yes**, `questions` | |
| 35 | «задача: …» with no date, taken with no model | **stays** (`reads_task_by_code`: the words are not kept waiting when the model is down) | the other things that need no model → **G20** |
| 36 | an input that looks like a leaked model answer → unknown | goes: the agent does not rewrite her words first | |

## The prompt of `classify` (`build_system`, `LIST_HAIKU_TYPES`, the known budget lines)

| Part | Agent | What is missing |
|---|---|---|
| `expense`, `income` | **part**, `money` | barter as a source → **G21** |
| confidence «low» → the buttons «расход, доход, бартер» | **part**: the agent asks its own question | |
| `update`: fix the last finance record | **no** | **G8** |
| `edit_record`, `edit_note` | see filter 17 and 18 | |
| `task`: title, category | **yes**, `tasks` | |
| `task`: deadline, reminder, repeat | **part** | «до пятницы», «до понедельника», «к пятнице», «через полчаса», «на выходных», «20.11» are not read by `parse_when` → **G22** |
| `task`: priority | **no**: every task is «Важно» | **G23** |
| `task`: duration | **no** | **G6** |
| `task` with a sum for later («оплата …») → a note on the task, an expense when done | **no** | **G24** |
| `task_done`, `task_cancel` | **yes**, `changes` | |
| `arcana_redirect`, `arcana_clarify` | **part**: a note «для Арканы», no sending to the other bot and no question | **G25** |
| `memory_save`, `memory_search` | **yes**, `facts`, `questions` | |
| `note` | **yes**, `notes`, `links` | |
| `note_search` | **part**, `questions`: an answer in words | the list of notes with its pages is `/notes` → **G26** |
| `question` | **yes**, `questions` | |
| `stats` | **no** | **G11** |
| list types | see filters 24–32 | |
| `help` | **no** (`/help` stays) | **G27** |
| `unknown` | **yes**: the agent asks | |
| «завтра» before 5 a.m. is today | **stays**: `parse_when` | |
| fix typos in every title | **no**: only the wrong keyboard layout is read | **G28** |
| categories: habits, cats, people, materials, impulsive | **part**: history, then a small call or the closed list | **G29** |
| a purchase that fits a known fixed or one-off line → «Фикс», «Разовые» | **no** | **G30** |
| practice as expense; income from practice → Arcana | **no** | **G25** |
| «1720 … из них 1425 …» → two expenses with the remainder | **no**: the agent asks which sum | **G31** |
| «доход», «расход» said aloud decide the type | the model reads it | |
| «аренда», «займ» with no sign of income → asked | **no**: such words go the old way (`plain_money`) | **G32** |
| points of games are not money | **no** rule in the agent | **G33** |

## `process_item` and what it does after the model

| Branch | Agent | What is missing |
|---|---|---|
| «через N минут» overrides the time the model gave | **stays**: `parse_when` | |
| «до пятницы» → the nearest Friday | **no** | **G22** |
| night correction of «завтра» | **stays**: `parse_when` | |
| repeat and «напомни за» read by code | **yes** (`act.add_task`) | |
| note tags | **yes** (`nexus/note_tags.py`) | |
| «купила …» with no sum → «Вычеркнуть из покупок?» | **part**, `changes` | |
| budget warning, crossing off, a large income | **stays** (`finance_post_save`) | |
| income with a word of practice → redirect | **no** | **G25** |
| `log_error` on a broken answer of the model | goes with the prompt | |

The handlers called from `process_item` and from nowhere else: `handle_edit_record`, `handle_task_cancel`,
`handle_task_done`, `handle_task_question`, `handle_debt_command`, `handle_cushion_command`,
`handle_they_owe_command`, `handle_goal_command`, `handle_limit_override`, `handle_obraz_question`, `handle_note_delete`,
`handle_edit_note`, `handle_list_done`, `handle_list_check`, `handle_list_subtask`, `handle_list_inv_add`,
`handle_list_inv_search`, `handle_list_inv_update`, `handle_list_sum`, `handle_finance_summary`. Each is checked again
when it is removed: a «no» row above may keep it.

## Branches of `nexus/nexus_bot.py`

| Branch | Agent | What is missing |
|---|---|---|
| `process_text`: `normalize_text` before `classify` | goes; see **G28** | |
| the «[контекст: …]» prefix of a reply to a bot message | **no**: the agent takes a reply only to its own question | **G34** |
| a reply to a reminder: «сделано» or a new time | **stays**: code, before `classify` | |
| URL with «в заметки» → a note | **yes**, `links` | |
| the buttons `unk_…`, `arcana_choice_…`, `fin_type_…` and their pending state | go with `classify` | |
| `_REACTION_MAP`, the error texts by HTTP code | go with `classify` | |
| `handle_text` before `process_text`: rest day, budget screen, «это доход/расход», «измени категорию» within two minutes of a record, the word after a new task, pending inputs | the agent does not see these messages | «это доход», «измени категорию» → **G8** |

## When the old path runs with every kind on

These are not rules of the classifier, but each of them ends in it, so each needs an answer before it can go (**G20**):

- the agent is off (`AGENT_KINDS`, `NEXUS_INBOX`), a kind is off, or the month is at its ceiling of spending;
- the model or the inbox does not answer;
- the model answers `leave_to_old` (writing to people, chatter it did not recognise, what it has no tool for), runs out of
  calls, refuses or is cut;
- `old_by_code`: «вычеркни», «напиши», «отправь», «перешли», and words of money the agent does not take;
- a change that `changes` does not support, a town `set_zone` cannot place, a sum where `plain_money` says it is not one;
- voice and captions come through the same `process_text`, so the same list applies to them.

## Seen on the way, not about removal

- **With `money` on**, «постоянный расход … 500» and «обязательный расход … 500» reach the agent (`live.old_by_code` is
  false), and it has no tool for a line of the budget: it can write a one-off expense instead. To fix before `money` (**G4**).
- **With `lists` on** (as now), a purchase with a group or a price keeps neither (**G14**).
- **With `tasks` on** (as now), a deadline said as «до пятницы» is not set; the card says the time was not understood (**G22**).

## Tests that go with it

Test functions that reach a symbol of the two files, directly or through a helper of the file. «All» → the file goes;
otherwise the named share is rewritten or moved, the rest stays.

| File in `tests/` | Reaching / all | Goes |
|---|---|---|
| `test_regex_filters.py` | 8 / 8 | all, but the regexps the agent keeps move with their cases |
| `test_classifier_conversational_reply.py` | 3 / 3 | all |
| `test_classifier_night_owl_deadline_correction.py` | 5 / 5 | all; the night rule of `parse_when` keeps its own |
| `test_classifier_night_rule_example.py` | 2 / 2 | all |
| `test_classifier_pet_health.py` | 3 / 3 | all; **G9** first |
| `test_classifier_timezone_update.py` | 1 / 1 | all |
| `test_edit_record_native_repro.py` | 4 / 4 | all, by **G5–G8** |
| `test_finance_income_marker_auto_resolve.py` | 6 / 6 | all |
| `test_list_buy_continue_marker.py` | 4 / 4 | all |
| `test_list_classifier_v1_2_1.py` | 16 / 16 | all, by **G14** |
| `test_task_create_vs_done_negation.py` | 4 / 4 | rewritten: `old_intent` uses `_done_signal` |
| `test_task_explicit_fastpath_datetime_guard.py` | 2 / 2 | rewritten for `reads_task_by_code` |
| `test_task_note_double_action.py` | 2 / 2 | all, by **G24** |
| `test_memory_generate_e2e.py` | 9 / 10 | rewritten over the agent |
| `test_memory_e2e_message.py` | 9 / 10 | rewritten over the agent |
| `test_inventory_search_phrases.py` | 5 / 6 | the `classify` cases |
| `test_category_constants_sync.py` | 7 / 12 | the cases of the prompt |
| `test_they_owe_cutover.py` | 6 / 13 | the regexp cases move |
| `test_duration_shared_edit.py` | 6 / 8 | by **G6, G7** |
| `test_budget_fixed_onetime_match.py` | 5 / 10 | by **G30** |
| `test_nexus_practice_redirect.py` | 4 / 5 | by **G25** |
| `test_buy_vs_task_path.py` | 4 / 6 | the `classify` cases |
| `test_budget_cushion.py`, `test_cats_search.py`, `test_one_time_expense.py` | 4 / 14, 4 / 28, 4 / 7 | the `classify` cases |
| `test_eval_capture.py`, `test_inv_add_batch.py`, `test_llm_usage.py`, `test_lists_v1_2.py`, `test_nexus_short_lists.py`, `test_task_note_deferred_expense.py` | 3 each | the `classify` cases; eval capture has no other source (**G35**) |
| `test_atelier_answer.py`, `test_evals_offline.py`, `test_task_auto_reminder.py`, `test_task_edit_context.py`, `test_nexus_short_records.py`, `test_classifier_user_tz.py` | 1–2 each | the `classify` cases; `test_nexus_short_records.py` reads the source of the file |
| `test_finance_add_migration.py`, `test_windfall_income_distribution.py`, `test_memory_secrets.py`, `test_memory_trace.py`, `test_cat_health_chat.py`, `test_categories.py`, `test_agent_hands.py` | 1 each | that one case, moved: they test what survives |

Also: the tests of the handlers named above (`test_short_hint_fuzzy_match.py`, `test_done_entries_agree.py`,
`test_cancel_entries_agree.py`, `test_task_cancel_ambiguous.py`, `test_failures.py`, `test_money_explicit_only.py`,
`test_notes_repo.py` and others) go only with a handler that goes. Outside `tests/`: `evals/classifier_eval.py`,
`evals/cat_health_eval.py`, one role of `evals/role_eval.py`, `scripts/memory_search_eval.py` (`--mode flow`),
`tests/e2e/smoke.py`, and the capture of messages for the eval (`_capture_for_eval`).
