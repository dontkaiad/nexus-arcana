"""core/repos/pg_memory_taxonomy_repo.py — topics and sections of Memory (ADR-0058 §3). Rows come from migrations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from sqlalchemy import text

from core.db import get_engine


@dataclass(frozen=True)
class Section:
    id: int
    code: str                 # «тема.раздел»
    name: str
    kind: str                 # likes | dislikes | important | restriction | status | pattern | rule | fact
    single_current: bool
    topic: str
    topic_name: str
    emoji: str
    subject: str              # self | person | cat
    domain: str


def sections() -> Dict[str, Section]:
    """{«тема.раздел»: Section} in the order of the screens."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT s.id, t.code || '.' || s.code AS code, s.name, k.code AS kind, s.single_current, t.code AS topic, "
            "t.name AS topic_name, t.emoji, sk.code AS subject, d.code AS domain "
            "FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
            "JOIN memory_section_kinds k ON k.id = s.kind_id JOIN domains d ON d.id = t.domain_id "
            "JOIN memory_topic_kinds tk ON tk.topic_id = t.id JOIN subject_kinds sk ON sk.id = tk.kind_id "
            "ORDER BY t.sort, s.sort")).all()
    return {r.code: Section(**r._mapping) for r in rows}


def fact(user_id: str, fact_id: int):
    """What refiling needs to know about one fact."""
    with get_engine().connect() as c:
        return c.execute(text("SELECT fact_text, key_name, cat_id, cat_block, person_id, category, section_id FROM memories "
                              "WHERE id = :i AND user_id = :u"), {"i": fact_id, "u": user_id}).first()


def set_section(user_id: str, fact_id: int, section_id: int) -> None:
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET section_id = :s, updated_at = now() WHERE id = :i AND user_id = :u"),
                  {"s": section_id, "i": fact_id, "u": user_id})


def self_person_id(user_id: str):
    with get_engine().connect() as c:
        return c.execute(text("SELECT id FROM people WHERE user_id = :u AND is_self"), {"u": user_id}).scalar()


def unfiled(user_id: str):
    """Live facts of persons and cats without a section, for `scripts/memory_file_obvious.py`."""
    with get_engine().connect() as c:
        return c.execute(text(
            "SELECT m.id, m.fact_text, m.key_name, m.category, m.cat_id, m.cat_block, m.person_id, "
            "COALESCE(p.is_self, false) AS is_self FROM memories m LEFT JOIN people p ON p.id = m.person_id "
            "WHERE m.user_id = :u AND m.section_id IS NULL AND NOT m.is_archived AND m.fact_text <> '' "
            "AND m.review_status IN ('confirmed', 'pending') ORDER BY m.id"), {"u": user_id}).all()


def file_facts(user_id: str, by_section: dict) -> int:
    """{section_id: [fact ids]} in one transaction; a fact filed meanwhile is left alone."""
    with get_engine().begin() as c:
        return sum(c.execute(text("UPDATE memories SET section_id = :s WHERE id = ANY(:i) AND user_id = :u "
                                  "AND section_id IS NULL"), {"s": s, "i": ids, "u": user_id}).rowcount
                   for s, ids in by_section.items())


def unfile(user_id: str, ids: list) -> int:
    with get_engine().begin() as c:
        return c.execute(text("UPDATE memories SET section_id = NULL WHERE id = ANY(:i) AND user_id = :u"),
                         {"i": ids, "u": user_id}).rowcount


def marks(user_id: str, ids: list) -> list:
    """[(id, section_id, offer_unasked)] of the live facts among `ids`, for `scripts/memory_bootstrap_mark.py`."""
    with get_engine().connect() as c:
        return [tuple(r) for r in c.execute(text(
            "SELECT id, section_id, offer_unasked FROM memories WHERE id = ANY(:i) AND user_id = :u ORDER BY id"),
            {"i": ids, "u": user_id})]


def set_marks(user_id: str, rows: list) -> int:
    """[(id, section_id, offer_unasked)] written back exactly (apply and undo)."""
    with get_engine().begin() as c:
        return sum(c.execute(text("UPDATE memories SET section_id = :s, offer_unasked = :o, updated_at = now() "
                                  "WHERE id = :i AND user_id = :u"), {"s": s, "o": o, "i": i, "u": user_id}).rowcount
                   for i, s, o in rows)
