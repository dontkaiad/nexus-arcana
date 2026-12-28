"""core/repos/pg_memory_repo.py — PG implementation for 🧠 Память (ADR-0005)."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select, text, or_, and_, exists, func
from sqlalchemy.engine import Engine

from core import cats_gate, memory_secrets
from core.owner import require_owner
from core.repos import pg_fact_sources_repo, pg_memory_proposals_repo
from core.memory_current import current_sql
from core.repos.memories_table import memories
from core.repos.people_tables import people

logger = logging.getLogger("core.pg_memory_repo")

_engine: Optional[Engine] = None

_BOT_TO_SCOPE: Dict[str, str] = {
    "☀️ Nexus": "nexus",
    "🌒 Arcana": "arcana",
}
_SCOPE_TO_BOT: Dict[str, str] = {v: k for k, v in _BOT_TO_SCOPE.items()}


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        from arcana.repos.pg_sessions_repo import get_engine as _arc_engine
        _engine = _arc_engine()
    return _engine


def bot_to_scope(bot_label: str) -> str:
    return _BOT_TO_SCOPE.get(bot_label, "global")



# ── Domain object ──────────────────────────────────────────────────────────────

@dataclass
class Memory:
    """Domain representation of one 🧠 Память row."""
    id: str
    fact: str
    key: str = ""
    category: str = ""
    scope: str = "global"    # "global" | "nexus" | "arcana"
    source: str = "manual"
    related_to: str = ""
    is_current: bool = True
    is_archived: bool = False
    user_id: str = ""
    date: str = ""           # created_at[:10]
    updated_at: str = ""     # ISO string from updated_at column
    person_id: Optional[int] = None   # People domain (ADR-0027)
    cat_id: Optional[int] = None      # Cats subject (миграция *_cats_subject)
    review_status: str = "confirmed"  # pending | confirmed | rejected
    source_quote: str = ""            # провенанс факта о человеке (цитата / платформа / дата сообщения)
    source_platform: str = ""
    source_message_date: str = ""     # ISO yyyy-mm-dd
    section_id: Optional[int] = None  # ADR-0058; None = not filed yet


# ── Row → domain object ───────────────────────────────────────────────────────

def _row_to_memory(row) -> Memory:
    created = getattr(row, "created_at", None)
    updated = getattr(row, "updated_at", None)
    date_str = created.date().isoformat() if created else ""
    updated_str = updated.isoformat() if updated else ""
    return Memory(
        id=str(row.id),
        fact=row.fact_text or "",
        key=row.key_name or "",
        category=row.category or "",
        scope=row.scope or "global",
        source=row.source or "manual",
        related_to=row.related_to or "",
        is_current=bool(row.is_current),
        is_archived=bool(row.is_archived),
        user_id=row.user_id or "",
        date=date_str,
        updated_at=updated_str,
        person_id=getattr(row, "person_id", None),
        cat_id=getattr(row, "cat_id", None),
        review_status=getattr(row, "review_status", None) or "confirmed",
        source_quote=getattr(row, "source_quote", None) or "",
        source_platform=getattr(row, "source_platform", None) or "",
        source_message_date=(getattr(row, "source_message_date", None) or "") and row.source_message_date.isoformat(),
        section_id=getattr(row, "section_id", None),
    )


# ── Sync helpers ──────────────────────────────────────────────────────────────

def _add_sync(
    fact: str,
    key: str,
    category: str,
    scope: str,
    related_to: str,
    source: str,
    user_id: str,
    person_id: Optional[int] = None,
    review_status: str = "confirmed",
    source_quote: Optional[str] = None,
    provenance: Optional[dict] = None,
    cat_id: Optional[int] = None,
    cat_block: Optional[str] = None,
) -> str:
    memory_secrets.refuse(fact, source_quote)
    with get_engine().begin() as conn:
        result = conn.execute(
            memories.insert().values(
                **(provenance or {}),
                source_quote=source_quote,
                person_id=person_id,
                cat_id=cat_id,
                cat_block=cat_block,
                review_status=review_status or "confirmed",
                fact_text=fact,
                key_name=key or "",
                category=category or "",
                scope=scope or "global",
                source=source or "manual",
                related_to=related_to or "",
                is_current=True,
                is_archived=False,
                user_id=user_id or "",
            ).returning(memories.c.id)
        )
        new_id = result.fetchone()[0]
        # #422: the source goes to `fact_sources` too (the old columns are written until step 7)
        pg_fact_sources_repo.add_from_columns_in(conn, user_id or "", new_id, quote=source_quote, provenance=provenance)
        return str(new_id)


def _upsert_sync(
    fact: str,
    key: str,
    category: str,
    scope: str,
    related_to: str,
    source: str,
    user_id: str,
    person_id: Optional[int] = None,
    review_status: str = "confirmed",
    source_quote: Optional[str] = None,
    provenance: Optional[dict] = None,
    cat_id: Optional[int] = None,
    cat_block: Optional[str] = None,
) -> Tuple[str, bool]:
    """Find existing by key (+ owner), update; else create. Returns (id, was_updated).

    Раньше матч шёл по key+category — если у вызывающей стороны менялось
    каноническое имя категории того же ключа (напр. core/location.py:
    tz_{tg_id} писался как "Настройки", потом переехал на "🏠 Быт", #184-класс
    бага), апдейт переставал находить старую строку, category в WHERE не
    совпадал → тихо создавалась ВТОРАЯ строка с тем же key_name, старая
    зависала в БД навсегда (is_current=true, показывалась в Mini App).
    key_name уже несёт достаточно семантики сам по себе (лимит_еда,
    tz_700000001, цель_вес) — категория одного и того же ключа не должна
    определять, это ли та же запись. `review_status` ставится только при
    СОЗДАНИИ: повторный upsert не откатывает подтверждённый/отклонённый факт
    в pending (ADR-0027). Также добавлен user_id в матч:
    без него совпадение key_name у двух РАЗНЫХ юзеров (напр. одинаковый
    сгенерированный ключ бюджетного лимита) перезаписало бы чужую запись.
    """
    memory_secrets.refuse(fact, source_quote)
    if key and category:
        with get_engine().connect() as conn:
            row = conn.execute(
                select(memories.c.id)
                .where(memories.c.key_name == key)
                .where(memories.c.user_id == (user_id or ""))
                .where(memories.c.is_archived == False)  # noqa: E712
                .order_by(memories.c.created_at.desc())
                .limit(1)
            ).fetchone()
        if row:
            mem_id = row[0]
            extra = {"person_id": person_id} if person_id is not None else {}
            if cat_id is not None:
                extra["cat_id"] = cat_id
            if cat_block is not None:
                # Повтор того же факта не перетирает блок, который уже поставлен (в том числе владельцем): ставим только поверх NULL / unsorted.
                extra["cat_block"] = func.coalesce(func.nullif(memories.c.cat_block, "unsorted"), cat_block)
            if source_quote is not None:
                extra["source_quote"] = source_quote
            extra.update(provenance or {})
            with get_engine().begin() as conn:
                conn.execute(
                    memories.update()
                    .where(memories.c.id == mem_id)
                    .values(
                        **extra,
                        fact_text=fact,
                        key_name=key,
                        category=category,
                        scope=scope or "global",
                        source=source or "manual",
                        related_to=related_to or "",
                        is_current=True,
                        user_id=user_id or "",
                        updated_at=text("now()"),
                    )
                )
                pg_fact_sources_repo.add_from_columns_in(conn, user_id or "", mem_id, quote=source_quote, provenance=provenance)
            # Текст факта сменился → старый вектор ему больше не соответствует.
            # NULL-им отдельной транзакцией/try (#186, до переиндексации): если
            # эмбеддинг-колонки ещё нет (миграция не накатана) или БД капризит,
            # это НЕ должно откатить уже подтверждённое обновление факта выше.
            # Raw SQL: колонка embedding намеренно не описана в Table (см.
            # core/memory_rag.py). Небольшое окно гонки до переиндексации —
            # тот же trade-off, что и у всех остальных RAG-хуков в этом файле.
            try:
                with get_engine().begin() as conn:
                    conn.execute(
                        text("UPDATE memories SET embedding = NULL WHERE id = :mid"),
                        {"mid": mem_id},
                    )
            except Exception as e:
                logger.warning("memory upsert: embedding NULL-reset failed for %s: %s", mem_id, e)
            return str(mem_id), True
    mem_id = _add_sync(fact, key, category, scope, related_to, source, user_id,
                       person_id, review_status, source_quote, provenance, cat_id, cat_block)
    return mem_id, False


def _update_fields_sync(
    memory_id: str,
    fact: Optional[str] = None,
    category: Optional[str] = None,
    related_to: Optional[str] = None,
    *,
    user_id: str,
) -> Optional[Tuple[str, str, str, Optional[int]]]:
    """Точечная правка уже существующей строки ПО ID (не по key+category, в
    отличие от upsert) — используется reply-исправлением памяти (#188).
    Только переданные (не-None) поля меняются. Возвращает (fact, related_to,
    category, person_id) АКТУАЛЬНЫЕ после апдейта (для переиндексации) — None, если id
    не найден или нечего менять."""
    memory_secrets.refuse(fact)
    try:
        mid = int(memory_id)
    except (ValueError, TypeError):
        return None
    owner = require_owner(user_id)
    values: dict = {"updated_at": text("now()")}
    if fact is not None:
        values["fact_text"] = fact
    if category is not None:
        values["category"] = category
    if related_to is not None:
        values["related_to"] = related_to
    if len(values) == 1:  # только updated_at — нечего менять
        return None
    with get_engine().begin() as conn:
        result = conn.execute(
            memories.update().where(memories.c.id == mid, memories.c.user_id == owner).values(**values)
        )
        if result.rowcount == 0:
            return None
    with get_engine().connect() as conn:
        row = conn.execute(
            select(memories.c.fact_text, memories.c.related_to, memories.c.category, memories.c.person_id)
            .where(memories.c.id == mid)
        ).fetchone()
    if not row:
        return None
    # Текст/категория сменились → старый вектор не соответствует. Тот же
    # trade-off, что в _upsert_sync: отдельная try/except-транзакция, чтобы
    # отсутствие embedding-колонки не откатило уже подтверждённую правку.
    try:
        with get_engine().begin() as conn:
            conn.execute(
                text("UPDATE memories SET embedding = NULL WHERE id = :mid"),
                {"mid": mid},
            )
    except Exception as e:
        logger.warning("memory update_fields: embedding NULL-reset failed for %s: %s", mid, e)
    return row[0] or "", row[1] or "", row[2] or "", row[3]


def _set_current_sync(memory_ids: List[str], is_current: bool, user_id: str) -> int:
    if not memory_ids:
        return 0
    ids_int = []
    for mid in memory_ids:
        try:
            ids_int.append(int(mid))
        except (ValueError, TypeError):
            pass
    if not ids_int:
        return 0
    with get_engine().begin() as conn:
        result = conn.execute(
            memories.update()
            .where(memories.c.id.in_(ids_int), memories.c.user_id == require_owner(user_id))
            .values(is_current=is_current, updated_at=text("now()"))
        )
    return result.rowcount


def _archive_sync(memory_id: str, user_id: str) -> bool:
    owner = require_owner(user_id)
    try:
        mid = int(memory_id)
        with get_engine().begin() as conn:
            result = conn.execute(
                memories.update()
                .where(memories.c.id == mid, memories.c.user_id == owner)
                .values(is_archived=True, updated_at=text("now()"))
            )
        return result.rowcount > 0
    except Exception as e:
        logger.error("archive %s failed: %s", memory_id, e)
        return False


def _get_by_id_sync(memory_id: str, user_id: str) -> Optional[Memory]:
    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        return None
    with get_engine().connect() as conn:
        row = conn.execute(
            select(memories).where(memories.c.id == mid, memories.c.user_id == require_owner(user_id))
        ).fetchone()
    return _row_to_memory(row) if row else None


def _delete_sync(memory_id: str, user_id: str) -> bool:
    """Hard DELETE — не archive. Строка (и её embedding-колонка, #191) уходит
    из Postgres целиком, включая RAG: search_memory_semantic читает embedding
    прямо из этой же строки (core/memory_rag.py), отдельного vector store
    нет, так что удаление строки = удаление из RAG за один SQL DELETE."""
    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        return False
    owner = require_owner(user_id)
    try:
        with get_engine().begin() as conn:
            mine = memories.c.id == mid, memories.c.user_id == owner
            if conn.execute(select(memories.c.id).where(*mine)).first():   # предложения хранят тексты этого факта
                pg_memory_proposals_repo.forget(conn, owner, [mid])
            result = conn.execute(memories.delete().where(*mine))
        return result.rowcount > 0
    except Exception as e:
        logger.error("delete %s failed: %s", memory_id, e)
        return False


def _not_rejected_person():
    """Факты человека со status=rejected («не мой чел») не показываем нигде в чтении, даже если сам факт
    остался confirmed. Тот же фильтр, что review_status, и под тем же флагом confirmed_only."""
    return ~exists().where(and_(people.c.id == memories.c.person_id, people.c.status == "rejected"))


def _not_rejected_cat(user_id: str):
    """Факты кота, чья карточка убрана (status=rejected), не показываем в чтении — как факты отклонённого человека."""
    shown = func.coalesce(memories.c.cat_id, 0).not_in(cats_gate.hidden_ids(user_id))
    moved = cats_gate.moved_category(user_id)
    if not moved:
        return shown
    return and_(shown, or_(memories.c.person_id.is_not(None), func.coalesce(memories.c.category, "") != moved))


def _base_active_q(user_id: str, confirmed_only: bool = True):
    """Active memories. `confirmed_only` (default) hides pending/rejected
    facts (ADR-0027): every read for context/search goes through here.
    Destructive paths (forget/delete) pass False to see everything."""
    q = (
        select(memories)
        .where(memories.c.is_current == True)   # noqa: E712
        .where(memories.c.is_archived == False)  # noqa: E712
    )
    if confirmed_only:
        q = q.where(memories.c.review_status == "confirmed").where(_not_rejected_person()).where(_not_rejected_cat(user_id))
    elif cats_gate.elsewhere(user_id):           # «delete» must not reach a stale row of a cat that lives in the app
        q = q.where(_not_rejected_cat(user_id))
    return q


def _search_sync(
    terms: List[str],
    scope: str = "",
    user_id: str = "",
    page_size: int = 10,
    match_all: bool = False,
    confirmed_only: bool = True,
) -> List[Memory]:
    """match_all=False (по умолчанию): OR по всем терминам — широкий recall
    для информационного поиска («напомни про X»), где результат — список на
    выбор, а не немедленное действие.

    match_all=True: КАЖДЫЙ термин должен встретиться хоть в одном из полей —
    для деструктивных путей (удаление/деактивация/резолв алиаса, все они
    зовут с use_semantic=False в core.memory._find_pages_by_hint). Без этого
    общее слово вроде «доход» в hint («удали доход робот пылесос») ILIKE-OR
    матчило ЛЮБОЙ факт с «доход» — включая единственный текущий income_-факт,
    даже когда «робот»/«пылесос» в нём вообще нет (баг: снесло «Наследство»
    вместо несуществующего совпадения по «робот пылесос»)."""
    if not terms:
        return []
    if match_all:
        term_conditions = [
            or_(
                memories.c.fact_text.ilike(f"%{term}%"),
                memories.c.key_name.ilike(f"%{term}%"),
                memories.c.related_to.ilike(f"%{term}%"),
            )
            for term in terms
        ]
        q = _base_active_q(user_id, confirmed_only).where(and_(*term_conditions))
    else:
        conditions = []
        for term in terms:
            like = f"%{term}%"
            conditions.append(memories.c.fact_text.ilike(like))
            conditions.append(memories.c.key_name.ilike(like))
            conditions.append(memories.c.related_to.ilike(like))
        q = _base_active_q(user_id, confirmed_only).where(or_(*conditions))
    if scope and scope != "global":
        q = q.where(or_(memories.c.scope == scope, memories.c.scope == "global"))
    q = q.where(memories.c.user_id == require_owner(user_id))
    q = q.order_by(memories.c.created_at.desc()).limit(page_size)
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


def _find_by_category_sync(
    category: str,
    is_current: bool = True,
    scope: str = "",
    user_id: str = "",
    page_size: int = 100,
    confirmed_only: bool = True,
) -> List[Memory]:
    q = (
        select(memories)
        .where(memories.c.is_archived == False)  # noqa: E712
        .where(memories.c.is_current == is_current)
    )
    if confirmed_only:
        q = q.where(memories.c.review_status == "confirmed").where(_not_rejected_person()).where(_not_rejected_cat(user_id))
    elif cats_gate.elsewhere(user_id):
        q = q.where(_not_rejected_cat(user_id))
    if category:
        q = q.where(memories.c.category == category)
    if scope and scope != "global":
        q = q.where(or_(memories.c.scope == scope, memories.c.scope == "global"))
    q = q.where(memories.c.user_id == require_owner(user_id))
    q = q.order_by(memories.c.created_at.desc()).limit(page_size)
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


def _find_by_key_prefixes_sync(
    prefixes: List[str],
    user_id: str = "",
) -> List[Memory]:
    """Find memories whose key_name starts with any of the given prefixes."""
    if not prefixes:
        return []
    conditions = [memories.c.key_name.ilike(f"{p}%") for p in prefixes]
    q = (
        _base_active_q(user_id)
        .where(or_(*conditions))
    )
    q = q.where(memories.c.user_id == require_owner(user_id))
    q = q.order_by(memories.c.created_at.desc()).limit(500)
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


def _find_by_exact_key_sync(
    key: str,
    user_id: str = "",
    page_size: int = 1,
) -> List[Memory]:
    """Точный матч по key_name (==), не ilike. is_current=True, не архивирована."""
    q = (
        _base_active_q(user_id)
        .where(memories.c.key_name == key)
    )
    q = q.where(memories.c.user_id == require_owner(user_id))
    q = q.order_by(memories.c.updated_at.desc()).limit(page_size)
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


def _find_recent_sync(
    is_current: Optional[bool] = None,
    scope: str = "",
    user_id: str = "",
    page_size: int = 10,
    confirmed_only: bool = True,
) -> List[Memory]:
    q = select(memories).where(memories.c.is_archived == False)  # noqa: E712
    if confirmed_only:
        q = q.where(memories.c.review_status == "confirmed").where(_not_rejected_person()).where(_not_rejected_cat(user_id))
    if is_current is not None:
        q = q.where(memories.c.is_current == is_current)
    if scope and scope != "global":
        q = q.where(or_(memories.c.scope == scope, memories.c.scope == "global"))
    q = q.where(memories.c.user_id == require_owner(user_id))
    q = q.order_by(memories.c.created_at.desc()).limit(page_size)
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


def _find_current_sync(user_id: str, page_size: int) -> List[Memory]:
    """Current facts of one owner by the single definition of «current» (core/memory_current.py)."""
    q = (select(memories).where(memories.c.user_id == user_id).where(text(current_sql()))
         .where(_not_rejected_person()).where(_not_rejected_cat(user_id))
         .order_by(memories.c.created_at.desc()).limit(page_size))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_row_to_memory(r) for r in rows]


# ── Embedding index hook (#186) ────────────────────────────────────────────────
# Индексация на уровне репо — ЕДИНСТВЕННАЯ точка, через которую проходят ВСЕ
# записи памяти (save_memory, save_parsed авто-подсказки, бюджетные upsert'ы
# finance, локация set_user_location). Fire-and-forget task: запись/ответ
# пользователю не ждут Voyage; сбой — warning + no-op (строка остаётся с
# embedding=NULL, подберёт backfill-скрипт).

_index_tasks: set = set()  # держим ссылки, иначе GC снимет незавершённый task


async def _index_embedding_safe(
    memory_id: str, fact: str, related_to: str, category: str, person_id=None
) -> None:
    try:
        # Лениво: core.memory_rag импортирует Memory из ЭТОГО модуля.
        from core import memory_rag
        embed_text = memory_rag._embed_text(fact, related_to, category, person_id)
        await asyncio.to_thread(memory_rag.index_memory, memory_id, embed_text)
    except Exception as e:
        logger.warning("memory embedding index failed for %s: %s", memory_id, e)


def _spawn_index(memory_id: str, fact: str, related_to: str, category: str, person_id=None) -> None:
    # add/upsert сами async — вызывающий loop всегда есть на момент вызова.
    # get_running_loop() тут не может бросить, но по-минимуму защищаемся —
    # без loop эта строка всё равно подберётся backfill-скриптом.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_index_embedding_safe(memory_id, fact, related_to, category, person_id))
    _index_tasks.add(task)
    task.add_done_callback(_index_tasks.discard)


# ── Public async API ───────────────────────────────────────────────────────────

class PgMemoryRepo:
    async def add(
        self,
        fact: str,
        key: str = "",
        category: str = "",
        scope: str = "global",
        related_to: str = "",
        source: str = "manual",
        user_id: str = "",
        person_id: Optional[int] = None,
        review_status: str = "confirmed",
        index: bool = True,
        source_quote: Optional[str] = None,
        provenance: Optional[dict] = None,
        cat_id: Optional[int] = None,
        cat_block: Optional[str] = None,
    ) -> str:
        mem_id = await asyncio.to_thread(
            _add_sync, fact, key, category, scope, related_to, source, user_id,
            person_id, review_status, source_quote, provenance, cat_id, cat_block,
        )
        if mem_id and index:
            _spawn_index(mem_id, fact, related_to, category, person_id)
        return mem_id

    async def upsert(
        self,
        fact: str,
        key: str = "",
        category: str = "",
        scope: str = "global",
        related_to: str = "",
        source: str = "manual",
        user_id: str = "",
        person_id: Optional[int] = None,
        review_status: str = "confirmed",
        index: bool = True,
        source_quote: Optional[str] = None,
        provenance: Optional[dict] = None,
        cat_id: Optional[int] = None,
        cat_block: Optional[str] = None,
    ) -> Tuple[str, bool]:
        """index=False — не спавнить эмбеддинг (массовый импорт индексирует
        пачками через index_memories_batch)."""
        mem_id, was_updated = await asyncio.to_thread(
            _upsert_sync, fact, key, category, scope, related_to, source, user_id,
            person_id, review_status, source_quote, provenance, cat_id, cat_block,
        )
        if mem_id and index:
            _spawn_index(mem_id, fact, related_to, category, person_id)
        return mem_id, was_updated

    async def update_fields(
        self,
        memory_id: str,
        fact: Optional[str] = None,
        category: Optional[str] = None,
        related_to: Optional[str] = None,
        *,
        user_id: str,
    ) -> bool:
        """Точечная правка по id (reply-исправление, #188) — НЕ upsert (тот
        матчит по key+category, тут правим конкретную уже известную строку).
        Только переданные поля меняются. Переиндексирует эмбеддинг."""
        fresh = await asyncio.to_thread(
            _update_fields_sync, memory_id, fact, category, related_to, user_id=user_id
        )
        if fresh is None:
            return False
        fresh_fact, fresh_related, fresh_category, fresh_person = fresh
        _spawn_index(memory_id, fresh_fact, fresh_related, fresh_category, fresh_person)
        return True

    async def set_current(self, memory_ids: List[str], is_current: bool, *, user_id: str) -> int:
        return await asyncio.to_thread(_set_current_sync, memory_ids, is_current, user_id)

    async def archive(self, memory_id: str, *, user_id: str) -> bool:
        return await asyncio.to_thread(_archive_sync, memory_id, user_id)

    async def get_by_id(self, memory_id: str, *, user_id: str) -> Optional[Memory]:
        return await asyncio.to_thread(_get_by_id_sync, memory_id, user_id)

    async def delete(self, memory_id: str, *, user_id: str) -> bool:
        return await asyncio.to_thread(_delete_sync, memory_id, user_id)

    async def search(
        self,
        terms: List[str],
        scope: str = "",
        user_id: str = "",
        page_size: int = 10,
        match_all: bool = False,
        confirmed_only: bool = True,
    ) -> List[Memory]:
        return await asyncio.to_thread(
            _search_sync, terms, scope, user_id, page_size, match_all, confirmed_only
        )

    async def find_by_category(
        self,
        category: str,
        is_current: bool = True,
        scope: str = "",
        user_id: str = "",
        page_size: int = 100,
        confirmed_only: bool = True,
    ) -> List[Memory]:
        return await asyncio.to_thread(
            _find_by_category_sync, category, is_current, scope, user_id, page_size,
            confirmed_only,
        )

    async def find_by_key_prefixes(
        self,
        prefixes: List[str],
        user_id: str = "",
    ) -> List[Memory]:
        return await asyncio.to_thread(_find_by_key_prefixes_sync, prefixes, user_id)

    async def find_by_exact_key(
        self,
        key: str,
        user_id: str = "",
        page_size: int = 1,
    ) -> List[Memory]:
        return await asyncio.to_thread(_find_by_exact_key_sync, key, user_id, page_size)

    async def find_current(self, user_id: str, page_size: int = 10) -> List[Memory]:
        return await asyncio.to_thread(_find_current_sync, user_id, page_size)

    async def find_recent(
        self,
        is_current: Optional[bool] = None,
        scope: str = "",
        user_id: str = "",
        page_size: int = 10,
        confirmed_only: bool = True,
    ) -> List[Memory]:
        return await asyncio.to_thread(
            _find_recent_sync, is_current, scope, user_id, page_size, confirmed_only
        )


spawn_index = _spawn_index          # for a write made in its own transaction elsewhere (pg_client_moves_repo)
