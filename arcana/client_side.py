"""What Arcana knows about the other card of a client (#561): that it exists. Its facts are not read."""
from __future__ import annotations

import asyncio

from core.repos import pg_client_links


async def in_people(user_id: str, client_id) -> bool:
    links = await asyncio.to_thread(pg_client_links.person_ids_by_client, user_id)
    return str(client_id) in links
