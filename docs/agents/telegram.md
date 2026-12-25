# Telegram

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Telegram reactions

Only these are supported: ⚡🔥👌🏆✍️💅🫡🌚❤️‍🔥🤓😈🤔🤡👀. Any other reaction fails with a `ValidationError`.
Reactions are bound to intents in `arcana/handlers/reactions.py:ARCANA_REACTION_MAP`.

- ❌ Registering handlers on a router when they belong on `dp`.
- ❌ Attaching one `Router` to two Dispatchers — aiogram refuses; make a factory `make_xxx_router()`.
