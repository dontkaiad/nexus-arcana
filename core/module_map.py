"""core/module_map.py — the map of where to look (ADR-0075 section 4, #552). It says where things live, never what is there.

Every module gives its own places. A call starts with one line per place (level 0, no data of the owner in it); the agent
opens a place to see what is in it (level 1), a shelf or a person to see the records (level 2), and her own words as they
came when a fact is missing (level 3). Outside agents and the «Память» screen are meant to read the same places.

A place that does not answer says that it cannot be looked at now — never that there is nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, List, Optional


@dataclass(frozen=True)
class Place:
    code: str
    domain: str                 # a row of the `domains` table, or «booking»
    line: str                   # what lives there; this line is the whole rule of «куда что относится»
    # open(user_id, shelf, about, query) -> text or JSON-able; None: nothing to look at from here
    open: Optional[Callable[[str, str, str, str], Any]] = None


def places() -> List[Place]:
    """Every module's places, in the order of the lines of the map."""
    from arcana.map_piece import PLACES as arcana
    from core.atelier_map import PLACES as atelier
    from core.booking.map_piece import PLACES as booking
    from core.memory_map import PLACES as memory
    from nexus.map_piece import PLACES as nexus
    jobhunter = [Place("jobhunter", "jobhunter", "поиск работы: отсюда не видно")]
    return [*nexus, *memory, *atelier, *booking, *arcana, *jobhunter]


def render() -> str:
    return "\n".join(["Где что:"] + [f"{p.code} — {p.line}" for p in places()])
