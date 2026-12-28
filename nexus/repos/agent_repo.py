"""The agent's state for handlers: the PG calls off the event loop."""
from __future__ import annotations

import asyncio

from nexus.repos import pg_agent_repo as pg
from nexus.repos import pg_inbox_repo


def _off(fn):
    async def call(*args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)
    return call


hold, move, forgotten, unsorted = _off(pg.hold), _off(pg.move), _off(pg.forgotten), _off(pg.unsorted)
asked_by_message = _off(pg.asked_by_message)
waiting, offer_waiting, take_waiting = _off(pg.waiting), _off(pg.offer_waiting), _off(pg.take_waiting)
add_write, take_writes, put_back = _off(pg.add_write), _off(pg.take_writes), _off(pg.put_back)
written, task_refs, standing = _off(pg.written), _off(pg.task_refs), _off(pg.standing)
add_rule, list_rules, delete_rule = _off(pg.add_rule), _off(pg.list_rules), _off(pg.delete_rule)
get, set_result = _off(pg_inbox_repo.get), _off(pg_inbox_repo.set_result)
