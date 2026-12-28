"""The writing routes of the cats while this database does not hold them (CATS_BACKEND frozen or api, ADR-0080)."""
from __future__ import annotations

from fastapi import HTTPException, Request

from core import cats_gate


async def cats_local_writes(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    try:
        cats_gate.check_local_write()
    except cats_gate.CatsError as e:
        raise HTTPException(status_code=503, detail=e.say) from None
