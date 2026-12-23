"""core/repos/memories_table.py — SQLAlchemy table for 🧠 Память (per ADR-0005)."""
from __future__ import annotations

from sqlalchemy import (
    ARRAY, BigInteger, Boolean, Column, Date, Index, Integer, MetaData, Table, Text,
    TIMESTAMP, text,
)

metadata = MetaData()

memories = Table(
    "memories", metadata,
    Column("id",             BigInteger, primary_key=True, autoincrement=True),
    Column("fact_text",      Text,       nullable=False),
    Column("key_name",       Text,       nullable=False, server_default=text("''")),
    Column("category",       Text,       nullable=False, server_default=text("''")),
    # scope: "global" | "nexus" | "arcana"  (replaces Бот select)
    Column("scope",          Text,       nullable=False, server_default=text("'global'")),
    # source: "manual" | "auto"  (replaces Источник select)
    Column("source",         Text,       nullable=False, server_default=text("'manual'")),
    Column("related_to",     Text,       nullable=False, server_default=text("''")),
    Column("is_current",     Boolean,    nullable=False, server_default=text("true")),
    Column("is_archived",    Boolean,    nullable=False, server_default=text("false")),
    Column("user_id", Text,       nullable=False, server_default=text("''")),
    # People domain (ADR-0027). FK memories.person_id → people.id (ON DELETE SET
    # NULL) lives in the migration; `people` is in another MetaData, so the
    # Core column stays a plain BigInteger.
    Column("person_id",      BigInteger),
    # Cat subject (миграция *_cats_subject): FK memories.cat_id → cats.id (ON DELETE SET NULL) — в миграции.
    Column("cat_id",         BigInteger),
    # Блок факта про котов (миграция *_memories_cat_block): profile|care|health|relations|owner|unsorted; NULL = не поставлен = закрыто.
    Column("cat_block",      Text),
    # pending | confirmed | rejected. Every read for context/search shows
    # only 'confirmed'; destructive paths see all.
    # цитата-основание автоизвлечённого факта (показывается при ревью); ADR-0027
    Column("source_quote",   Text),
    # происхождение факта (миграция *_memories_provenance): чат, дата сообщения-цитаты,
    # автор цитаты (kai|partner|mixed|unknown), платформа (vk|tg)
    Column("source_chat_id",      BigInteger),
    Column("source_message_date", Date),
    Column("quote_author",        Text),
    Column("source_platform",     Text),
    # дедуп фактов о владельце: сколько раз сказано и когда впервые/в последний раз
    Column("mention_count",       Integer, nullable=False, server_default=text("1")),
    Column("first_mention_date",  Date),
    Column("last_mention_date",   Date),
    # скрытый дубль: id факта, в который он объединён (миграция *_memories_merged_into); сам дубль is_archived
    Column("merged_into",         BigInteger),
    # проекты-источники импортированного факта (миграция *_memories_import_sources); NULL у всех остальных строк
    Column("import_sources",      ARRAY(Text)),
    # состояние факта, уже обработанного уборкой (миграция *_memory_cleanup_mark); NULL = модели ещё не показывали
    Column("cleanup_mark",        Text),
    # «похоже на #id»: близкий, но не тот же факт, найденный при записи (миграция *_memory_repeats, ADR-0056)
    Column("similar_to",          BigInteger),
    # ADR-0058 шаг 1 (миграция d2f4a6c8e0b1): раздел (тема и домен — через него), «о ком» факт владелицы, срок и замена.
    # FK на memory_sections / people / memories — в миграции.
    Column("section_id",          BigInteger),
    # false = the fact is found by a direct question and never offered in the first call of an agent (core/memory_bootstrap.py)
    Column("offer_unasked",       Boolean, nullable=False, server_default=text("true")),
    Column("related_person_id",   BigInteger),
    Column("valid_from",          Date),
    Column("valid_to",            Date),
    Column("replaces_id",         BigInteger),
    # ADR-0058 шаг 2 (миграция f1b3d5e7a9c2): субъект факта и «о ком»; заполняют триггеры из person_id / cat_id (до #425).
    Column("subject_id",          BigInteger),
    Column("related_subject_id",  BigInteger),
    Column("review_status",  Text,       nullable=False, server_default=text("'confirmed'")),
    # ADR-0058 шаг 6 (миграция c6e8a0b2d4f7): статус как справочник (его ведёт триггер) и замочек владелицы на одном факте (только её рукой)
    Column("status_id",      BigInteger),
    Column("locked",         Boolean, nullable=False, server_default=text("false")),
    Column("locked_from",    BigInteger),
    Column("created_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
)
