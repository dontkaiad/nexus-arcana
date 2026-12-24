# Inbox of thoughts

The first thing of the agent of ADR-0075 (step B, #552): a message to Nexus is kept as it came. Nothing reads the inbox to
act on it yet, and no reply of the bot changes.

Code conforms to: 3d1153ba plus step B of #552. Update in the same PR that changes the model.

**Verify against code:** `alembic/versions/c2e4a6b8d0f1_inbox_thoughts.py`, `nexus/repos/inbox_tables.py`,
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

Not a thought: a command, a reply to a bot message, an answer to an open question that takes typed words (a state that waits for a button does not count; gates G1-G4, G7, G8 of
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

## Spending of the month

`core/llm_budget.py` sums `llm_call_log` for the calendar month (UTC) by the prices of `core/models.py:PRICES` through
`core/llm_prices.py`, which `scripts/llm_usage_stats.py` uses too. At `LLM_MONTH_WARN_SHARE` (0.8) of `LLM_MONTH_CAP_USD` (8) one alert goes to the ops
group, once a month (`llm_budget_warnings`). It stops nothing. Speech to text (seconds of audio, priced by the minute) and
embeddings (tokens) are in the same log. A call made outside the server against another database (a script or an eval run
from a laptop) is not counted.
