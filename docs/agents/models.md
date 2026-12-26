# Model calls and money

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Money: model routing, cache, resilience

The owner pays for every token. A call picks a **role**, not a model: `ask_claude(prompt, role="parse")`. Roles, their
models, thinking mode and cache live in `core/models.py` — the only place. A rollback or a move to a new model is the env
`MODEL_<ROLE>`, with no code change.

- **Haiku roles**: everything that does not need deep reasoning — classifier, routing, JSON parsers, spell, short live
  text, rerank and the answer from memory.
- **Sonnet roles**: only tarot interpretations (`narrative`), budget analysis (`analysis`), photos (`vision`), ADHD advice and the
  weather tip (`wellbeing`), spread summary (`summary`). Allowed files: `SONNET_ROLE_FILES` in `tests/test_models_audit.py`.
- **Opus: never** without the owner's explicit permission. A new Sonnet call site needs the owner's decision.
- A `claude-…` literal outside `core/models.py`, `core/config.py`, `core/claude_client.py` is forbidden. Guard: `tests/test_models_audit.py`.
- Prompt caching of the system prompt is set by the role (`cache_ttl` in `core/models.py`, env `CACHE_TTL_<ROLE>`).
  No duplicate queries to the database or to an LLM.
- **Not allowed**: Sonnet for parsing one or two fields; Sonnet for intent classification; an LLM where a regexp does it;
  whole long files pulled into context.

### Resilience of LLM calls (mandatory)

Every Anthropic call goes **only** through `core/claude_client.py` — `_create_message` under the `retry_transient` decorator: up to 3
attempts, exponential backoff with jitter, `Retry-After` respected for 429, 60 s timeout per request, the SDK's own
retries off (`max_retries=0`). Only the transient is retried (429 / 5xx / timeout / connection); other 4xx are not retried and
fall back gracefully (`""` / `{}`). Whisper in `core/voice.py` follows the same pattern.

Any **new** LLM call (any provider) goes through this wrapper or repeats its pattern. A direct `client.messages.create` outside
`core/claude_client.py` is a bug. Guard: `tests/test_llm_retry.py`.

Voice messages are enabled in both bots: OpenAI Whisper through `core/voice.py` (needs `OPENAI_API_KEY`).
`transcribe` returns `None` only when the key is missing and raises `Failed` when the words cannot be had now: the bot
then keeps the recording in `data/voice_kept/` for at most 48 hours and reads it later (`core/voice_kept.py`).

- ❌ Sonnet where Haiku does it; a model name in code instead of a role.

## Multi-provider

This repository uses Anthropic Claude (Haiku and Sonnet) by design: Nexus and Arcana contain only use cases that are
clean for that provider. Other projects of the owner may use other providers for other tasks, depending on each provider's
compliance. When adding a feature, check that the use case does not violate the Anthropic Usage Policy. There is no
multi-provider strategy document in the repo.
