"""Клиент API ядра для модуля. Ядро необязательно: не настроено или не отвечает — None / False, модуль работает сам.

Контракт (сейчас его описывает только модуль Ателье в своём docs/API.md; **ядро эти два маршрута ещё не отдаёт**):

  POST /api/modules/<module>/owner   {"tg_id": int}                        → {"tz_offset": -12..14, "city": str}
  POST /api/modules/<module>/notify  {"tg_id": int, "text": str, "undo_id"?: int}  → 2xx

``text`` — готовый HTML-безопасный текст. Токен — ``Authorization: Bearer``. Нужен extra ``client``.
В лог идут только путь, код ответа и класс исключения. Кеш и «последнее известное значение» — дело модуля: у него своя база.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("heylark_kit.core_api")

_MODULE_RE = re.compile(r"[a-z][a-z0-9_-]{1,31}")


class CoreClient:
    def __init__(self, base_url: str, token: str, module: str, *, timeout: float = 3.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        if not _MODULE_RE.fullmatch(module):
            raise ValueError("module: a short lowercase name, such as atelier")
        self.base_url, self.token, self.module = (base_url or "").rstrip("/"), token or "", module
        self.timeout, self._transport = timeout, transport

    @property
    def connected(self) -> bool:
        return bool(self.base_url and self.token)

    async def post(self, path: str, body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """JSON-объект ответа или None. Не бросает."""
        if not self.connected:
            return None
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                r = await client.post(self.base_url + path, json=body,
                                      headers={"Authorization": f"Bearer {self.token}"})
            if r.status_code >= 400:
                logger.warning("core %s answered %s", path, r.status_code)
                return None
            data = r.json()
            return data if isinstance(data, dict) else None
        except Exception as e:  # noqa: BLE001 — отсутствие ядра — обычное состояние
            logger.warning("core %s unreachable (%s)", path, type(e).__name__)
            return None

    async def owner(self, tg_id: int) -> Optional[Dict[str, Any]]:
        """{"tz_offset": int, "city": str | None} — только с годным смещением, иначе None."""
        data = await self.post(f"/api/modules/{self.module}/owner", {"tg_id": int(tg_id)})
        offset = (data or {}).get("tz_offset")
        if not isinstance(offset, int) or isinstance(offset, bool) or not -12 <= offset <= 14:
            return None
        city = data.get("city")
        return {"tz_offset": offset, "city": city.strip()[:120] if isinstance(city, str) and city.strip() else None}

    async def notify(self, tg_id: int, text: str, undo_id: Optional[int] = None) -> bool:
        body: Dict[str, Any] = {"tg_id": int(tg_id), "text": text}
        if undo_id is not None:
            body["undo_id"] = int(undo_id)
        return (await self.post(f"/api/modules/{self.module}/notify", body)) is not None
