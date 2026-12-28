"""Lines moved by the owner's hand between a client's card (Arcana) and the linked person's card (#561).

A move takes from one side and puts on the other: a fact is never on both. One transaction with its journal row
(client_fact_moves), under a lock of the client's row, so «Вернуть» can always put it back. No model, nothing is sent out."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import text

from core import memory_secrets
from core.db import get_engine
from core.memory_current import current_sql
from core.people import fact_hash, guess_fact_type, related_to_str
from core.repos import pg_fact_sources_repo
from core.repos import pg_people_repo as prepo
from core.repos.memories_table import memories

FIELDS = ("notes", "request")
CATEGORY = "👥 Люди"


class MoveError(Exception):
    """code: not_linked | not_found | changed | undone"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _lines(value: Optional[str]) -> List[str]:
    return (value or "").split("\n") if value else []


def _client(c, user_id: str, client_id: int, *, lock: bool = False):
    row = c.execute(text(
        "SELECT cl.person_id, cl.notes, cl.request, ct.code AS type_code FROM clients cl "
        "LEFT JOIN client_type ct ON ct.id = cl.type_id WHERE cl.id = :i AND cl.user_id = :u" + (" FOR UPDATE OF cl" if lock else "")),
        {"i": client_id, "u": user_id}).first()
    if not row:
        raise MoveError("not_found")
    return row


def _linked(c, user_id: str, client_id: int, *, lock: bool = False):
    """The client's row, only if there is another side to sort with: linked, and not the owner's own card."""
    row = _client(c, user_id, client_id, lock=lock)
    if not row.person_id or row.type_code == "self":
        raise MoveError("not_linked")
    return row


def _set(c, user_id: str, client_id: int, field: str, lines: List[str]) -> None:
    assert field in FIELDS
    c.execute(text(f"UPDATE clients SET {field} = :v WHERE id = :i AND user_id = :u"),
              {"v": "\n".join(lines) or None, "i": client_id, "u": user_id})


def _journal(c, **values: Any) -> int:
    return int(c.execute(text(
        "INSERT INTO client_fact_moves (user_id, client_id, memory_id, direction, field, line, position, created) "
        "VALUES (:user_id, :client_id, :memory_id, :direction, :field, :line, :position, :created) RETURNING id"), values).scalar_one())


def overview(user_id: str, client_id: int) -> Dict[str, Any]:
    """Both sides next to each other: the person's facts, the client's own lines, and what was moved and may go back."""
    with get_engine().connect() as c:
        client = _linked(c, user_id, client_id)
        facts = c.execute(text(
            f"SELECT id, fact_text FROM memories WHERE person_id = :p AND user_id = :u AND {current_sql()} ORDER BY id"),
            {"p": client.person_id, "u": user_id}).all()
        moved = c.execute(text(
            "SELECT id, direction, line FROM client_fact_moves WHERE user_id = :u AND client_id = :i AND undone_at IS NULL "
            "ORDER BY id DESC"), {"u": user_id, "i": client_id}).all()
    return {
        "facts": [{"id": r.id, "text": r.fact_text} for r in facts],
        "lines": [{"field": f, "text": line.strip()} for f in FIELDS for line in _lines(getattr(client, f)) if line.strip()],
        "moved": [{"id": r.id, "direction": r.direction, "text": r.line} for r in moved],
    }


def to_client(user_id: str, client_id: int, fact_id: int) -> int:
    """A fact of the person becomes a line of the client's notes; the fact is archived. → the id of the move."""
    with get_engine().begin() as c:
        client = _linked(c, user_id, client_id, lock=True)
        fact = c.execute(text(
            f"SELECT fact_text FROM memories WHERE id = :f AND user_id = :u AND person_id = :p AND {current_sql()} FOR UPDATE"),
            {"f": fact_id, "u": user_id, "p": client.person_id}).first()
        if not fact:
            raise MoveError("changed")
        line = " ".join(fact.fact_text.split())
        lines = _lines(client.notes)
        _set(c, user_id, client_id, "notes", lines + [line])
        c.execute(text("UPDATE memories SET is_archived = TRUE, updated_at = now() WHERE id = :f AND user_id = :u"),
                  {"f": fact_id, "u": user_id})
        return _journal(c, user_id=user_id, client_id=client_id, memory_id=fact_id, direction="to_client", field="notes",
                        line=line, position=len(lines), created=False)


