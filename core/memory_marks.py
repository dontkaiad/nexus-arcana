"""core/memory_marks.py — the mark «offered only to a direct question» (`memories.offer_unasked = false`) set when a fact is written (#423, #467).

A new fact is offered in the first call of an agent (`core/memory_bootstrap.py`) unless it is marked. At write time the mark is set to false at once
for a fact that carries a sum of money (a rule in code, below) or sits in an intimate section (a topic or a section named in `INTIMATE_TOPICS` /
`INTIMATE_SECTIONS`). The write only ever sets false: a mark the owner set by hand is never turned back, a fact is never made more open here. The lock of a fact
(`memories.locked`) is not touched here either: money and an intimate section only stop an unasked offer, they never close a fact from a reader.
No model is called: a regexp and two sets. The owner changes the sets here (and says so in `docs/specs/MEMORY.md`)."""
from __future__ import annotations

import re
from typing import Optional

# A sum: a number followed by a currency word or sign, or a sign followed by a number («5к», «3 000 руб», «1,5 млн», «$20», «20 USD»).
_NUM = r"\d[\d\s.,\u00a0]*"
_CUR = r"(?:₽|руб\w*|р\b\.?|тыс\w*|к\b|млн\w*|млрд\w*|\$|€|£|usd|eur|rub|долл\w*|евро|копе\w*|баксов|бакс\w*)"
MONEY_RX = re.compile(rf"(?:{_NUM}\s*{_CUR})|(?:(?:₽|\$|€|£)\s*\d)", re.I)

# Where the owner's intimate facts live (the sections of `memory_sections`, ADR-0058 section 3). A topic closes all its sections.
INTIMATE_TOPICS = frozenset({"relationships"})
INTIMATE_SECTIONS = frozenset({"health.conditions", "health.medication"})


def has_money(fact: str) -> bool:
    return bool(MONEY_RX.search(fact or ""))


def is_intimate(section_code: Optional[str]) -> bool:
    code = (section_code or "").strip().lower()
    return bool(code) and (code in INTIMATE_SECTIONS or code.split(".", 1)[0] in INTIMATE_TOPICS)


def hide_unasked(fact: str, section_code: Optional[str]) -> bool:
    """True: the fact is found by a direct question and not offered unasked."""
    return has_money(fact) or is_intimate(section_code)


def apply(user_id: str, memory_id: int, section_code: Optional[str]) -> bool:
    """Marks a freshly written fact; reads the text from its row (nothing is logged). → True when the mark was set to false."""
    from sqlalchemy import text

    from core.db import get_engine
    with get_engine().begin() as c:
        row = c.execute(text("SELECT fact_text FROM memories WHERE id = :i AND user_id = :u"), {"i": memory_id, "u": user_id}).first()
        if row is None or not hide_unasked(row.fact_text, section_code):
            return False
        c.execute(text("UPDATE memories SET offer_unasked = false WHERE id = :i AND user_id = :u AND offer_unasked"),
                  {"i": memory_id, "u": user_id})
    return True
