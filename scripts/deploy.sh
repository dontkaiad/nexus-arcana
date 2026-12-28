#!/usr/bin/env bash
set -euo pipefail
# One lock with the deploy of the Atelier (#415): two image builds at once do not fit in the memory of the server.
exec 9>"${DEPLOY_LOCK:-$HOME/.deploy.lock}"
if ! flock -w 900 9; then echo "deploy aborted: another deploy holds the lock for 15 minutes" >&2; exit 1; fi
cd /home/kai/nexus-arcana
git pull origin main
# Nexus and Arcana are stamped with the last commit outside zarya/ (their image has none of it): a commit that only
# touches Zarya leaves the image, and so the two containers, as they are (heylark-infra#1).
GIT_SHA=$(git log -1 --format=%h -- . ':(exclude)zarya')
GIT_SUBJECT=$(git log -1 --format=%s -- . ':(exclude)zarya')

# #222/#23: docker compose build ВСЕГДА заворачивает вывод в attestation
# manifest + manifest list, даже с build.provenance/sbom:false в
# docker-compose.yml (баг/ограничение compose v5, COMPOSE_BAKE=false тоже
# не спасает) -> новый image ID на КАЖДОЙ сборке даже при 100% кеше ->
# лишние рестарты контейнеров + задвоенные/затроенные пинги деплоя.
# Голый `docker buildx build --provenance=false --sbom=false --load`
# СТАБИЛЕН между одинаковыми сборками — собираем образы напрямую, а
# `docker compose up -d` (без --build) пересоздаёт только то, что реально
# изменилось.
docker buildx build --provenance=false --sbom=false --load \
  -f docker/postgres/Dockerfile -t nexus-arcana-db:latest docker/postgres
docker buildx build --provenance=false --sbom=false --load \
  --build-arg GIT_SUBJECT="$GIT_SUBJECT" \
  --build-arg GIT_SHA="$GIT_SHA" -t nexus-arcana-bots:latest .
# SHA последнего коммита, трогавшего входы сборки Зари (zarya/build-inputs.txt), а не HEAD:
# иначе образ и контейнер Зари менялись бы на каждом деплое.
ZSHA=$(git log -1 --format=%h -- $(cat zarya/build-inputs.txt))
docker buildx build --provenance=false --sbom=false --load \
  --build-arg GIT_SHA="$ZSHA" -f zarya/Dockerfile -t zarya-bot:latest .

# Pre-migration backup (ADR-0014). Every failure below stops the deploy before
# alembic and before `docker compose up -d`: set -e plus explicit checks, no
# pipe or redirect hides an exit code.
umask 077
BACKUP_DIR="$HOME/backups"
BACKUP_KEEP=7
# ~/backups is shared with cron dumps and manual snapshots: an existing
# directory keeps its mode and content, only a directory created here gets 700.
if [ ! -d "$BACKUP_DIR" ]; then
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
fi

DB_BYTES=$(docker exec nexus-arcana-db psql -U kai -d nexus_arcana -Atc "SELECT pg_database_size(current_database())")
FREE_BYTES=$(df --output=avail -B1 "$BACKUP_DIR" | tail -n 1 | tr -d ' ')
NEED_BYTES=$(( DB_BYTES + 268435456 ))
if [ "$FREE_BYTES" -lt "$NEED_BYTES" ]; then
  echo "backup aborted: free $FREE_BYTES bytes, need $NEED_BYTES" >&2
  exit 1
fi

BACKUP_TS=$(date +%F_%H%M%S)
BACKUP_TMP=$(mktemp "$BACKUP_DIR/.predeploy_nexus_arcana_${BACKUP_TS}.XXXXXX")
trap 'rm -f "$BACKUP_TMP"' EXIT
if ! docker exec nexus-arcana-db pg_dump -U kai -d nexus_arcana -Fc > "$BACKUP_TMP"; then
  echo "backup aborted: pg_dump failed" >&2
  exit 1
fi
if [ ! -s "$BACKUP_TMP" ]; then
  echo "backup aborted: dump is empty" >&2
  exit 1
fi
if ! BACKUP_ENTRIES=$(docker exec -i nexus-arcana-db pg_restore -l < "$BACKUP_TMP" | grep -c '^[0-9][0-9]*;'); then
  BACKUP_ENTRIES=0
fi
if [ "$BACKUP_ENTRIES" -lt 1 ]; then
  echo "backup aborted: pg_restore -l shows no entries" >&2
  exit 1
fi
BACKUP_FILE="$BACKUP_DIR/predeploy_nexus_arcana_${BACKUP_TS}.dump"
chmod 600 "$BACKUP_TMP"
mv "$BACKUP_TMP" "$BACKUP_FILE"
trap - EXIT
echo "backup ok: $BACKUP_FILE ($BACKUP_ENTRIES entries)"
# Rotation touches ONLY predeploy_nexus_arcana_*.dump (cron nexus_arcana_*, pre_*, auth_*, santa_* stay).
ls -1t "$BACKUP_DIR"/predeploy_nexus_arcana_*.dump | tail -n +$(( BACKUP_KEEP + 1 )) | xargs -r rm -f --

docker compose run --rm nexus alembic upgrade head
docker compose up -d

# Disk hygiene AFTER a successful `up -d` (the new containers already hold their images). Removes only the build cache: first everything
# unused for 24 hours, then the oldest entries until it fits in 5 GB (two calls: with `--filter` the size limit would see old entries only),
# and images without a name (dangling: the previous build of a tag). Named images and volumes are NOT touched: no `-a`, no `--volumes`.
# A failure here never fails the deploy: `|| echo` keeps `set -e` quiet, `timeout` keeps a stuck prune from holding the deploy.
timeout 300 docker builder prune --force --filter "until=24h" || echo "prune skipped: build cache"
timeout 300 docker builder prune --force --max-used-space 5gb || echo "prune skipped: build cache size"
timeout 300 docker image prune --force || echo "prune skipped: images"
echo "deploy done: $(date -u +%FT%TZ)"
