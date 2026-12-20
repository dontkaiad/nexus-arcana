"""memory topics and sections, domains, proposals (ADR-0058 step 1, ADR-0059, #419)

Revision ID: d2f4a6c8e0b1
Revises: c1e3a5b7d9f2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "d2f4a6c8e0b1"
down_revision: Union[str, Sequence[str], None] = "c1e3a5b7d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SUBJECT_KINDS = (("self", "я"), ("person", "человек"), ("cat", "кот"))

DOMAINS = (("core", "Ядро", "core", "live"), ("atelier", "Ателье", "app", "live"), ("arcana", "Arcana", "app", "pending"),
           ("jobhunter", "Поиск работы", "app", "pending"), ("cats", "Коты", "app", "pending"))

SECTION_KINDS = (("likes", "любит"), ("dislikes", "не любит"), ("important", "важно"), ("restriction", "нельзя"),
                 ("status", "состояние"), ("pattern", "паттерн"), ("rule", "правило"), ("fact", "факт"))

PROPOSAL_KINDS = (("detail", "дописывание"), ("merge", "объединить"), ("replace", "замена"), ("import", "импорт"),
                  ("cleanup", "чистка"), ("inference", "догадка агента"), ("similar", "похожий факт"))

PROPOSAL_STATUSES = (("pending", "ждёт ответа"), ("accepted", "принято"), ("rejected", "отклонено"), ("undone", "отменено"))

# (code, name, emoji, subject kind, domain, [(code, name, kind, single_current)]); every topic also gets «общее»
TOPICS = (
    ("food", "Еда", "🍲", "self", "core", [
        ("likes", "любит", "likes", False), ("dislikes", "не ест", "dislikes", False),
        ("allergies", "аллергии и непереносимость", "restriction", False), ("habits", "режим", "pattern", False)]),
    ("health", "Здоровье", "🏥", "self", "core", [
        ("conditions", "состояния и диагнозы", "important", False), ("medication", "лекарства", "important", False),
        ("allergies", "аллергии не на еду", "restriction", False), ("sleep", "сон", "pattern", False),
        ("doctors", "врачи", "fact", False)]),
    ("adhd", "СДВГ", "🦋", "self", "core", [
        ("blockers", "что мешает", "pattern", False), ("helps", "что помогает", "rule", False),
        ("attention", "внимание и память", "pattern", False)]),
    ("relationships", "Отношения", "💞", "self", "core", [
        ("type_likes", "типаж: нравится", "likes", False), ("type_dislikes", "типаж: не нравится", "dislikes", False),
        ("feelings", "чувства к человеку", "fact", False), ("behaviour", "как я веду себя в отношениях", "pattern", False)]),
    ("communication", "Общение", "🗣", "self", "core", [
        ("talk", "как со мной говорить", "important", False), ("work_with", "как со мной работать", "important", False),
        ("never", "чего не делать", "restriction", False), ("routing", "куда что относится", "rule", False)]),
    ("work", "Работа", "💼", "self", "jobhunter", [
        ("current", "где и кем сейчас", "status", True), ("skills", "опыт и навыки", "fact", False),
        ("plans", "планы", "fact", False), ("likes", "нравится", "likes", False),
        ("dislikes", "не нравится", "dislikes", False)]),
    ("home", "Быт", "🏠", "self", "core", [
        ("where", "где живу", "status", True), ("with_whom", "с кем живу", "status", True),
        ("things", "вещи и техника", "fact", False), ("habits", "привычки", "pattern", False)]),
    ("interests", "Интересы", "🎮", "self", "core", [
        ("likes", "любит", "likes", False), ("dislikes", "не любит", "dislikes", False),
        ("now", "чем увлекаюсь сейчас", "fact", False)]),
    ("practice", "Практика", "🔮", "self", "arcana", [
        ("approach", "подход и правила", "rule", False), ("experience", "опыт", "fact", False)]),
    ("money", "Деньги", "💰", "self", "core", [
        ("habits", "привычки", "pattern", False), ("rules", "правила", "rule", False)]),
    ("about", "Обо мне", "🪪", "self", "core", [
        ("biography", "биография", "fact", False), ("character", "характер и паттерны", "pattern", False),
        ("insights", "инсайты", "fact", False), ("values", "ценности", "fact", False)]),
    ("appearance", "Внешность", "🪞", "self", "atelier", []),
    ("projects", "Проекты и бренд", "🚀", "self", "core", [
        ("projects", "мои проекты", "fact", False), ("brand", "личный бренд", "fact", False)]),
    ("person", "Человек", "👤", "person", "core", [
        ("who", "кто это", "status", True), ("work", "работа и учёба", "status", True),
        ("lives", "где живёт", "status", True), ("important", "важное", "important", False),
        ("likes", "любит", "likes", False), ("dislikes", "не любит", "dislikes", False),
        ("food", "еда и аллергии", "restriction", False), ("health", "здоровье", "important", False)]),
    ("cat_profile", "Профиль", "🐾", "cat", "cats", [
        ("looks", "приметы", "fact", False), ("character", "характер и повадки", "pattern", False),
        ("history", "история", "fact", False), ("likes", "любит", "likes", False),
        ("dislikes", "не любит и боится", "dislikes", False)]),
    ("cat_care", "Уход", "🍽", "cat", "cats", [
        ("food_likes", "ест и любит", "likes", False), ("food_dislikes", "не ест", "dislikes", False),
        ("feeding", "режим кормления", "rule", False), ("litter", "лоток и вода", "rule", False),
        ("rules", "правила", "important", False), ("forbidden", "нельзя", "restriction", False)]),
    ("cat_health", "Здоровье кота", "🏥", "cat", "cats", [
        ("critical", "критично", "important", False), ("treatment", "болезни и лечение", "fact", False),
        ("allergies", "аллергии", "restriction", False)]),
    ("cat_relations", "Отношения кота", "🤝", "cat", "cats", [
        ("cats", "с котами", "fact", False), ("people", "с людьми", "fact", False)]),
)


def _lookup(name: str, *extra: sa.Column) -> sa.Table:
    return op.create_table(
        name,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        *extra,
    )


def upgrade() -> None:
    conn = op.get_bind()
    for table, rows in (("subject_kinds", SUBJECT_KINDS), ("memory_section_kinds", SECTION_KINDS),
                        ("memory_proposal_kinds", PROPOSAL_KINDS), ("memory_proposal_statuses", PROPOSAL_STATUSES)):
        op.bulk_insert(_lookup(table), [{"code": c, "name": n} for c, n in rows])

    domains = _lookup("domains",
                      sa.Column("owner", sa.Text(), nullable=False),
                      sa.Column("read_api", sa.Text()),
                      sa.Column("write_api", sa.Text()),
                      sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
                      sa.CheckConstraint("owner IN ('core', 'app')", name="ck_domains_owner"),
                      sa.CheckConstraint("status IN ('live', 'pending')", name="ck_domains_status"))
    op.bulk_insert(domains, [{"code": c, "name": n, "owner": o, "status": s} for c, n, o, s in DOMAINS])

    _lookup("memory_topics",
            sa.Column("emoji", sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column("sort", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("domain_id", sa.BigInteger(), sa.ForeignKey("domains.id"), nullable=False))
    op.create_table(
        "memory_topic_kinds",
        sa.Column("topic_id", sa.BigInteger(), sa.ForeignKey("memory_topics.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind_id", sa.BigInteger(), sa.ForeignKey("subject_kinds.id"), primary_key=True),
    )
    op.create_table(
        "memory_sections",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("topic_id", sa.BigInteger(), sa.ForeignKey("memory_topics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("kind_id", sa.BigInteger(), sa.ForeignKey("memory_section_kinds.id"), nullable=False),
        sa.Column("single_current", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("topic_id", "code", name="uq_memory_sections_topic_code"),
    )
    for sort, (code, name, emoji, subject, domain, sections) in enumerate(TOPICS, 1):
        topic_id = conn.execute(sa.text(
            "INSERT INTO memory_topics (code, name, emoji, sort, domain_id) VALUES (:c, :n, :e, :s, "
            "(SELECT id FROM domains WHERE code = :d)) RETURNING id"),
            {"c": code, "n": name, "e": emoji, "s": sort, "d": domain}).scalar_one()
        conn.execute(sa.text("INSERT INTO memory_topic_kinds (topic_id, kind_id) "
                             "VALUES (:t, (SELECT id FROM subject_kinds WHERE code = :k))"), {"t": topic_id, "k": subject})
        for position, (s_code, s_name, kind, single) in enumerate(sections + [("general", "общее", "fact", False)], 1):
            conn.execute(sa.text(
                "INSERT INTO memory_sections (topic_id, code, name, sort, kind_id, single_current) VALUES "
                "(:t, :c, :n, :s, (SELECT id FROM memory_section_kinds WHERE code = :k), :one)"),
                {"t": topic_id, "c": s_code, "n": s_name, "s": position, "k": kind, "one": single})

    op.add_column("memories", sa.Column("section_id", sa.BigInteger(), sa.ForeignKey("memory_sections.id")))
    op.add_column("memories", sa.Column("related_person_id", sa.BigInteger(),
                                        sa.ForeignKey("people.id", ondelete="SET NULL")))
    op.add_column("memories", sa.Column("valid_from", sa.Date()))
    op.add_column("memories", sa.Column("valid_to", sa.Date()))
    op.add_column("memories", sa.Column("replaces_id", sa.BigInteger(),
                                        sa.ForeignKey("memories.id", ondelete="SET NULL")))
    for column in ("section_id", "related_person_id", "replaces_id"):
        op.create_index(f"ix_memories_{column}", "memories", [column])

    op.create_table(
        "memory_proposals",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("kind_id", sa.BigInteger(), sa.ForeignKey("memory_proposal_kinds.id"), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status_id", sa.BigInteger(), sa.ForeignKey("memory_proposal_statuses.id"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True)),
    )
    op.create_index("ix_memory_proposals_user_status", "memory_proposals", ["user_id", "status_id"])


def downgrade() -> None:
    op.drop_table("memory_proposals")
    for column in ("replaces_id", "related_person_id", "section_id"):
        op.drop_index(f"ix_memories_{column}", "memories")
    for column in ("replaces_id", "valid_to", "valid_from", "related_person_id", "section_id"):
        op.drop_column("memories", column)
    for table in ("memory_sections", "memory_topic_kinds", "memory_topics", "domains", "memory_proposal_statuses",
                  "memory_proposal_kinds", "memory_section_kinds", "subject_kinds"):
        op.drop_table(table)
