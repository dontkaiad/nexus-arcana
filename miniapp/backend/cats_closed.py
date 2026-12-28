"""The routes of the cats while this database does not hold them (ADR-0080): `frozen` refuses writes, `api` refuses reads
too (the rows here are stale). The list of cats stays readable for the «last done» lines of the care schedule."""
from __future__ import annotations

from fastapi import HTTPException, Request

from core import cats_gate


async def cats_local_writes(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS") and (cats_gate.backend() != "api" or request.url.path.rstrip("/").endswith("/cats")):
        return
    try:
        cats_gate.check_local_write()
    except cats_gate.CatsError as e:
        raise HTTPException(status_code=503, detail=e.say) from None
