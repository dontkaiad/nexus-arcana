"""core/module_map.py — the map of where to look (ADR-0075 section 4, #552). It says where things live, never what is there.

Every module gives its own places. A call starts with one line per place (level 0, no data of the owner in it); the agent
opens a place to see what is in it (level 1), a shelf or a person to see the records (level 2), and her own words as they
came when a fact is missing (level 3). Outside agents and the «Память» screen are meant to read the same places.

A place that does not answer says that it cannot be looked at now — never that there is nothing.
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, List, Optional, Tuple

# What she asked and the time where she is: a place filters by the days named in her words, the model does not count them.
_ASKED: ContextVar[Optional[Tuple[str, datetime]]] = ContextVar("asked", default=None)


def ask(words: str, now: datetime) -> None:
    _ASKED.set((words, now))


def asked() -> Tuple[str, datetime]:
    return _ASKED.get() or ("", datetime.now(timezone(timedelta(hours=3))))


@dataclass
class Listing:
    """What a place found, one thing a line: it is cut between lines and says how many of them it showed."""
    lines: List[str]
    head: str = ""

    def text(self, cap: int) -> str:
        out, size = [self.head] if self.head else [], len(self.head)
        for n, line in enumerate(self.lines):
            if size + len(line) + 1 > cap - 40:                      # room for the count of what did not fit
                return "\n".join(out + [f"…показано {n} из {len(self.lines)}, это не всё"])
            out.append(line)
            size += len(line) + 1
        return "\n".join(out) or "ничего не нашлось"


# words of a query that name the place or the days, not the thing
_EMPTY_WORDS = set("что какие какой какая у меня мои мой моя на в из по за и а есть это этой эту эти все всё дома лежит "
                   "дела дело дел задачи задача записи запись записей список покупки заметки заметках вещи вещь инвентарь "
                   "сегодня завтра вчера неделя неделе неделю выходные выходных горит горящие".split())


def query_stems(query: str) -> List[str]:
    from core.atelier.answer import stem
    words = re.findall(r"[\w-]+", str(query or "").casefold().replace("ё", "е"))
    return [stem(w) for w in words if w not in _EMPTY_WORDS]


def narrowed(lines: List[Tuple[str, str]], query: str, head: str = "") -> Listing:
    """(text to search, line) pairs filtered by the query. Nothing under the words: everything is shown and it is said —
    «инструменты» must not turn into «нет» while the list holds a screwdriver."""
    from core.atelier.answer import matches
    stems = query_stems(query)
    found = [line for text, line in lines if matches(text, stems)] if stems else []
    if found:                                   # the rest follows: a match by a word may miss the kin of it
        rest = [line for _, line in lines if line not in found]
        more = ", они первыми, дальше остальные" if rest else ""
        return Listing(found + rest, f"{head}по словам «{query}» — {len(found)} из {len(lines)}{more}:")
    note = f"по словам «{query}» ничего не подошло, вот все — {len(lines)}:" if stems else f"всего {len(lines)}:"
    return Listing([line for _, line in lines], f"{head}{note}" if lines else head.strip())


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
