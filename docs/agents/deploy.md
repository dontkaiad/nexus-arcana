# Deploy and what lives on disk

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Deploy

`push` to `main` → workflow **Tests** (lint, frontend tests and build, migrations, pytest, offline evals) → if green, workflow
**Deploy** over SSH → `deploy.sh` on the server ([ADR-0014](../CASES/0014-deploy-forced-command-marker.md)):

0. take the lock `~/.deploy.lock`, shared with the Atelier's deploy (15 minutes, then the deploy stops);
1. `git pull`, build images;
2. a database dump before the migration (no dump → the deploy stops);
3. `alembic upgrade head`, `docker compose up -d`.
4. after a successful `up -d`: remove the build cache unused for 24 hours, cap the rest at 5 GB, remove unnamed images (no `-a`, no `--volumes`; a failure here does not fail the deploy).

- Success is the line `deploy done` in the output.
- The script's source is `scripts/deploy.sh`, but the copy on the server is installed by hand: editing the script in the repo
  does not reach production by itself.
- Compose services: `db` (Postgres 16 + pgvector), `nexus` (the Mini App backend runs in the same process), `arcana`, `zarya`.
- A manual redeploy is the `workflow_dispatch` of Deploy (no tests, deliberately).
- Switching the backup model provider off and on: [models](models.md#multi-provider).
- Whatever must survive a deploy on disk lives in `data/` (a volume): take the path from `core/data_paths.py:data_db_path`.

Compliance on the VPS:
- Allowed: the bots and the backend with `ANTHROPIC_API_KEY`, Postgres, scripts through an API key.
- **Not allowed**: an agent CLI logged in with a personal subscription (OAuth), headless sub-agents under a subscription,
  third-party harnesses. Devops flow: the agent works on the owner's machine → SSH → the VPS.

### Infra

- `*.db` is in `.gitignore`; SQLite files are created on first run.
- Cloudinary credentials are in `.env`: `CLOUDINARY_URL=cloudinary://<key>:<secret>@<cloud>`.
- `run.sh` runs locally: auto-pull every 30 s + watchfiles (hot reload).
- `.claude/` and `CLAUDE.local.md` are in `.gitignore`: a tool-specific folder is added to the repo with `git add -f`.
- ❌ A SQLite file in the repo root instead of `data/` → wiped by a deploy.
