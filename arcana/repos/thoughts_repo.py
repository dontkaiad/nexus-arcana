"""Arcana's thoughts for handlers: the PG calls off the event loop."""
from __future__ import annotations

import asyncio

from arcana.repos import pg_thoughts_repo as pg

Thought, SECRET_MARK = pg.Thought, pg.SECRET_MARK


async def put(*args):
    return await asyncio.to_thread(pg.put, *args)


async def asking(user_id: str, thought_id: int, is_asking: bool) -> None:
    await asyncio.to_thread(pg.asking, user_id, thought_id, is_asking)


async def drop(user_id: str, thought_id: int) -> None:
    await asyncio.to_thread(pg.drop, user_id, thought_id)


async def get(user_id: str, thought_id: int):
    return await asyncio.to_thread(pg.get, user_id, thought_id)


async def waiting(user_id: str, chat_id: int):
    return await asyncio.to_thread(pg.waiting, user_id, chat_id)


async def move(user_id: str, thought_id: int, src: str, dst: str) -> bool:
    return await asyncio.to_thread(pg.move, user_id, thought_id, src, dst)


async def claim(user_id: str, thought_id: int) -> bool:
    return await asyncio.to_thread(pg.claim, user_id, thought_id)


async def release(user_id: str, thought_id: int) -> None:
    await asyncio.to_thread(pg.release, user_id, thought_id)
