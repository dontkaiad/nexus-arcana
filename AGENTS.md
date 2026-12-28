# AGENTS.md

Rules for any coding agent (and any human contributor) working in this repository. A table of contents: what holds for every
change is here, the rest is opened when the task needs it. Commands are written from the repository root.

Telegram bots and web on a shared `core/`: ☀️ **Nexus** (masculine, personal assistant), 🌒 **Arcana** (feminine, CRM of a tarot
practice), ⭐ **Zarya** (booking). Public GitHub repository `dontkaiad/nexus-arcana`.

## Privacy: the repository is public

Never write into any tracked file (README, `docs/`, any `.md`, code, tests, fixtures), a GitHub Issue, a PR or a commit message:

- legal, financial or medical details of the owner or of anyone else; real amounts (income, expenses, debts, rent, any money);
- real names of people other than the owner's public pseudonym «Кай» (relatives, friends, creditors, clients, third parties);
- real telegram ids, phones, emails, addresses, hosts, IPs, server paths, home directories of a machine;
- brands of real purchases and shops;
- texts of real messages of the owner or of the owner's clients;
- tokens, keys, `.env` content.

May be mentioned publicly: the name «Кай», the handles @hey_lark, @nexus_kailark_bot, @arcana_kailark_bot, @dontkaiad;
ADHD-friendly UX as a design principle; architecture, technologies, patterns; generic feature descriptions («debt tracking»,
«budget data», «category limits»).

- Fixtures and examples use fictional names only (for cats: Тучка, Пончик, Рыжик) and neutral placeholders. In a commit
  message generalise: «a message with Latin brand names», not the text.
- Private material lives in `.env` (ignored), in `CLAUDE.local.md` (ignored), and in the owner's memory outside the repo.
- Run every new issue, document and commit through these rules **before** publishing. When in doubt whether a fact may
  be mentioned: do not mention it.
- If private data reaches a pushed commit, tell the owner at once and propose the fix; do not wait to be noticed.

## Commit authorship

Every commit is authored by one identity: **`Kai Lark <noreply@heylark.dev>`**, author and committer. There is no other
address and no personal email. History is not rewritten.

- Forbidden in a commit message: a `Co-Authored-By` trailer or a "Generated with …" signature of any AI tool, any mention
  of an AI assistant or model as a co-author, a robot emoji as a signature. If a tool adds a signature on its own, rewrite
  the message before pushing.
- Format: `type(scope): subject (fixes #N)`. The body, if needed, does not mention tools.
- Before committing, check both identities, one variable per call (`GIT_AUTHOR_*` / `GIT_COMMITTER_*` environment variables
  override `git config`):
  `git var GIT_AUTHOR_IDENT && git var GIT_COMMITTER_IDENT` must show exactly this author.
- A pull request is merged by a local squash (`git merge --squash`, push to `main`, close the PR with the hash): the
  GitHub button takes the author address from the account settings, not from this rule.
- This applies in every environment: local, web, mobile, scheduled and cloud sessions.

## Every change

- **Tests: only the related ones, then stop.** Run only the tests that relate to the change. They passed: stop. No full local run, no second run of what is green, no extra checks «to be sure»: the full run is CI's job. The same holds for every sub-agent.
- **Issues first.** Every bug, feature or deferred task is a GitHub Issue; no to-do files.
- **Layers:** `handler → repo → pg_*_repo → Table`. **A handler never calls the PG adapter and never writes SQL**; writing to
  tables around the repo layer is a bug.
- **A parallel implementation is a bug:** look in `core/` and the sister bot before writing.
- **No paid runs** (model calls made by you: evals, batches) without the owner's «да».
- **Production data** changes only after the owner's explicit «go apply» (`--apply` of any script).
- No TODO «the owner will finish this»: if stuck, hand the question back with a list of options.
- A module brings its card in `docs/map/`, and a change of its tables or files updates the card (a test checks the names).

## Do not break what works

Mandatory before writing code:

1. Read the current version of the file, not what you remember of it.
2. Read **all related tests**: `grep -rn "name" tests/`.
3. Find every caller of the function or class you change: `grep -rn "function_name(" arcana/ nexus/ core/ miniapp/`.
4. Check the task is not already done: the last ten commits and the current code.
5. Read the open [GitHub Issues](https://github.com/dontkaiad/nexus-arcana/issues).

After the change: the related tests are green (not "the new ones are green, the old ones failed before"), and the frontend build is clean if the frontend changed.

Sources of truth: code → [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (overview), [docs/specs/](docs/specs/) (domain contracts),
[docs/CASES/](docs/CASES/) (ADRs), [docs/EVALS.md](docs/EVALS.md). Old specs from outside the repo are not code: when
they disagree, the code is right.

## Doing this → read that

| Doing | Read |
|---|---|
| a bug or a feature, a commit, an ADR | [workflow](docs/agents/workflow.md) |
| anything in a bot: UX, reminders, dates, pending state, the voice of a bot | [primitives](docs/agents/primitives.md) |
| anything in `arcana/` | [arcana/AGENTS.md](arcana/AGENTS.md) |
| a screen (`miniapp/frontend/`) | [miniapp/frontend/AGENTS.md](miniapp/frontend/AGENTS.md) |
| a table, a migration, a query | [data](docs/agents/data.md), the card in the next table, then [tests](docs/agents/tests.md) |
| running tests | [tests](docs/agents/tests.md) |
| a model call, anything that costs money | [models](docs/agents/models.md) |
| an error, a log line, an alert | [alerts](docs/agents/alerts.md) |
| reactions, routers | [telegram](docs/agents/telegram.md) |
| deploy, compose, files that survive a deploy | [deploy](docs/agents/deploy.md) |
| merging a PR with a migration, rights, a data move or money | [review](docs/agents/review.md) |
| writing a spec, outside agents over MCP | [specs](docs/agents/specs.md) |
| where something lives in the repo | [structure](docs/agents/structure.md) |

## Where the data of each thing lives

[memory](docs/map/memory.md) · [people](docs/map/people.md) · [cats](docs/map/cats.md) · [tasks](docs/map/tasks.md) ·
[lists](docs/map/lists.md) · [notes](docs/map/notes.md) · [Atelier](docs/map/atelier.md) · [booking](docs/map/booking.md) ·
[Arcana](docs/map/arcana.md) · [finance](docs/map/finance.md)
