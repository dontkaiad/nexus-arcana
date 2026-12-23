"""One 404 for every practice record that is not the signed-in owner's."""
from __future__ import annotations

from fastapi import HTTPException

from arcana.repos.pg_ownership import owns


def require_identity(user_id: str) -> None:
    """A caller the app has not recognised has no records: an empty id would read as «no owner filter» in the repos."""
    if not user_id:
        raise HTTPException(status_code=404, detail="not found")


async def require_own(kind: str, record_id, user_id: str) -> None:
    if not await owns(kind, record_id, user_id):
        raise HTTPException(status_code=404, detail=f"{kind} not found")
