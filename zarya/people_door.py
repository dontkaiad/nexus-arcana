"""Who is writing to Zarya and what to call them (#602): her only way to the shared `grants` of the core.

When Zarya moves out, these become the shared base she connects to herself or a call to the login service; the callers
do not change."""
from __future__ import annotations

from typing import Optional

from core import auth_grants, user_manager


async def booking_role(tg_id: int) -> str:
    return await auth_grants.booking_role(tg_id)


async def get_display_name(tg_id: int) -> Optional[str]:
    return await auth_grants.get_display_name(tg_id)


async def owner_key(tg_id: int) -> Optional[str]:
    """The key the owner's records are kept under, None for a stranger."""
    return await user_manager.get_user_id(tg_id)


def call_name(full: Optional[str]) -> str:
    return auth_grants.call_name(full)
