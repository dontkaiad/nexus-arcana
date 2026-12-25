# AGENTS.md — the rules of Arcana

On top of the root [AGENTS.md](../AGENTS.md). Read both bots before writing UX: [docs/agents/primitives.md](../docs/agents/primitives.md).

- client from text: `core/client_resolve.py:resolve_or_create` (for the owner's own sessions: `resolve_self_client`) finds
  the client, creates one if missing (default type «Платный») and sends «Создала клиента X» with a `message_pages` mapping,
  so a reply changes the type. Use it **everywhere** a parser extracted `client_name` (sessions, rituals, work preview).
  **Never** leave a client record without `client_id` (an orphan).
- preview flow: `arcana/handlers/work_preview.py` (pattern from Nexus tasks: pending → preview → [✅ Save] → write)
- intent ambiguity dialogs: `arcana/handlers/intent_resolve.py` — `ask_practice_or_nexus`, `ask_clarify_or_new`,
  `ask_ritual_disambiguation`, `ask_ritual_self_or_client`
- Spreads and rituals keep money (amount / paid / source) in their own record; they do **not** write to finance
  (`core/payment.py`). The Arcana cash register is `core/cash_register.py`; the self client is excluded from income.
- Client types: Self / Paid / Free.
- Canonical card names: `core.preprocess._tarot_card_names_ru()`.
