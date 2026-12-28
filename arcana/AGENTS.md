# AGENTS.md — the rules of Arcana

On top of the root [AGENTS.md](../AGENTS.md). Read both bots before writing UX: [docs/agents/primitives.md](../docs/agents/primitives.md).

- client from text: `arcana/handlers/new_client.py:known_or_ask` (for the owner's own sessions:
  `core/client_resolve.py:resolve_self_client`). Only the whole name or a known variant (the linked person's other
  names), in any case (`core/name_case.py`), gives an id by itself; a part of a name, a new one or two cards that fit are
  **asked** («Завести клиента?», similar cards first) and the parsed record waits until the answer. A reading, a ritual,
  a work or a client photo never creates a card by itself. **Never** leave a client record without `client_id` (an orphan).
- preview flow: `arcana/handlers/work_preview.py` (pattern from Nexus tasks: pending → preview → [✅ Save] → write)
- intent ambiguity dialogs: `arcana/handlers/intent_resolve.py` — `ask_practice_or_nexus`, `ask_clarify_or_new`,
  `ask_ritual_disambiguation`, `ask_ritual_self_or_client`
- Spreads and rituals keep money (amount / paid / source) in their own record; they do **not** write to finance
  (`core/payment.py`). The Arcana cash register is `core/cash_register.py`; the self client is excluded from income.
- Client types: Self / Paid / Free.
- Canonical card names: `core.preprocess._tarot_card_names_ru()`.
