# Inbox of thoughts

The first thing of the agent of ADR-0075 (step B, #552): a message to Nexus is kept as it came. Nothing acts on the inbox yet
(the agent only writes what it would do), and no reply of the bot changes.

Code conforms to: 3d1153ba plus step B of #552. Update in the same PR that changes the model.

**Verify against code:** `nexus/agent/`, `core/module_map.py`, `core/memory_look.py`, `alembic/versions/c2e4a6b8d0f1_inbox_thoughts.py`, `nexus/repos/inbox_tables.py`,
`nexus/repos/pg_inbox_repo.py`, `nexus/handlers/inbox.py`, `nexus/nexus_bot.py` (`handle_text`, `handle_voice`,
`handle_photo`), `core/link_preview.py`, `core/llm_budget.py`, `core/llm_prices.py`, `core/data_export.py`.

## Data

| Table | What it holds |
|---|---|
| `inbox_thoughts` | the owner (`user_id`), the chat, the state, `text` (the words of the parts in message order), `links`, `result` (empty until step C), the time of the first and last part |
| `inbox_thought_parts` | one Telegram message: its source (`text`, `voice`, `caption`, `forward`), `is_foreign` (somebody else's words: forwarded messages only, a forwarded caption included; her own caption is her words), its words, the time it was sent. `(chat_id, message_id)` is unique |
| `inbox_thought_states` | the states, a lookup table; the codes are `STATES` of the migration |

`notes.body` and `notes.url` are nullable columns for step C; nothing writes them.

## Way in

`nexus/handlers/inbox.py:take` is the only one. Env `NEXUS_INBOX` turns it on; off by default. It runs beside the old path:
the writes are background tasks, a failure is logged by the class of the error only.

Not a thought: a command, a reply to a bot message, an answer to an open question that takes typed words (a state that waits for a button does not count; gates G1-G4, G7 of
[NEXUS_ENTRY](NEXUS_ENTRY.md); the states are read, never changed), a voice message that gave no words, a photo without a
caption. Typed and spoken words pass the same test.

## Joining

A message joins an open (`new`) thought of the same chat when it was sent within 6 seconds of it (`WINDOW`), up to 20 parts
(`MAX_PARTS`). The time is the one Telegram gives, so a slow transcript does not matter; a voice message takes its place
before it is transcribed. A part that fills the gap between two thoughts joins them. Nothing waits in memory:
`pg_inbox_repo.ready` returns the thoughts no further message will join.

## Links

`core/link_preview.py` reads the site, title, description, `og:type` and the stated price of a page, or says it did not open
and keeps the words of the address. No model. Limits and refusals are the constants and checks of that module: http and https,
ports 80 and 443, public addresses only (checked on the address connected to, after every redirect), no cookies, links with
a secret are not opened. The same link of the same owner again (tracking tails aside) is stored as `repeat_of` the thought.
The addresses are stored with the part before any page is opened; what a page says replaces the bare address.
Page text is somebody else's words.

## The agent, «plan only»

`nexus/agent/job.py` runs every 30 seconds and does nothing unless env `AGENT_PLAN` is set. It claims thoughts that have been
quiet for 30 seconds and are under an hour old (`pg_inbox_repo.claim_for_plan`, one statement, so no thought is paid for
twice), runs `nexus/agent/brain.py` and stores in `result`: the status, the actions it would take, what it looked at, the
number of calls, tokens and the price. The state stays `new`; nothing else is written.

| Part | Where |
|---|---|
| the map of every call: a line per place, nothing of the owner in it | `core/module_map.py`; places come from `nexus/map_piece.py`, `core/memory_map.py`, `core/atelier_map.py`, `core/booking/map_piece.py`, `arcana/map_piece.py` |
| the tools; how a place is opened | `nexus/agent/tools.py`; `nexus/agent/look.py` (memory by `core/memory_look.py`, the reader of the MCP search) |
| the client side of a person, for this agent only | `arcana/map_piece.py:client_side`, by the linked card |
| her words as they came | `pg_inbox_repo.search_words`; a part is never rewritten |
| the loop: calls, token ceiling, what an answer requires, what is offered without her own words | `nexus/agent/brain.py` |
| the call of the model with tools | `core/claude_client.py:ask_tools`, role `agent` of `core/models.py` |
| the brake: $8 a month and $0.5 a day for everything spent on models | `core/llm_budget.py:agent_may_run` |

## The agent at work

`nexus/agent/live.py`, off unless env `AGENT_KINDS` names a kind (`notes, links, tasks, lists, facts, questions`) and
`NEXUS_INBOX` is on. `process_text` gives it the message; after 7 quiet seconds (2 for a single message that is a finished question, `live.finished_question`) it takes the thoughts the inbox made (state
`unsorted` from then on, so nothing later joins them) and runs the same brain.

| Rule | Where |
|---|---|
| the whole thought goes the old way, message by message, when the plan has a kind not switched on or `leave_to_old`, or the agent did not finish | `live._finish` |
| a repeat («каждый …») or «напомни за …» is the old way's: `add_task` cannot say them | `live._OLD_ONLY_TASK` |
| once something of a thought is on record, the thought never goes to the old way whole: the rest is told with her words | `live._finish` |
| an answer to the question is paid only while the agent is on and under its ceiling | `live.answer` |
| undo says what stayed (bought, changed by her, too old) and why | `act.undo` |
| a reply to the agent's message edits the one task it made | `live._link_reply` |
| how to talk and her allergies and bans are opened before the first call for a question; the bans of others it asks about, after the look | `brain.needed_before_answer` |
| a taken message is marked «held» as soon as its own row is written; the sweep tells of the ones never answered, with the agent off too | `live._hold`, `live.sweep` |
| writes go through the existing checks and actions; a task is created by `core/task_create.py`, which the MCP route uses too | `nexus/agent/act.py` |
| every record keeps its thought: `agent_writes`; «↩️ Вернуть» takes them back once | `act.undo` |
| the reply is one line per record really written; the «done» reaction follows the write | `live._send` |
| one question per thought, by button or by a reply to it; no reminders | `live.answer` |
| «Не туда» (inside «✏️ Изменить») moves the words by code, without the agent's model; after a partial undo it says what went and what stayed, and the thought is unsorted | `live.place` |
| rules from her answers: `agent_rules`, `/rules`; at most 30; a thought carries those about its things, up to 300 tokens | `brain.rules_block` |
| a thing done or bought, money, changing and deleting go the old way without a model: the checks of the old entry itself, plus a past verb and a command verb by form; beside them writing to people (not a proof) | `live.old_by_code`, `classifier.old_intent` |
| a question is never stored: a thought that only asks is not offered the tools that write; a note or a fact out of any question is sent back | `brain.only_asks`, `brain.is_question`; ADR-0084 |
| «что приготовить» opens her tastes and asks for 3–4 dishes; an answer that retells the bans or names a place of the map is sent back once, a second one is given as it is | `brain.wants_dishes`, `brain.retells` |
| a question that names the wishlist has it open before the first call | `atelier_map.asked_wishlist` |
| new purchases of a thought get a category by one call of the old way's parser; it fails → «Прочее» | `act.new_categories` |
| the wrong keyboard layout is read as meant, around the addresses | `live._as_meant` |
| a place gives everything it holds, a thing a line, and says «показано N из M» when it does not fit; the days of a question are counted by code from her words, on her clock | `module_map.Listing`, `core/asked_period.py` |
| a fact that changed an older one shows what it said; a fact Memory finds similar is asked about, «Объединить / Оставить отдельно», in its own message | `act.remember`, `live._ask_about_facts` |
| a fact about a name several cards answer to is asked about by a button for each card or «Записать заметкой», done without a model | `act.Whom`, `live._chosen` |
| a fact about a name no card has: «Создать карточку?», a close name first; the card is made only by her press, and «Вернуть» takes it away while nothing else stands on it. Until she answers the thought is in `/unsorted` | `act.new_card`, `pg_people_repo.drop_if_empty` |
| a name the model respelled is taken back to the word she wrote, when exactly one card answers to it; a name typed under «о ком это?» works as its button | `act._as_she_said`, `act.named_card` |
| a message with a password is read by no model and written nowhere; she is told | `live._without_secrets` |
| how long a task takes («на полчаса», «длительность 2 часа») is read by code; for an old task it is the change `duration` | `act._lasts`, `changes._task` |
| a checklist or subtasks go under the open task the name fits, else under a new task of that name; several fit → buttons. «Вернуть» keeps what she has ticked off | `act.checklist` |
| a new task with the words of an open one: with nothing new, not written; with another time, she is asked to move it or keep both; a repeating one and a one-time one stay apart | `act._twin`, `act.Twin` |
| `/unsorted` shows the pile | `nexus/handlers/agent_ui.py` |
| a repeated link and a closed bare link are handled by code | `live.work` |
| a failure is said with her words; a reply lost to a restart is told by a sweep every 90 seconds | `live._spawn`, `live.sweep` |
| at the spending ceiling the agent stands aside and the old way works | `live.take` |

Switching the remaining kinds on, what to watch and the price: [AGENT_ROLLOUT.md](AGENT_ROLLOUT.md).

## Spending of the month

`core/llm_budget.py` sums `llm_call_log` for the calendar month (UTC) by the prices of `core/models.py:PRICES` through
`core/llm_prices.py`, which `scripts/llm_usage_stats.py` uses too. At `LLM_MONTH_WARN_SHARE` (0.8) of `LLM_MONTH_CAP_USD` (8) one alert goes to the ops
group, once a month (`llm_budget_warnings`). It stops nothing itself; the agent asks it before each thought. Speech to text (seconds of audio, priced by the minute) and
embeddings (tokens) are in the same log. A call made outside the server against another database (a script or an eval run
from a laptop) is not counted.