def to_person(user_id: str, client_id: int, field: str, line: str) -> Dict[str, Any]:
    """A line of the client's notes or request becomes a fact of the person; the line leaves the card.
    → {move_id, memory_id, about, related_to, fact, created}: the caller indexes a new fact for the search."""
    if field not in FIELDS:
        raise MoveError("changed")
    fact = " ".join(line.split())
    memory_secrets.refuse(fact)
    with get_engine().begin() as c:
        client = _linked(c, user_id, client_id, lock=True)
        lines = _lines(getattr(client, field))
        position = next((n for n, x in enumerate(lines) if fact and " ".join(x.split()) == fact), None)
        if position is None:
            raise MoveError("changed")
        person = prepo.get_person(user_id, client.person_id)
        if not person:
            raise MoveError("not_linked")
        key = "person_%d_%s_%s" % (person["id"], guess_fact_type(fact), fact_hash(fact))
        related = related_to_str(person["name"], person.get("aliases") or [])
        # only a current fact is «already known»: a rejected or unchecked one would swallow the line, seen on neither side
        same = c.execute(text(f"SELECT id FROM memories WHERE key_name = :k AND user_id = :u AND person_id = :p AND {current_sql()}"),
                         {"k": key, "u": user_id, "p": person["id"]}).first()
        if same:                                     # she already knows it: nothing is added, and «Вернуть» removes nothing
            memory_id = int(same.id)
        else:
            memory_id = int(c.execute(memories.insert().values(
                fact_text=fact, key_name=key, category=CATEGORY, scope="nexus", source="manual", related_to=related,
                is_current=True, is_archived=False, user_id=user_id, person_id=person["id"],
                review_status="confirmed").returning(memories.c.id)).scalar_one())
            pg_fact_sources_repo.add_from_columns_in(c, user_id, memory_id, quote=None, provenance=None)
        _set(c, user_id, client_id, field, lines[:position] + lines[position + 1:])
        move_id = _journal(c, user_id=user_id, client_id=client_id, memory_id=memory_id, direction="to_person", field=field,
                           line=fact, position=position, created=not same)
    return {"move_id": move_id, "memory_id": memory_id, "about": {"person_id": person["id"]}, "related_to": related,
            "fact": fact, "created": not same}


def undo(user_id: str, client_id: int, move_id: int) -> None:
    """Put one move back. Refused (`changed`) when either side was edited since: nothing is overwritten."""
    with get_engine().begin() as c:
        client = _client(c, user_id, client_id, lock=True)
        move = c.execute(text(
            "SELECT memory_id, direction, field, line, position, created, undone_at FROM client_fact_moves "
            "WHERE id = :m AND user_id = :u AND client_id = :i FOR UPDATE"), {"m": move_id, "u": user_id, "i": client_id}).first()
        if not move:
            raise MoveError("not_found")
        if move.undone_at is not None:
            raise MoveError("undone")
        lines = _lines(getattr(client, move.field))
        if move.direction == "to_client":
            position = next((n for n in range(len(lines) - 1, -1, -1) if lines[n] == move.line), None)
            if position is None:
                raise MoveError("changed")
            _set(c, user_id, client_id, move.field, lines[:position] + lines[position + 1:])
            c.execute(text("UPDATE memories SET is_archived = FALSE, updated_at = now() WHERE id = :f AND user_id = :u"),
                      {"f": move.memory_id, "u": user_id})
        else:
            if move.created and not c.execute(text(
                    "UPDATE memories SET is_archived = TRUE, updated_at = now() "
                    "WHERE id = :f AND user_id = :u AND NOT is_archived AND fact_text = :t"),
                    {"f": move.memory_id, "u": user_id, "t": move.line}).rowcount:
                raise MoveError("changed")
            _set(c, user_id, client_id, move.field, lines[:move.position] + [move.line] + lines[move.position:])
        c.execute(text("UPDATE client_fact_moves SET undone_at = now() WHERE id = :m AND user_id = :u"), {"m": move_id, "u": user_id})
