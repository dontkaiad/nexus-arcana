"""core/repos/pg_subjects_repo.py — subjects of memory (ADR-0058 §1): the backfill of rows written before #420.

New rows get their subject from the triggers of migration f1b3d5e7a9c2; this module only fills the old ones and lists what
stays without a subject."""
from __future__ import annotations

from typing import Dict, Optional

from sqlalchemy import text

from core import cats_gate
from core.db import get_engine

_CATS = "🐾 Коты"
_GENERAL_CATS = ("m.user_id = :u AND m.category = :cats AND m.person_id IS NULL AND m.cat_id IS NULL "
                 "AND m.subject_id IS NULL")
_LIVE = "NOT m.is_archived AND m.fact_text <> '' AND m.review_status IN ('confirmed', 'pending')"


def missing(user_id: str) -> Dict[str, int]:
    """What an apply would fill. Numbers only."""
    p = {"u": user_id, "cats": _CATS}
    cards = cats_gate.gateway().cards(user_id)
    with get_engine().connect() as c:
        def count(sql: str) -> int:
            return int(c.execute(text(sql), p).scalar_one())
        return {
            "people": count("SELECT count(*) FROM people WHERE user_id = :u AND subject_id IS NULL"),
            "cats": sum(r["subject_id"] is None for r in cards),
            "facts": count("SELECT count(*) FROM memories m WHERE m.user_id = :u AND m.subject_id IS NULL "
                           "AND (m.person_id IS NOT NULL OR m.cat_id IS NOT NULL)"),
            "related": count("SELECT count(*) FROM memories m WHERE m.user_id = :u AND m.related_subject_id IS NULL "
                             "AND m.related_person_id IS NOT NULL"),
            "general_cats": count(f"SELECT count(*) FROM memories m WHERE {_GENERAL_CATS}"),
        }


def attach(user_id: str, memory_id: int, *, person_id: Optional[int] = None, cat_id: Optional[int] = None) -> bool:
    """Say whose a fact with no card is. A fact that already has one stays where it is."""
    table, card = ("people", person_id) if person_id else ("cats", cat_id)
    column = "person_id" if person_id else "cat_id"
    if table == "cats" and cats_gate.gateway().get_cat(user_id, card) is None:
        return False
    owned = " AND EXISTS (SELECT 1 FROM people WHERE id = :c AND user_id = :u)" if table == "people" else ""
    with get_engine().begin() as c:
        return bool(c.execute(text(
            f"UPDATE memories SET {column} = :c, updated_at = now() WHERE id = :i AND user_id = :u "
            f"AND person_id IS NULL AND cat_id IS NULL{owned}"), {"c": card, "i": memory_id, "u": user_id}).rowcount)


def drop(user_id: str, memory_id: int) -> bool:
    """«Отменить» under a fact written without asking: the soft delete of any other fact."""
    with get_engine().begin() as c:
        return bool(c.execute(text("UPDATE memories SET is_archived = true, updated_at = now() "
                                   "WHERE id = :i AND user_id = :u AND NOT is_archived"),
                              {"i": memory_id, "u": user_id}).rowcount)


def apply(user_id: str) -> dict:
    """One transaction. → what was changed, enough for `undo`."""
    done: dict = {"people": [], "cats": [], "facts": [], "related": [], "sections": {}}
    p = {"u": user_id, "cats": _CATS}
    with get_engine().begin() as c:
        def new_subject(kind: str) -> int:
            return c.execute(text(
                "INSERT INTO subjects (user_id, kind_id) VALUES (:u, (SELECT id FROM subject_kinds WHERE code = :k)) "
                "RETURNING id"), {"u": user_id, "k": kind}).scalar_one()

        for row in c.execute(text("SELECT id, CASE WHEN is_self THEN 'self' ELSE 'person' END AS kind FROM people "
                                  "WHERE user_id = :u AND subject_id IS NULL ORDER BY id FOR UPDATE"), p).all():
            c.execute(text("UPDATE people SET subject_id = :s WHERE id = :i"), {"s": new_subject(row.kind), "i": row.id})
            done["people"].append(row.id)
        cards = cats_gate.gateway().cards(user_id, conn=c)
        for card in cards:
            if card["subject_id"] is None:
                card["subject_id"] = new_subject("cat")
                cats_gate.gateway().set_subject(c, user_id, card["id"], card["subject_id"])
                done["cats"].append(card["id"])
        done["facts"] += c.execute(text(
            "UPDATE memories m SET subject_id = t.subject_id FROM people t WHERE t.id = m.person_id "
            "AND m.user_id = :u AND m.subject_id IS NULL RETURNING m.id"), p).scalars().all()
        done["facts"] += c.execute(text(
            "UPDATE memories m SET subject_id = t.subject_id "
            "FROM unnest(CAST(:ids AS bigint[]), CAST(:subjects AS bigint[])) AS t(id, subject_id) WHERE t.id = m.cat_id "
            "AND m.user_id = :u AND m.subject_id IS NULL AND m.person_id IS NULL RETURNING m.id"),
            {**p, "ids": [r["id"] for r in cards], "subjects": [r["subject_id"] for r in cards]}).scalars().all()
        done["related"] = c.execute(text(
            "UPDATE memories m SET related_subject_id = t.subject_id FROM people t WHERE t.id = m.related_person_id "
            "AND m.user_id = :u AND m.related_subject_id IS NULL RETURNING m.id"), p).scalars().all()
        me = c.execute(text("SELECT subject_id FROM people WHERE user_id = :u AND is_self"), p).scalar()
        section = c.execute(text("SELECT s.id FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
                                 "WHERE t.code = 'cats_general' AND s.code = 'general'")).scalar_one()
        if me:
            old = c.execute(text(f"SELECT m.id, m.section_id FROM memories m WHERE {_GENERAL_CATS} FOR UPDATE"), p).all()
            done["sections"] = {str(r.id): r.section_id for r in old}
            c.execute(text("UPDATE memories SET subject_id = :s, section_id = :sec WHERE id = ANY(:i)"),
                      {"s": me, "sec": section, "i": [r.id for r in old]})
    return done


def undo(user_id: str, done: dict) -> None:
    general = [int(i) for i in done["sections"]]
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET subject_id = NULL WHERE id = ANY(:i) AND user_id = :u"),
                  {"i": done["facts"] + general, "u": user_id})
        for fact_id, section in done["sections"].items():
            c.execute(text("UPDATE memories SET section_id = :s WHERE id = :i AND user_id = :u"),
                      {"s": section, "i": int(fact_id), "u": user_id})
        c.execute(text("UPDATE memories SET related_subject_id = NULL WHERE id = ANY(:i) AND user_id = :u"),
                  {"i": done["related"], "u": user_id})
        c.execute(text("DELETE FROM subjects WHERE id IN (SELECT subject_id FROM people WHERE id = ANY(:i) "
                       "AND user_id = :u)"), {"i": done["people"], "u": user_id})
        mine = [r["subject_id"] for r in cats_gate.gateway().cards(user_id, conn=c)
                if r["id"] in set(done["cats"]) and r["subject_id"]]
        c.execute(text("DELETE FROM subjects WHERE id = ANY(:i) AND user_id = :u"), {"i": mine, "u": user_id})
