# ADR-0014 — Automated deployment: forced command + deploy marker

- **Status:** Accepted
- **Date:** 2026-06-25, updated 2026-12-19 (plain `ssh` instead of a third-party action, #390)
- **Relates to:** ADR-0010 (direct cutover; `deploy.sh` runs `alembic upgrade head`)
- **Code conforms to:** `.github/workflows/deploy.yml`
- Update this ADR in the same PR that changes the deploy workflow or the
  forced-command contract on the VPS.

## Context

Every push to `main` needs to reach the VPS without a manual SSH session — for speed
and because a skipped manual step is how "green locally" silently diverges from prod
(container not rebuilt, migration not applied).

What shaped the design:

1. **"SSH connected" ≠ "deploy succeeded"** — a container that didn't rebuild still
   runs; a clean SSH connection is not sufficient evidence.
2. **The first version used `appleboy/ssh-action`.** It hid the exit code of the remote
   command, verified no host key, was pinned by tag, and downloaded its own binary from
   github.com on every run: on 2026-12-18 one deploy failed before reaching the server
   because that download did not connect.

## Decision

**GitHub Actions → the runner's own `ssh` → forced command → `deploy.sh` on the VPS, verified by a deploy marker.**

- **Forced command in `~/.ssh/authorized_keys`:**
  `command="<deploy user>/deploy.sh"` — whatever command the client sends (the workflow sends the word `deploy`), the server
  runs only `deploy.sh`. Least privilege: the Actions key cannot execute arbitrary commands on prod, only this one
  auditable script.

- **Plain `ssh`, no third-party action that fetches programs at run time.** The key comes from `SSH_PRIVATE_KEY` into a file
  with mode 600 under `$RUNNER_TEMP`; an `if: always()` step removes it. The only other action is the owner's
  `ops-notify`, pinned by SHA.

- **The host key is checked.** `SSH_KNOWN_HOSTS` holds one line, `deploy-target <key type> <key>`; `ssh` runs with
  `StrictHostKeyChecking=yes`, `HostKeyAlias=deploy-target` and no global known_hosts. A wrong key stops the connection
  before authentication, so nothing runs on the server. The secret names no address.

- **Limits:** `timeout 20m` around `ssh`, `ConnectTimeout=30`, `ServerAliveInterval=30` with 6 misses.

- **The log of a public repository gets no address and no fingerprint.** `ssh` writes its own messages to a file (`-E`);
  on a failure the step prints only the kind (host key check, refused key, connection, timeout, `deploy.sh`) and the exit
  code. The output of `deploy.sh` is not touched: stderr goes to the log, stdout to a file for the next step.

- **Success needs both** a zero exit code of `ssh` (the exit code of `deploy.sh`) **and the marker**: `deploy.sh` uses
  `set -euo pipefail` and prints `deploy done` as its final line, only on success. "Verify deploy marker" (`if: always()`)
  fails the run without it.

- **Telegram:** `ops-notify` posts "deploy ok" for the bots whose code changed and "deploy failed" to all three topics
  ([ADR-0042](0042-ops-alerts-template.md)).

- **`deploy.sh` runs on the VPS; its source is `scripts/deploy.sh`** (the copy on the VPS is installed by hand): `git pull`,
  image builds, a database dump, `alembic upgrade head`, `docker compose up -d`.

## Alternatives considered

- **Manual SSH deploy** — rejected: gets skipped under time pressure, produces
  non-atomic deploys (pull without rebuild, migration without restart), and leaves
  local/prod divergence undetected until a user-visible failure.
- **Full SSH access for Actions** (no forced command) — rejected: gives the deploy key
  arbitrary shell on the prod box; one leaked secret = full compromise. The forced
  command constrains the key to one known, auditable operation.
- **Separate CD service** (Coolify, Woodpecker, self-hosted runner) — rejected:
  overkill for one VPS running two bots; adds an always-on daemon with its own attack
  surface and maintenance burden.
- **Keeping the action, pinned by SHA** — rejected: the SHA pins the wrapper, not the binary it downloads at run time.
- **`ssh-keyscan` on the runner, or `StrictHostKeyChecking=accept-new`** — rejected: every run starts empty, so either one
  trusts whatever answers, which is no check.

## Consequences

- Every push to `main` produces a deterministic, audited deploy with a marker-verified
  success signal and a Telegram alert on failure.
- **`deploy.sh` is versioned in the repo** (`scripts/deploy.sh`). The forced command still runs the copy in the deploy user's home, so a change
  reaches the server only when that copy is replaced by hand (copy to a temporary file next to it, `bash -n`, then an atomic `mv`). The repo is the
  reviewed source; the least-privilege boundary of the key is unchanged.
- **Auto-migration (`alembic upgrade head`) runs on every deploy.** Fast forward path;
  rollback requires manual `alembic downgrade` on the VPS or a restore from the pre-migration backup (next item).
- **Pre-migration backup (implemented).** Right before `alembic upgrade head` the script runs `pg_dump -Fc` into a temporary file under `~/backups`
  (directory mode 700, dump mode 600), checks free space, checks that the dump is non-empty and that `pg_restore -l` lists entries, only then renames
  it to `predeploy_nexus_arcana_<date>_<time>.dump` and keeps the last 7 of **that prefix only**; the shared directory (cron dumps, manual snapshots)
  keeps its mode and content, only a directory created by the script gets mode 700. Any failure stops the script before `alembic` and `docker compose up -d`.
- **A new server or a regenerated host key** fails the deploy at the host key check until `SSH_KNOWN_HOSTS` is updated.
  The new value is compared with `ssh-keygen -lf` run on the server itself before it is stored.
- **A connection problem is diagnosed from the owner's machine:** the run log says only the kind of failure.
- The bash of the deploy and verify steps is run by `tests/test_ops_workflows.py` with a stand-in `ssh`.
