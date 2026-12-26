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


def section_of(user_id: str, fact_id: int):
    """(«тема.раздел», «Тема · раздел») where the fact lies now; None — it has no section."""
    with get_engine().connect() as c:
        r = c.execute(text("SELECT t.code || '.' || s.code AS code, t.name || ' · ' || s.name AS label FROM memories m "
                           "JOIN memory_sections s ON s.id = m.section_id JOIN memory_topics t ON t.id = s.topic_id "
                           "WHERE m.id = :i AND m.user_id = :u"), {"i": fact_id, "u": user_id}).first()
    return (r.code, r.label) if r else None


def set_section(user_id: str, fact_id: int, section_id: int) -> None:
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET section_id = :s, updated_at = now() WHERE id = :i AND user_id = :u"),
                  {"s": section_id, "i": fact_id, "u": user_id})


def self_person_id(user_id: str):
    with get_engine().connect() as c:
        return c.execute(text("SELECT id FROM people WHERE user_id = :u AND is_self"), {"u": user_id}).scalar()
