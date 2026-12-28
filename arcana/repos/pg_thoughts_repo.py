"""Arcana's thoughts: a message of the owner as it came. Every query is bound to the owner's user_id.

A thought holds parts, so a later window can join messages sent in a row without a change of the tables; today each
message is a thought of its own. Nothing is removed by age, as in the inbox of Nexus. The words go nowhere from here:
not into logs, not to a model."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from sqlalchemy import and_, delete, func, insert, null, or_, select, text, update

from arcana.repos.thoughts_tables import parts, states, thoughts
from core import memory_secrets
from core.db import get_engine
from core.owner import require_owner

# stands where a message with a secret was (#554): the words are not kept
SECRET_MARK = "[в сообщении секрет, текст не сохранён]"
CLAIM = timedelta(minutes=10)          # a sorting that never finished (a restart) frees the thought after this


@dataclass
class Thought:
    id: int
    state: str
    text: str
    message_id: int
    source: str
    said_at: datetime
    context: str = ""
    file_id: Optional[str] = None


def _state_id(code: str):
    return select(states.c.id).where(states.c.code == code).scalar_subquery()


def _mine(user_id: str, thought_id: int):
    return and_(thoughts.c.id == thought_id, thoughts.c.user_id == require_owner(user_id))


def put(user_id: str, chat_id: int, message_id: int, sent_at: datetime, source: str, is_foreign: bool,
        body: str, context: str = "", file_id: Optional[str] = None) -> Tuple[int, str, bool]:
    """(thought id, state, written now). The same message twice is written once."""
    owner = require_owner(user_id)
    body = body.replace("\x00", "")
    context = context.replace("\x00", "")
    if memory_secrets.find(body):
        body, context, file_id = SECRET_MARK, "", None
    elif memory_secrets.find(context):
        context = ""
    with get_engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"arcana-thought:{chat_id}"})
        known = c.execute(select(thoughts.c.id, states.c.code).select_from(
            parts.join(thoughts, thoughts.c.id == parts.c.thought_id).join(states, states.c.id == thoughts.c.state_id))
            .where(parts.c.chat_id == chat_id, parts.c.message_id == message_id, parts.c.user_id == owner)).first()
        if known:
            return known.id, known.code, False
        new_id = c.execute(insert(thoughts).values(
            user_id=owner, chat_id=chat_id, state_id=_state_id("new"), text=body, first_part_at=sent_at,
            last_part_at=sent_at).returning(thoughts.c.id)).scalar_one()
        c.execute(insert(parts).values(thought_id=new_id, user_id=owner, chat_id=chat_id, message_id=message_id,
                                       source=source, is_foreign=is_foreign, text=body, sent_at=sent_at,
                                       context=context, file_id=file_id))
    return new_id, "new", True


def drop(user_id: str, thought_id: int) -> None:
    """The message turned out to be an answer to an open dialog: it is no thought."""
    with get_engine().begin() as c:
        c.execute(delete(thoughts).where(_mine(user_id, thought_id)))


def _read(user_id: str, where) -> List[Thought]:
    stmt = (select(thoughts.c.id, states.c.code, thoughts.c.text, parts.c.message_id, parts.c.source, parts.c.sent_at,
                   parts.c.context, parts.c.file_id)
            .select_from(thoughts.join(states, states.c.id == thoughts.c.state_id)
                         .join(parts, parts.c.thought_id == thoughts.c.id))
            .where(thoughts.c.user_id == require_owner(user_id), where).order_by(thoughts.c.first_part_at, thoughts.c.id, parts.c.message_id))
    with get_engine().connect() as c:
        rows = c.execute(stmt).all()
    return [Thought(r.id, r.code, r.text, r.message_id, r.source, r.sent_at, r.context, r.file_id) for r in rows]


def get(user_id: str, thought_id: int) -> Optional[Thought]:
    got = _read(user_id, thoughts.c.id == thought_id)
    return got[0] if got else None


def _stale_ask(now: datetime):
    """The restart came while the model was being asked: nothing was written for it yet."""
    return and_(thoughts.c.state_id == _state_id("new"), thoughts.c.result["asking"].astext < (now - CLAIM).isoformat())


def waiting(user_id: str, chat_id: int, now: Optional[datetime] = None) -> List[Thought]:
    """What the model never read, oldest first."""
    now = now or datetime.now(timezone.utc)
    return _read(user_id, and_(thoughts.c.chat_id == chat_id,
                               or_(states.c.code == "unsorted", _stale_ask(now))))


def asking(user_id: str, thought_id: int, is_asking: bool, now: Optional[datetime] = None) -> None:
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        c.execute(update(thoughts).where(_mine(user_id, thought_id), thoughts.c.state_id == _state_id("new"))
                  .values(result={"asking": now.isoformat()} if is_asking else null(), updated_at=func.now()))


def move(user_id: str, thought_id: int, src: str, dst: str) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(update(thoughts).where(_mine(user_id, thought_id), thoughts.c.state_id == _state_id(src))
                              .values(state_id=_state_id(dst), result=null(), updated_at=func.now())).rowcount)


def claim(user_id: str, thought_id: int, now: Optional[datetime] = None) -> bool:
    """Takes a waiting thought for one sorting: a second press meanwhile gets nothing."""
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        c.execute(update(thoughts).where(_mine(user_id, thought_id), _stale_ask(now))
                  .values(state_id=_state_id("unsorted"), result=null()))
        row = c.execute(select(thoughts.c.result).where(_mine(user_id, thought_id), thoughts.c.state_id == _state_id("unsorted"))
                        .with_for_update()).first()
        if row is None:
            return False
        taken = (row.result or {}).get("claimed")
        if taken and datetime.fromisoformat(taken) > now - CLAIM:
            return False
        c.execute(update(thoughts).where(_mine(user_id, thought_id))
                  .values(result={"claimed": now.isoformat()}, updated_at=func.now()))
    return True


def release(user_id: str, thought_id: int) -> None:
    with get_engine().begin() as c:
        c.execute(update(thoughts).where(_mine(user_id, thought_id)).values(result=null(), updated_at=func.now()))
