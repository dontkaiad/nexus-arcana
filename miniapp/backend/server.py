"""miniapp/backend/server.py — uvicorn runner для встраивания в процесс Nexus.

Порт 8000. Проверить занятость: `lsof -i :8000`.
"""
from __future__ import annotations

import asyncio
import logging
import re

import uvicorn

from miniapp.backend.app import app
from miniapp.backend.atelier_ops import ping_ready

logger = logging.getLogger("miniapp.server")

_FEED_PATH = re.compile(r"(/feed/(?:nexus/)?)[0-9a-fA-F]{20,}(\.ics)")


class RedactFeedTokens(logging.Filter):
    """The calendar feed URLs are secrets (the token IS the access): uvicorn's access line would print them."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_FEED_PATH.sub(r"\1<hidden>\2", a) if isinstance(a, str) else a
                                for a in record.args)
        return True


def install_feed_redaction() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactFeedTokens) for f in access.filters):
        access.addFilter(RedactFeedTokens())


async def run_api_in_background(host: str = "0.0.0.0", port: int = 8000) -> None:
    config = uvicorn.Config(app, host=host, port=port, log_level="info", loop="asyncio")
    install_feed_redaction()                    # после Config: он переконфигурирует логгеры uvicorn
    server = uvicorn.Server(config)
    logger.info("Starting FastAPI on %s:%s", host, port)
    announce = asyncio.create_task(_announce_when_started(server))
    try:
        await server.serve()
    finally:
        announce.cancel()


async def _announce_when_started(server: uvicorn.Server) -> None:
    """Atelier start ping: only after the port is really accepting requests."""
    while not server.started:
        await asyncio.sleep(0.2)
    await ping_ready()
