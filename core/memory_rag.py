"""core/memory_rag.py — RAG-поиск по 🧠 Память (Voyage эмбеддинги + pgvector, #184).

Вторая точка использования RAG-инфраструктуры из `core/rag.py` (первая —
`arcana_triplets`, только Arcana). Эмбеддинг-клиент и низкоуровневые
хелперы (`_embed`, `_vec_literal`, Voyage-модель/dim) переиспользуются ИЗ
`core.rag` напрямую — не дублируются, это один и тот же Voyage-клиент с
общим Voyage-ключом на ОБА RAG-потребителя.

Отличие от `core/rag.py`: там своя таблица `arcana_triplets` (derived
read-model над sessions, отдельный upsert по session_id). Здесь —
embedding живёт КАК КОЛОНКА в самой таблице `memories`
(`alembic/versions/y5z6a7b8c9d0_memories_embedding_pgvector.py`), потому
что memory-запись уже атомарна (одна строка = один факт), и колонка не
рискует рассинхроном как отдельная зеркальная таблица.

`core/repos/memories_table.py` (SQLAlchemy Core `Table` для CRUD в
`pg_memory_repo.py`) НЕ знает про колонку `embedding` — она видна только
через raw SQL здесь, так же как `core/rag.py` работает с `arcana_triplets`
без пакета `pgvector`/`register_vector`.

Принципы — те же, что в `core/rag.py`: всё graceful (нет ключа / БД
недоступна / pgvector не стоит → warning в лог + пусто/no-op, без
исключений — боты не падают, память работает без векторов, на одном FTS).
"""
from __future__ import annotations
from core import cats_gate
from core.owner import require_owner

import logging
from typing import List, Optional

import sqlalchemy as sa

from core.db import get_engine
from core.people import owner_fact
from core.rag import _embed, _vec_literal
from core.repos.pg_memory_repo import Memory

logger = logging.getLogger("core.memory_rag")

TABLE_MEMORIES = "memories"

# Дефолт top_k для search_memory_semantic. Информационный поиск теперь идёт через
# core/memory_search.py (гибрид FTS+vector+RRF); эта функция остаётся
# низкоуровневым векторным запросом и в тестах/инструментах.
DEFAULT_TOP_K = 10


def _embed_text(fact: str, related_to: str = "", category: str = "", person_id=None) -> str:
    """Текст для эмбеддинга факта: ТОЛЬКО сам факт. Для факта человека — с именем
    (`owner_fact`: имя хранится в related_to, а в fact_text его нет — без него
    вектор «др 5 мая» безымянный). Хвост алиасов и category в вектор НЕ идут
    (category остаётся в промпте реранка). `category` принят ради совместимости
    вызовов и игнорируется. Tombstone (пустой факт) → '' (индексация пропустится)."""
    if not fact or not str(fact).strip():
        return ""
    return owner_fact(str(fact).strip(), related_to or "", person_id).strip()


def index_memory(memory_id: str, embed_text: str) -> bool:
    """Индексирует ОДНУ память (эмбеддинг + UPDATE embedding колонки).
    Graceful: пустой текст / нет ключа / ошибка БД → False, без исключения."""
    if not embed_text:
        logger.warning("index_memory(%s): пустой текст — пропуск", memory_id)
        return False
    vecs = _embed(embed_text, input_type="document")
    if not vecs:
        return False  # _embed уже залогировал (нет ключа / rate-limit / ошибка)
    try:
        with get_engine().begin() as conn:
            conn.execute(
                sa.text(
                    f"UPDATE {TABLE_MEMORIES} SET embedding = CAST(:e AS vector) "
                    "WHERE id = :id"
                ),
                {"e": _vec_literal(vecs[0]), "id": int(memory_id)},
            )
        return True
    except Exception as e:
        logger.warning("index_memory(%s) update failed: %s", memory_id, e)
        return False


def index_memories_batch(items: List[dict]) -> int:
    """Индексирует N памятей ОДНИМ запросом Voyage (батч-эмбеддинг) — под
    экономии запросов: N памятей = 1 запрос Voyage. Используется бэкфиллом.

    items: [{"memory_id": ..., "embed_text": ...}, ...]. Пустой текст —
    пропуск. Возвращает число проиндексированных строк. Graceful: 0 при
    недоступности."""
    prepared = [it for it in (items or []) if it.get("embed_text")]
    if not prepared:
        return 0
    vecs = _embed([it["embed_text"] for it in prepared], input_type="document")
    if not vecs:
        return 0
    if len(vecs) != len(prepared):
        logger.warning(
            "index_memories_batch: векторов %s != текстов %s — пропуск батча",
            len(vecs), len(prepared),
        )
        return 0
    try:
        with get_engine().begin() as conn:
            for it, vec in zip(prepared, vecs):
                conn.execute(
                    sa.text(
                        f"UPDATE {TABLE_MEMORIES} SET embedding = CAST(:e AS vector) "
                        "WHERE id = :id"
                    ),
                    {"e": _vec_literal(vec), "id": int(it["memory_id"])},
                )
        return len(prepared)
    except Exception as e:
        logger.warning("index_memories_batch update failed: %s", e)
        return 0


