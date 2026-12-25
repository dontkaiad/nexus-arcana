# Workflow: issues, ADRs

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Workflow: issues first

- **Issues** track every bug, feature, non-trivial or deferred task. Bug: describe it, `gh issue create` with a label
  and a type, get `#N`, commit with `fixes #N`. Feature: issue with acceptance criteria, `closes #N` in the commit that implements it.
- **Tasks live only in GitHub Issues.** No `BACKLOG.md` or any other to-do file in the repo (root or `docs/`). Deferred work or
  "when its turn comes" → `gh issue create` (label `tech-debt` / `feature` / `bug` plus `priority:*`). Anything private
  (servers, dumps, backups, dated reminders) is not put into Issues: hand it to the owner as a list.
- **A trivial chore** (tool init, a config or doc file, a small fix) needs no issue: a conventional commit is enough
  (`chore(scope): subject`, `docs(scope): subject`, `feat(scope): subject`).
- `fixes #N` / `closes #N` only in the commit that really closes a tracked issue. "What" goes in the commit message,
  "why" goes in an ADR under `docs/CASES/`.
- The backlog: https://github.com/dontkaiad/nexus-arcana/issues

## ADR — architecture decision records

Each significant architectural decision is an ADR in `docs/CASES/`: what was chosen, which alternatives were considered and
why they were rejected, trade-offs, rationale. An ADR is a pure engineering artifact.

- **Privacy rule**: an ADR contains only engineering rationale. Never interview answers, "here I am unsure" notes, or any
  meta about gaps in the author's knowledge. Personal preparation material does not live in the repo.
- **Evals rule**: any change touching evals (dataset, metrics, thresholds) is recorded as a case in `docs/CASES/` (same format as
  the existing ones): what is checked, metrics before and after, 2–3 examples «input → expected output»; fictional names only
  (Тучка, Пончик, Рыжик).
