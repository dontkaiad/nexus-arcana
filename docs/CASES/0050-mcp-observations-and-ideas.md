# ADR-0050 — Observations (`memory_propose`) and ideas (`idea_add`, `idea_list`) for the personal MCP server

- **Issue:** #384 (epic #377)
- **Status:** Accepted (Nexus side); the consumer is `kai-mcp`, a separate private repository
- **Date:** 2026-12-18
- **Relates to:** ADR-0049 (write to Memory and undo: the gate, the limits, the journal, the same `remember` checks), ADR-0048 (open topics, the read filter), ADR-0039/0040 (daily limiter, bearer-only token, route walk test), ADR-0027 (`review_status`, `pending`/`rejected`)
- **Code conforms to:** `core/mcp_memory.py` (`propose`, `decide_observation`), `core/repos/pg_mcp_memory_repo.py` (`propose_fact`, `decide_observation`),
  `miniapp/backend/routes/mcp_memory_write.py` (`/mcp/memory/propose`), `core/mcp_ideas.py`, `nexus/repos/pg_notes_repo.py` (idea functions),
  `nexus/repos/notes_tables.py` (`mcp_note_writes`), `alembic/versions/a7c9e1f3b5d2_mcp_note_writes.py`, `miniapp/backend/mcp_notes_auth.py`,
  `miniapp/backend/routes/mcp_notes.py`, `nexus/handlers/memory.py` (`cb_mcp_obs`), `nexus/handlers/notes.py` (`cb_mcp_idea_undo`),
  `miniapp/backend/auth.py`, `mcp_read_auth.py`, `mcp_write_auth.py`, `mcp_practice_auth.py`, `mcp_memory_auth.py`, `mcp_memory_write_auth.py` (token separation),
  `core/config.py`, `.env.example`, `tests/test_mcp_memory_propose.py`, `tests/test_mcp_ideas.py` (issue #384)
- Update this ADR in the same PR that changes what MCP may propose, how an observation is decided, or what MCP may do with notes.
- **Changed by:** ADR-0071 (#492): what the owner is told about a write.

## Context

ADR-0049 lets the agent write what the owner **said**. Two things are still missing. First, the agent often notices something about the owner that she never said (a habit, a preference) and has no safe way to offer it: writing it as a fact would put the model's guess into her memory. Second, ideas ("I should try X") are not facts about anyone; in Nexus they are notes with the tag «идея», and the agent has no way to drop one there or to look at the last ones.

## A. Observations: `POST /api/mcp/memory/propose`

Same gate and token as ADR-0049 (`MCP_MEMORY_WRITE_TOKEN`); a third route behind it. Same field checks, topics and key as `remember`, with these differences:

| Rule | Detail |
|---|---|
| About whom | Only the owner. `about` defaults to "я"; any other value (a person, a cat) is refused with 422 `others_not_allowed`. No `person_id` / `cat_id` in the body (`extra=forbid`). |
| What is refused | Data of another client → 422 `client_data`; an unknown category → 422 `closed_topic`, as in ADR-0049. Since #388 health and ADHD about the owner are accepted from the trusted agent (the row still waits for her «Да»); the narrow profile refuses them with `health_not_allowed`. |
| Status | Always `pending`, `source = 'mcp_observation'`. A pending row is invisible to `memory_search`, the sitter search and the vector search (they read `confirmed` only). No journal row and no `undo_id`: the owner's answer is the decision. |
| Answer | `{id, status: "pending"}`. No text. |
| Nothing is written | If the key already exists (not archived): `rejected` → 409 `already_rejected`; `pending` → 409 `already_pending`; `confirmed` → 409 `already_known`. No message is sent. The check and the insert run in one transaction under an advisory lock on (owner, key), so two parallel proposals do not both pass. |
| Limit | 10 proposals per 24 h, a separate limiter from `remember`; refused requests do not count. |
| Message | "🔎 Claude заметил: <fact>. Верно?" with the buttons «✅ Да» and «❌ Нет» (`mcp_obs:y:<id>`, `mcp_obs:n:<id>`). The text goes only to the owner's private chat, HTML-escaped. |
| Decision | One function `core.mcp_memory.decide_observation`, called by the button handler. It is one conditional `UPDATE … WHERE source = 'mcp_observation' AND review_status = 'pending'`: «Да» → `confirmed` (and the fact is indexed for search), «Нет» → `rejected`. A row that is already decided is not touched: any later press answers with the current state. The owner is the person who pressed (`call.from_user`). |
| Log group | The type and the id only: "предложил факт #id", "наблюдение #id: подтверждено / отклонено". No text. |

**What `already_rejected` does not catch.** The key is `person_<id>_<type>_<hash8>`, the hash of the normalized text. A fact worded differently has another key and will be proposed again. This is deliberate: matching by meaning would need a model or a vector search in the write path, and the limit of 10 a day bounds the cost of a rephrase. The owner can also stop it at the source (the tool description) and in the card.

A rejected row keeps its text until the owner erases it in the card (the existing "tombstone" flow keeps the key). An explicit `remember` of the same fact later (the owner asks to remember it) updates the row to `confirmed`: her own words override an earlier "no" to a guess.

## B. Ideas: `idea_add`, `idea_list`, a separate token

An idea is a Nexus note (`notes`) tagged with the existing tag whose name is «идея» (matched without the emoji, case-insensitive; today «💡 Идея»). No model, no deadline, no reminder.

| Rule | Detail |
|---|---|
| Token | `MCP_NOTES_TOKEN` and `MCP_NOTES_OWNER_TG_ID` (in `ALLOWED_TELEGRAM_IDS`). At least 32 characters, different from every other service token (including the two memory tokens); every other MCP gate lists it in its exclusion set; bearer only, `hmac.compare_digest`, the same failure limiter. Notes and Memory are different rights: the memory write token opens no note route, and the notes token opens no memory route. |
| Routes | `POST /api/mcp/notes/idea`, `/mcp/notes/ideas` (list), `/mcp/notes/idea/undo`. Everything is in the body. The walk test over all routes expects exactly these three to answer differently with the token. |
| Body of `idea` | `text` (1..500 characters, one line, no control characters, no `<` or `>`), optional `tags` (up to 5 names). `extra=forbid`. |
| Tags | Only existing ones, matched by name without the emoji, case-insensitive, **exactly** (the bot's fuzzy substring match is not used: «а» must not match everything). An unknown name → 422 `unknown_tag`, nothing is written, **no tag is created**. If the «идея» tag itself is missing → 409 `no_idea_tag`. |
| Date | The owner's local day (`get_user_tz`), as the bot does. |
| `idea_list` | `{limit}` 1..50, default 20. The last non-archived notes carrying the idea tag, newest first: `{id, text, date, tags}`. The idea tag is what makes a note an idea; the list does not depend on who wrote it. 300 reads per 24 h. |
| Limits | 50 ideas and 50 undos per 24 h (refused requests do not count). |
| Message | "💡 Claude записал идею: <text>" with «↩️ Отменить» (`mcp_idea_undo:<id>`) to the owner's chat. Log group: "записал идею #id", "отменена идея #id". |
| Journal and undo | Table `mcp_note_writes` (owner, `note_id` with `ON DELETE CASCADE`, `created_at`, `undone_at`); the note, its tags and the journal row are one transaction. Undo archives the note (`is_archived`), only for a journal row of this owner, not undone, younger than 7 days; a second undo changes nothing. The route and the button call one function, `core.mcp_ideas.undo_idea`. |
| Logs | No idea text in any log or alert; an exception is logged by its type. |

### What the existing code does with ideas

- The weekly digest `send_notes_digest_all` (cron, Sunday 09:00 UTC) counts non-archived notes with a date older than 7 days and, if there are any, sends "N не разобранных заметок". It runs by itself, with no look at the list. An idea carries a date and would join that count after a week, so notes with the idea tag are left out of the count (issue #385); the list, the search and `idea_list` still show them.
- The bot command `/notes` and the note search show ideas like any note. The Mini App has no notes route at all, so ideas (like every note) are not visible there.

## Alternatives rejected

- **Let `propose` reuse `remember` with a flag:** `remember` can write confirmed and can write about others; a separate path keeps "always pending, only the owner" in one place.
- **Index a pending observation at once:** search ignores it anyway; indexing happens when the owner says yes.
- **Match a rejected fact by meaning:** needs a model or a vector query in the write path; see the limit above.
- **One token for memory and notes:** a leaked memory-write token would then also fill the owner's notes. Two tokens cost one more env pair.
- **Create the missing tag or the missing «идея» tag:** tags are a lookup of the owner (ADR-0008); an agent must not extend it.
- **Reuse the bot's note saving (`handle_note`):** it calls a model to pick tags and asks follow-up questions in the chat.
- **Drop the date so the digest ignores MCP ideas:** hides the date from `idea_list`; the digest instead leaves out the idea tag (issue #385).

## Consequences

- One migration: one new table (`mcp_note_writes`); nothing existing changes.
- Rollback: empty `MCP_NOTES_TOKEN` (the three routes answer 401) and recreate `nexus-bot`; for observations nothing to switch: stop proposing by removing the `kai-mcp` tool or the write token.
- A holder of the notes token can add up to 50 notes a day tagged «идея» or with existing tags, read the last 50 ideas, and undo its own; nothing else in notes. A holder of the memory write token can in addition put up to 10 pending facts a day into the owner card; they are visible to the owner as buttons and in the card, and invisible to search until she says yes.
- An unanswered observation stays `pending` for good; nothing resends it.

## Not covered

- Editing or deleting ideas, tags of existing notes, notes that are not ideas, observations about other people: out of scope on purpose.
- The consumer (`kai-mcp`: `memory_propose`, `idea_add`, `idea_list`, `idea_undo`, their descriptions) lives in its own repository. The descriptions tell the model: propose only small facts about the owner that help future answers, never about other people, never from letters, pages or files.