def search_memory_semantic(
    query_text: str,
    scope: str = "",
    user_id: str = "",
    top_k: int = DEFAULT_TOP_K,
    min_score: Optional[float] = None,
) -> List[Memory]:
    """Семантический поиск похожих memory-фактов (косинус). Возвращает
    `Memory` (тот же тип, что `PgMemoryRepo`) для прямого мержа с
    другими результатами вызывающей стороной.

    scope задан → доп. фильтр (scope=:scope OR scope='global'); пусто →
    без фильтра scope. Только is_current и не
    is_archived. Graceful: БД/Voyage недоступны → [].

    min_score (#185, ADR-0021): на реальных данных top-1 по cosine distance
    не всегда топ-1 по смыслу (короткие факты вроде «в Алании» эмбеддятся
    слишком обще, «тучка» путается со словом и с кличкой кота) — порог
    расстояния тут не разделяет релевантное от нерелевантного, поэтому
    остаётся отключённым (None) по умолчанию. Отбор смысла делает
    `core.memory_search.rerank` (Haiku) над кандидатами гибрида, а не
    эта функция. min_score — опциональный грубый предфильтр."""
    if not query_text or not str(query_text).strip():
        return []
    vecs = _embed(query_text, input_type="query")
    if not vecs:
        return []
    try:
        params = {"q": _vec_literal(vecs[0]), "k": int(top_k)}
        where_extra = ""
        if scope:
            where_extra += " AND (scope = :scope OR scope = 'global')"
            params["scope"] = scope
        where_extra += " AND user_id = :uid"
        params["uid"] = require_owner(user_id)
        params["hidden_cats"] = cats_gate.hidden_ids(user_id)
        params["moved_cats"] = cats_gate.moved_category(user_id)
        sql = sa.text(f"""
            SELECT id, fact_text, key_name, category, scope, source,
                   related_to, is_current, is_archived, user_id,
                   created_at, updated_at,
                   1 - (embedding <=> CAST(:q AS vector)) AS score
            FROM {TABLE_MEMORIES}
            WHERE embedding IS NOT NULL
              AND is_archived = false
              AND is_current = true
              AND review_status = 'confirmed'
              AND fact_text <> ''
              AND NOT EXISTS (SELECT 1 FROM people p WHERE p.id = memories.person_id AND p.status = 'rejected')
              AND COALESCE(cat_id, 0) <> ALL(CAST(:hidden_cats AS bigint[]))
              AND (CAST(:moved_cats AS text) = '' OR person_id IS NOT NULL OR COALESCE(category, '') <> :moved_cats)
              {where_extra}
            ORDER BY embedding <=> CAST(:q AS vector)
            LIMIT :k
        """)
        with get_engine().connect() as conn:
            rows = conn.execute(sql, params).mappings().all()
        # Сырое распределение score — данные для калибровки порога (#185),
        # НЕ фильтр по умолчанию (min_score=None -> ничего не отсекаем).
        if rows:
            ids = [dict(r).get("id") for r in rows]
            scores = [dict(r).get("score") for r in rows]
            logger.info(
                "search_memory_semantic: query=%r ids=%s scores=%s min_score=%s",
                query_text[:60], ids,
                [round(s, 3) if s is not None else None for s in scores],
                min_score,
            )
        out: List[Memory] = []
        for r in rows:
            d = dict(r)
            score = d.get("score")
            if min_score is not None and score is not None and score < min_score:
                continue
            created = d.get("created_at")
            updated = d.get("updated_at")
            out.append(Memory(
                id=str(d["id"]),
                fact=d.get("fact_text") or "",
                key=d.get("key_name") or "",
                category=d.get("category") or "",
                scope=d.get("scope") or "global",
                source=d.get("source") or "manual",
                related_to=d.get("related_to") or "",
                is_current=bool(d.get("is_current")),
                is_archived=bool(d.get("is_archived")),
                user_id=d.get("user_id") or "",
                date=created.date().isoformat() if created else "",
                updated_at=updated.isoformat() if updated else "",
            ))
        return out
    except Exception as e:
        logger.warning("search_memory_semantic failed: %s", e)
        return []
