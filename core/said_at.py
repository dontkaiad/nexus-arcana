"""When the words being handled were said. A message read later (a kept thought) is of that moment, not of now."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, tzinfo
from typing import Iterator, Optional

_at: ContextVar[Optional[datetime]] = ContextVar("said_at", default=None)


@contextmanager
def said(at: datetime) -> Iterator[None]:
    token = _at.set(at)
    try:
        yield
    finally:
        _at.reset(token)


def now(tz: tzinfo) -> datetime:
    at = _at.get()
    return at.astimezone(tz) if at else datetime.now(tz)
