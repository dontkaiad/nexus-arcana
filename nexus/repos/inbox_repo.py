"""The inbox of thoughts for handlers: the PG calls off the event loop."""
from __future__ import annotations

import asyncio

from nexus.repos import pg_inbox_repo as pg

SECRET_MARK = pg.SECRET_MARK


async def put_part(*args):
    return await asyncio.to_thread(pg.put_part, *args)


async def drop_empty_part(*args):
    return await asyncio.to_thread(pg.drop_empty_part, *args)


async def add_links(*args):
    return await asyncio.to_thread(pg.add_links, *args)


async def seen_link(*args):
    return await asyncio.to_thread(pg.seen_link, *args)


async def thought_of(*args):
    return await asyncio.to_thread(pg.thought_of, *args)
