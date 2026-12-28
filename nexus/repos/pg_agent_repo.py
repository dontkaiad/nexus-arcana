"""PG implementation of what the agent keeps beside the inbox: the state of a thought it took, what it wrote, the rules.
Every query is bound to the owner's user_id. Parts of a thought are only read: her words are never changed."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import and_, cast, delete, func, null, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert

from nexus.repos import pg_inbox_repo as inbox
from nexus.repos.inbox_tables import agent_rules as rules
from nexus.repos.inbox_tables import agent_writes as writes
from nexus.repos.inbox_tables import parts, thoughts

RULES_MAX = 30


def _engine():
    from core.db import get_engine
    return get_engine()


def hold(user_id: str, chat_id: int, message_id: int) -> Optional[int]:
    """The thought of a message the live agent was given. «held» says a reply is owed: a restart must not forget it."""
    with _engine().begin() as c:
        return c.execute(update(thoughts).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.result.is_(None),
            thoughts.c.id.in_(select(parts.c.thought_id).where(and_(
                parts.c.user_id == user_id, parts.c.chat_id == chat_id, parts.c.message_id == message_id)))))
            .values(result={"status": "held"}).returning(thoughts.c.id)).scalar_one_or_none()


def move(user_id: str, thought_id: int, to: str, *, frm: Sequence[str], result: Optional[dict] = None) -> bool:
    """Changes the state in one statement, only from the given states: a second press or pass gets False and does nothing."""
    with _engine().begin() as c:
        ids = [inbox._state_id(c, code) for code in frm]
        values: Dict[str, Any] = {"state_id": inbox._state_id(c, to), "updated_at": func.now()}
        if result is not None:
            values["result"] = result
        return c.execute(update(thoughts).where(and_(
            thoughts.c.id == thought_id, thoughts.c.user_id == user_id, thoughts.c.state_id.in_(ids)))
            .values(**values).returning(thoughts.c.id)).scalar_one_or_none() is not None


def forgotten(older: timedelta = timedelta(minutes=3)) -> List[inbox.Thought]:
    """Thoughts held for a reply that never came (a restart): taken once, marked unsorted."""
    with _engine().begin() as c:
        new, unsorted = inbox._state_id(c, "new"), inbox._state_id(c, "unsorted")
        ids = c.execute(update(thoughts).where(and_(
            thoughts.c.state_id.in_([new, unsorted]), thoughts.c.result["status"].astext == "held",
            thoughts.c.last_part_at <= datetime.now(timezone.utc) - older))
            .values(state_id=unsorted, result={"status": "forgotten"}, updated_at=func.now())
            .returning(thoughts.c.id)).scalars().all()
        rows = c.execute(inbox._select().where(thoughts.c.id.in_(ids)).order_by(thoughts.c.id)).all()
        return inbox._read(c, rows)


def unsorted(user_id: str, limit: int = 20) -> List[str]:
    with _engine().connect() as c:
        code = [inbox._state_id(c, s) for s in ("unsorted", "asked")]
        return [r for r in c.execute(select(thoughts.c.text).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.state_id.in_(code), thoughts.c.text != ""))
            .order_by(thoughts.c.id.desc()).limit(limit)).scalars()]


# a thought kept while there was no model («no_model»), or taken to be sorted by a run that never ended
def _waits():
    status = thoughts.c.result["status"].astext
    stale = datetime.now(timezone.utc) - timedelta(minutes=10)
    return or_(status == "no_model", and_(status == "sorting", thoughts.c.updated_at <= stale))


def waiting(user_id: str) -> int:
    with _engine().connect() as c:
        return c.execute(select(func.count()).select_from(thoughts).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.state_id == inbox._state_id(c, "unsorted"), _waits()))).scalar_one()


def offer_waiting(user_id: str) -> int:
    """How many wait, when some of them have not been offered yet; else 0. Each is offered once."""
    with _engine().begin() as c:
        mine = and_(thoughts.c.user_id == user_id, thoughts.c.state_id == inbox._state_id(c, "unsorted"), _waits())
        new = c.execute(update(thoughts).where(and_(mine, thoughts.c.result["offered"].astext.is_(None)))
                        .values(result=thoughts.c.result.concat(cast({"offered": True}, JSONB)))
                        .returning(thoughts.c.id)).scalars().all()
        return c.execute(select(func.count()).select_from(thoughts).where(mine)).scalar_one() if new else 0


def take_waiting(user_id: str, limit: int = 20) -> List[int]:
    """Claims the oldest waiting thoughts in one statement: a second press gets none of them."""
    with _engine().begin() as c:
        mine = and_(thoughts.c.user_id == user_id, thoughts.c.state_id == inbox._state_id(c, "unsorted"), _waits())
        picked = select(thoughts.c.id).where(mine).order_by(thoughts.c.id).limit(limit).with_for_update(skip_locked=True)
        return sorted(c.execute(update(thoughts).where(and_(mine, thoughts.c.id.in_(picked)))
                                .values(result={"status": "sorting"}, updated_at=func.now())
                                .returning(thoughts.c.id)).scalars())


def asked_by_message(user_id: str, chat_id: int, message_id: int) -> Optional[int]:
    """The thought whose question is that message of the bot."""
    with _engine().connect() as c:
        return c.execute(select(thoughts.c.id).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.chat_id == chat_id,
            thoughts.c.state_id == inbox._state_id(c, "asked"),
            thoughts.c.result["question_message"].astext == str(int(message_id))))).scalar_one_or_none()


def add_write(user_id: str, thought_id: int, kind: str, ref: str, label: str) -> None:
    with _engine().begin() as c:
        c.execute(writes.insert().values(user_id=user_id, thought_id=thought_id, kind=kind, ref=str(ref), label=label))


def written(user_id: str, thought_id: int) -> List[str]:
    """What the thought has on record now."""
    with _engine().connect() as c:
        return list(c.execute(select(writes.c.label).where(and_(
            writes.c.user_id == user_id, writes.c.thought_id == thought_id, writes.c.undone_at.is_(None)))
            .order_by(writes.c.id)).scalars())


def standing(user_id: str, thought_id: int) -> List[Dict[str, Any]]:
    """The live records of a thought with their numbers: each can be taken back on its own."""
    with _engine().connect() as c:
        rows = c.execute(select(writes.c.id, writes.c.kind, writes.c.ref, writes.c.label).where(and_(
            writes.c.user_id == user_id, writes.c.thought_id == thought_id, writes.c.undone_at.is_(None)))
            .order_by(writes.c.id)).all()
        return [dict(r._mapping) for r in rows]


def task_refs(user_id: str, thought_id: int) -> List[str]:
    """The tasks the thought has on record now."""
    with _engine().connect() as c:
        return list(c.execute(select(writes.c.ref).where(and_(
            writes.c.user_id == user_id, writes.c.thought_id == thought_id, writes.c.undone_at.is_(None),
            writes.c.kind == "task")).order_by(writes.c.id)).scalars())


def take_writes(user_id: str, thought_id: int, only: int = 0) -> List[Dict[str, Any]]:
    """Marks the live records of a thought undone and gives them: they are taken back once."""
    with _engine().begin() as c:
        rows = c.execute(update(writes).where(and_(
            writes.c.user_id == user_id, writes.c.thought_id == thought_id, writes.c.undone_at.is_(None),
            *([writes.c.id == only] if only else [])))
            .values(undone_at=func.now()).returning(writes.c.id, writes.c.kind, writes.c.ref, writes.c.label, writes.c.created_at)).all()
        return [dict(r._mapping) for r in sorted(rows, key=lambda r: r.id)]


def put_back(user_id: str, write_id: int) -> None:
    """An undo that failed: the record is live again."""
    with _engine().begin() as c:
        c.execute(update(writes).where(and_(writes.c.id == write_id, writes.c.user_id == user_id))
                  .values(undone_at=null()))


def add_rule(user_id: str, body: str) -> None:
    with _engine().begin() as c:
        c.execute(insert(rules).values(user_id=user_id, text=body).on_conflict_do_update(
            constraint="uq_agent_rule", set_={"used_count": rules.c.used_count + 1}))


def list_rules(user_id: str, limit: int = RULES_MAX) -> List[Dict[str, Any]]:
    """The most used first."""
    with _engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(select(rules.c.id, rules.c.text).where(rules.c.user_id == user_id)
                                                    .order_by(rules.c.used_count.desc(), rules.c.id.desc()).limit(limit))]


def delete_rule(user_id: str, rule_id: int) -> bool:
    with _engine().begin() as c:
        return c.execute(delete(rules).where(and_(rules.c.id == rule_id, rules.c.user_id == user_id))).rowcount > 0
