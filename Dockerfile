# ── Stage 1: build frontend ───────────────────────────────────────────────────
FROM node:20-slim AS frontend
WORKDIR /frontend
COPY miniapp/frontend/package*.json ./
RUN npm ci
# public/ отдельным слоем: правка src не копирует картинки заново. Vite в dist его не кладёт (SKIP_PUBLIC_COPY):
# картинки попадают в образ один раз, слоем во второй стадии.
COPY miniapp/frontend/public ./public
COPY miniapp/frontend/index.html miniapp/frontend/atelier.html miniapp/frontend/vite.config.js miniapp/frontend/vite.booking.config.js ./
COPY miniapp/frontend/src ./src
RUN SKIP_PUBLIC_COPY=1 npm run build

# ── Stage 2: Python runtime ───────────────────────────────────────────────────
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Картинки (колоды, иконки) — самый тяжёлый и самый редко меняющийся слой, поэтому первым: пересобирается
# только вместе с самим public/ (#556). Лежат сразу в dist, откуда их раздаёт Mini App.
COPY miniapp/frontend/public ./miniapp/frontend/dist

COPY requirements.txt .
COPY packages ./packages
RUN pip install --no-cache-dir -r requirements.txt

# Собранный фронт из стейджа frontend (без node/node_modules в финальном образе). До Python-кода: правка
# бота не пишет этот слой заново.
COPY --from=frontend /frontend/dist ./miniapp/frontend/dist

# Только то, что читают боты и скрипты на сервере. Новая папка с кодом или файл, читаемый во время работы,
# добавляется сюда (сторож: tests/test_docker_image.py).
# Реестры колод: корневой читает core/preprocess.py, второй — miniapp/backend/tarot.py.
COPY deck_cards.json alembic.ini ./
COPY miniapp/frontend/public/decks/deck_cards.json ./miniapp/frontend/public/decks/
COPY alembic ./alembic
COPY evals ./evals
COPY tools ./tools
COPY scripts ./scripts
COPY zarya ./zarya
COPY miniapp/__init__.py ./miniapp/
COPY miniapp/backend ./miniapp/backend
COPY arcana ./arcana
COPY nexus ./nexus
COPY core ./core

# Версия образа для старт-пинга в мониторинг. .git в образ НЕ копируется
# (.dockerignore), git внутри контейнера не работает — печём ВРЕМЯ СБОРКИ
# (+ короткий SHA коммита, если deploy передал --build-arg GIT_SHA). Слой
# пересобирается всегда, когда менялся код (его parent — слои `COPY` выше), → свежий
# деплой = свежий BUILD_STAMP. Старое время в мониторинге = контейнер не
# перечитал код. GIT_SHA пуст → стамп = только время сборки, без мусора.
ARG GIT_SHA=
# ENV — чтобы `docker exec … printenv GIT_SHA` и лог старта показывали, какой коммит реально крутится.
ENV GIT_SHA=${GIT_SHA}
RUN printf 'built %s%s' "$(date -u +%Y-%m-%dT%H:%MZ)" "${GIT_SHA:+ · $GIT_SHA}" > /app/BUILD_STAMP
# Тема того же коммита для сообщения «deployed» (atelier). Не передана → пусто, строки темы нет.
ARG GIT_SUBJECT=
ENV GIT_SUBJECT="${GIT_SUBJECT}"

CMD ["python", "-m", "nexus.nexus_bot"]
