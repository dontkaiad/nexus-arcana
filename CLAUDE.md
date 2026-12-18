# CLAUDE.md

@AGENTS.md
@CLAUDE.local.md

`AGENTS.md` holds the project rules for any agent. `CLAUDE.local.md` is git-ignored and holds personal rules (style,
ergonomics, local paths); on a fresh clone it is absent.

This file is tracked and public: never put private data into it (see "Privacy" in AGENTS.md).
Below is only what concerns Claude Code itself.

## Sub-agents

The repo has no sub-agents of its own. The `.claude/` folder is in `.gitignore`, so an agent file that must land in the
repo is added with `git add -f .claude/agents/<name>.md`.

## Skills

Project skills live in `.claude/skills/` (the folder is git-ignored, same `git add -f` rule).

## Claude Code on the VPS

Compliance (the general rule is in AGENTS.md → Deploy): never run Claude Code CLI under a subscription OAuth login on the
VPS (ban risk), no headless sub-agents under a subscription, no third-party harnesses. Devops flow: Claude Code on the
owner's machine → SSH → the VPS.
