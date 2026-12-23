#!/usr/bin/env bash
# Локальный прогон «как в CI»: одноразовый Postgres с pgvector, свежие миграции, pytest, контейнер удаляется.
# Рабочая база и .env не участвуют. Аргументы уходят в pytest: scripts/test.sh tests/test_x.py -q
# Полный прогон (без путей к тестам) идёт параллельно: pytest-xdist, у каждого процесса своя база и своя папка data/ (tests/conftest.py).
# Прогон отдельных файлов и -k идёт в один процесс: запуск воркеров дороже, чем сами тесты.
# TEST_WORKERS=0 — один процесс всегда; TEST_WORKERS=N — ровно N воркеров; свой -n в аргументах главнее.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv312/bin/python}"
NAME="nexus-arcana-test-db-$$"                       # своё имя и свободный порт: два прогона не мешают друг другу
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$NAME" --tmpfs /var/lib/postgresql/data -e POSTGRES_USER=kai -e POSTGRES_PASSWORD=test \
  -e POSTGRES_DB=nexus_arcana_test -p 127.0.0.1::5432 pgvector/pgvector:pg16 >/dev/null
PORT="$(docker port "$NAME" 5432/tcp | head -n 1 | sed 's/.*://')"
for _ in $(seq 1 60); do
  docker exec "$NAME" pg_isready -h 127.0.0.1 -U kai -d nexus_arcana_test >/dev/null 2>&1 && break
  sleep 1
done
export TEST_DATABASE_URL="postgresql+psycopg2://kai:test@127.0.0.1:$PORT/nexus_arcana_test"
DATABASE_URL="$TEST_DATABASE_URL" "$PY" -m alembic upgrade head
# тестам страниц нужен свежий фронт, как в CI
if [ -d miniapp/frontend/node_modules ]; then (cd miniapp/frontend && npm run build >/dev/null); fi
WORKERS="${TEST_WORKERS:-}"
if [ -z "$WORKERS" ]; then
  WORKERS=auto
  for a in "$@"; do case "$a" in -n|-n[0-9]*|--numprocesses*|-k|-k*|*.py*|tests|tests/*) WORKERS=0 ;; esac; done
fi
PARALLEL=()
if [ "$WORKERS" != "0" ]; then PARALLEL=(-n "$WORKERS" --dist loadfile); fi
"$PY" -m pytest -p no:cacheprovider ${PARALLEL[@]+"${PARALLEL[@]}"} "$@"
