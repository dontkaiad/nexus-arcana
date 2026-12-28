"""PG implementation of the inbox of thoughts. Every query is bound to the owner's user_id.

Joining: a part belongs to an open thought of the same chat when it was sent no further than WINDOW from it (by the time
Telegram gives, not by the time of the write), up to MAX_PARTS. Nothing waits in memory, so a restart loses nothing, and the
order of the writes does not matter: a part that fills the gap between two thoughts joins them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import and_, delete, func, insert, null, select, text, update

from core import memory_secrets
from nexus.repos.inbox_tables import parts, states, thoughts

WINDOW = timedelta(seconds=6)
MAX_PARTS = 20
# stands where a message with a secret was (#554): the words are not kept, and the agent does not read such a thought
SECRET_MARK = "[в сообщении секрет, текст не сохранён]"


@dataclass
class Part:
    message_id: int
    source: str
    is_foreign: bool
    text: str
    sent_at: datetime


@dataclass
class Thought:
    id: int
    user_id: str
    chat_id: int
    state: str
    text: str
    links: list
    result: Optional[dict]
    parts: List[Part] = field(default_factory=list)


def _engine():
    from core.db import get_engine
    return get_engine()


def _state_id(conn, code: str) -> int:
    return conn.execute(select(states.c.id).where(states.c.code == code)).scalar_one()


def _refresh(conn, user_id: str, thought_id: int) -> None:
    """The text and the time span of a thought follow its parts; a thought without parts is removed."""
    rows = conn.execute(select(parts.c.text, parts.c.sent_at).where(parts.c.thought_id == thought_id, parts.c.user_id == user_id)
                        .order_by(parts.c.message_id)).all()
    if not rows:
        conn.execute(delete(thoughts).where(thoughts.c.id == thought_id, thoughts.c.user_id == user_id))
        return
    conn.execute(update(thoughts).where(thoughts.c.id == thought_id, thoughts.c.user_id == user_id).values(
        text="\n".join(r.text for r in rows if r.text), first_part_at=min(r.sent_at for r in rows),
        last_part_at=max(r.sent_at for r in rows), updated_at=func.now()))


def _size(conn, thought_id: int) -> int:
    return conn.execute(select(func.count()).select_from(parts).where(parts.c.thought_id == thought_id)).scalar_one()


def put_part(user_id: str, chat_id: int, message_id: int, sent_at: datetime, source: str, is_foreign: bool,
             body: str) -> Optional[int]:
    """Writes one message. The same message twice is written once; words that came later (a transcript) fill an empty part.
    Returns the thought id, None when nothing was written."""
    body = body.replace("\x00", "")
    if memory_secrets.find(body):
        body = SECRET_MARK
    with _engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"inbox:{chat_id}"})
        known = c.execute(select(parts.c.id, parts.c.thought_id, parts.c.text, parts.c.user_id).where(
            and_(parts.c.chat_id == chat_id, parts.c.message_id == message_id))).first()
        if known:
            if known.user_id != user_id or known.text or not body:
                return None
            c.execute(update(parts).where(and_(parts.c.id == known.id, parts.c.user_id == user_id)).values(text=body))
            _refresh(c, user_id, known.thought_id)
            return known.thought_id
        new_state = _state_id(c, "new")
        near = [r.id for r in c.execute(select(thoughts.c.id).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.chat_id == chat_id, thoughts.c.state_id == new_state,
            thoughts.c.first_part_at <= sent_at + WINDOW, thoughts.c.last_part_at >= sent_at - WINDOW,
        )).order_by(thoughts.c.first_part_at, thoughts.c.id))]
        target = next((t for t in near if _size(c, t) < MAX_PARTS), None)
        if target is None:
            target = c.execute(insert(thoughts).values(
                user_id=user_id, chat_id=chat_id, state_id=new_state, first_part_at=sent_at, last_part_at=sent_at
            ).returning(thoughts.c.id)).scalar_one()
        c.execute(insert(parts).values(thought_id=target, user_id=user_id, chat_id=chat_id, message_id=message_id,
                                       source=source, is_foreign=is_foreign, text=body, sent_at=sent_at))
        for other in near:
            if other != target and _size(c, target) + _size(c, other) <= MAX_PARTS:
                moved = c.execute(select(thoughts.c.links).where(thoughts.c.id == other)).scalar_one()
                c.execute(update(parts).where(and_(parts.c.thought_id == other, parts.c.user_id == user_id))
                          .values(thought_id=target))
                if moved:
                    _add_links(c, user_id, target, moved)
                _refresh(c, user_id, other)
        _refresh(c, user_id, target)
        return target


def drop_empty_part(user_id: str, chat_id: int, message_id: int) -> None:
    """A voice message that gave no words leaves no trace."""
    with _engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"inbox:{chat_id}"})
        row = c.execute(delete(parts).where(and_(
            parts.c.user_id == user_id, parts.c.chat_id == chat_id, parts.c.message_id == message_id, parts.c.text == "",
        )).returning(parts.c.thought_id)).first()
        if row:
            _refresh(c, user_id, row.thought_id)


def _add_links(conn, user_id: str, thought_id: int, links: list) -> None:
    have = conn.execute(select(thoughts.c.links).where(and_(thoughts.c.id == thought_id, thoughts.c.user_id == user_id))
                        .with_for_update()).scalar_one_or_none()
    if have is None:
        return
    merged = {link.get("key"): link for link in have}
    for link in links:
        # what a page said replaces the bare address; a bare address never replaces what is known
        if link.get("key") not in merged or "opened" in link:
            merged[link.get("key")] = link
    have = list(merged.values())
    conn.execute(update(thoughts).where(and_(thoughts.c.id == thought_id, thoughts.c.user_id == user_id))
                 .values(links=have, updated_at=func.now()))


def add_links(user_id: str, chat_id: int, message_id: int, links: list) -> None:
    """Links are put on the thought that holds the message now: it may have been joined with another meanwhile."""
    with _engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"inbox:{chat_id}"})
        tid = c.execute(select(parts.c.thought_id).where(and_(
            parts.c.user_id == user_id, parts.c.chat_id == chat_id, parts.c.message_id == message_id))).scalar_one_or_none()
        if tid is not None:
            _add_links(c, user_id, tid, links)


def thought_of(user_id: str, chat_id: int, message_id: int) -> Optional[int]:
    with _engine().connect() as c:
        return c.execute(select(parts.c.thought_id).where(and_(
            parts.c.user_id == user_id, parts.c.chat_id == chat_id, parts.c.message_id == message_id))).scalar_one_or_none()


def seen_link(user_id: str, key: str) -> Optional[int]:
    """The earliest thought of this owner that already has the link."""
    with _engine().connect() as c:
        return c.execute(select(thoughts.c.id).where(and_(
            thoughts.c.user_id == user_id, thoughts.c.links.contains([{"key": key}]))).order_by(thoughts.c.id)
            .limit(1)).scalar_one_or_none()


def _read(conn, rows) -> List[Thought]:
    out = []
    for r in rows:
        got = conn.execute(select(parts).where(and_(parts.c.thought_id == r.id, parts.c.user_id == r.user_id))
                           .order_by(parts.c.message_id)).all()
        out.append(Thought(r.id, r.user_id, r.chat_id, r.code, r.text, r.links, r.result,
                           [Part(p.message_id, p.source, p.is_foreign, p.text, p.sent_at) for p in got]))
    return out


def _select():
    return select(thoughts, states.c.code).join(states, states.c.id == thoughts.c.state_id)


def get(user_id: str, thought_id: int) -> Optional[Thought]:
    with _engine().connect() as c:
        got = _read(c, c.execute(_select().where(and_(thoughts.c.user_id == user_id, thoughts.c.id == thought_id))))
    return got[0] if got else None


# A thought is planned once, well after it is complete: a voice message is transcribed within this time.
PLAN_AFTER = timedelta(seconds=30)
PLAN_NOT_OLDER = timedelta(hours=1)          # switching the agent on does not read the whole backlog
PLAN_VOICE_WAIT = timedelta(minutes=5)


def claim_for_plan(now: Optional[datetime] = None, limit: int = 5) -> List[Thought]:
    """Takes thoughts nobody has planned: marks them in one statement, so a second pass or a second process gets none of
    them and no thought is paid for twice."""
    now = now or datetime.now(timezone.utc)
    with _engine().begin() as c:
        ids = c.execute(text(
            "UPDATE inbox_thoughts SET result = '{\"status\": \"planning\"}'::jsonb, updated_at = now() WHERE id IN ("
            "SELECT t.id FROM inbox_thoughts t JOIN inbox_thought_states s ON s.id = t.state_id "
            "WHERE s.code = 'new' AND t.result IS NULL AND t.text <> '' AND t.last_part_at <= :quiet "
            "AND position(:secret IN t.text) = 0 "
            "AND t.last_part_at >= :since "
            # a voice message still being transcribed holds an empty part: wait for its words, a few minutes at most
            "AND NOT EXISTS (SELECT 1 FROM inbox_thought_parts p WHERE p.thought_id = t.id AND p.text = '' "
            "AND p.sent_at > :voice) ORDER BY t.id LIMIT :n FOR UPDATE OF t SKIP LOCKED) RETURNING id"),
            {"quiet": now - PLAN_AFTER, "since": now - PLAN_NOT_OLDER, "n": limit,
             "voice": now - PLAN_VOICE_WAIT, "secret": SECRET_MARK}).scalars().all()
        rows = c.execute(_select().where(thoughts.c.id.in_(ids)).order_by(thoughts.c.id)).all()
        return _read(c, rows)


def set_result(user_id: str, thought_id: int, result: Optional[dict]) -> None:
    with _engine().begin() as c:
        c.execute(update(thoughts).where(and_(thoughts.c.id == thought_id, thoughts.c.user_id == user_id))
                  .values(result=null() if result is None else result, updated_at=func.now()))


def search_words(user_id: str, words: List[str], limit: int = 10) -> List[str]:
    """Her own past messages that hold every word, newest first, with the day. Forwarded ones are somebody else's."""
    q = select(parts.c.text, parts.c.sent_at).where(and_(parts.c.user_id == user_id, parts.c.is_foreign.is_(False)))
    for word in words:
        q = q.where(parts.c.text.icontains(word, autoescape=True))
    with _engine().connect() as c:
        rows = c.execute(q.order_by(parts.c.sent_at.desc()).limit(limit)).all()
    return [f"{r.sent_at:%Y-%m-%d}: {r.text[:500]}" for r in rows]


def ready(user_id: str, now: Optional[datetime] = None) -> List[Thought]:
    """New thoughts that no further message will join: quiet for WINDOW, or full."""
    now = now or datetime.now(timezone.utc)
    with _engine().connect() as c:
        rows = c.execute(_select().where(and_(thoughts.c.user_id == user_id, states.c.code == "new"))
                         .order_by(thoughts.c.first_part_at, thoughts.c.id)).all()
        full = {r.id for r in rows if _size(c, r.id) >= MAX_PARTS}
        return _read(c, [r for r in rows if r.id in full or r.last_part_at <= now - WINDOW])
