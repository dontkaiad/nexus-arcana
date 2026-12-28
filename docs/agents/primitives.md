# The two bots and what they share

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Nexus and Arcana are sisters

The two bots deliberately share most UX patterns and logic primitives.

1. **Before writing any UX** (inline buttons, deadlines, reminders, date parsing, pending state, reply handling, message
   format, layout converter, spell correction, preview flow) find the analogue in the sibling bot.
2. **An analogue exists → reuse it.** Move common code into `core/`.
3. **If Arcana seems to need different UX than Nexus: do not do it on your own.** Explain it to the owner and ask.
4. **A parallel implementation is a bug, not a feature.** Before implementing anything in `arcana/`, check `nexus/` and
   `core/` (date and time parsing, deadlines, reminders, tz, long input, pending/clarifications, JSON parsing of LLM answers):
   `grep -rn "<keyword>" nexus/ core/` first, code second.

Voice of the bots: **Nexus is masculine, Arcana is feminine** in their texts. Their manner (the twins of the Mini App, #658) is in
`core/manner.py`: lines said by code (a greeting, a word under a record). It is in no prompt: an answer of the model stays plain. Their advice is `core/advice.py`: by hand too, chosen from how the day stands. Their faces are stickers of `core/faces` (`faces.show(bot, chat, who, moment)`): chosen by code, silent, one under every advice, to the rest at most one an hour. Every prompt inside a bot is written in
Russian, in the feminine form, and addresses the owner as Кай; this holds for Haiku and Sonnet prompts alike.

The time zone and the city are not facts of Memory: they live in the `owner_settings` table, one row per owner, whatever number of telegram accounts
she writes from ([docs/specs/TIMEZONE.md](../specs/TIMEZONE.md)). Read the zone only through `core/location.py:get_user_tz`, write it only through
`set_user_location`; Memory refuses a row with a `tz_` / `city_` / `location_` key (`core/memory_reserved.py`).

When the task touches Nexus **and** Arcana, read **both** sides.

### Shared primitives (all already in `core/` or `nexus/`)

- deadlines and reminders through apscheduler: `core/reminder_scheduler.py`
- text preprocessing (layout + spell): `core/preprocess.py:normalize_text(text, *, user_id)` — EN→RU layout
  (`core/layout.py:maybe_convert`) and spell correction behind a whitelist guard (tarot cards, esoteric terms, client names
  from the database); a new client calls `invalidate_whitelist` itself
- date parsers from text: the Haiku prompts of the Nexus tasks
- reply-to-update: `core/reply_update.py` + `core/message_pages.py` (page_id mapping in SQLite, TTL 30 days)
- inline buttons: `core/utils.py:cancel_button` / `secondary_button` (Bot API 9.4)
- pending state: `core/pending_kv.py` for new flows; the older `pending_*.db` are listed in
  [ARCHITECTURE.md](../ARCHITECTURE.md) → "State outside Postgres"
- work relation: `core/work_relation.py` (automatic Work ↔ Ritual / Spread relation)
- payment: `core/payment.py:write_payment` for sessions and rituals
- the «Подзадачи» button: `core/subtasks_handler.py:make_subtasks_router()`. One handler for both bots (a factory,
  because aiogram forbids one `Router` in two Dispatchers). The checklist goes into lists linked to the task or work.

Arcana-only primitives (client from text, preview flow, intent dialogs): [arcana/AGENTS.md](../../arcana/AGENTS.md).

- ❌ Pending state in a memory dict → lost on restart.
- ❌ A database write BEFORE the confirmation of a preview flow.

## Who a bot writes to

A message a bot sends on its own takes its recipients from `core.owner_chat.owner_chats` (`OWNER_NOTIFY_TG_ID`); a reply
goes to the chat that wrote. Friends and clients are untouched. A test fails on a new send that skips the rule.
