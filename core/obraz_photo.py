"""core/obraz_photo.py — photos of Atelier items: the one way in for the dashboard and the Nexus bot.

A photo is a private Cloudinary asset (`authenticated`); the item keeps only its `photo_public_id`. The dashboard
gets URLs signed here for two fixed sizes, so neither the plain delivery URL nor any other size opens the asset.
Storage calls go through core.cloudinary_client; rows change only through core.repos.pg_obraz_repo.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any, Dict, Optional, Tuple

from core import cloudinary_client as storage
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import ITEM_TYPES, SEASONS

logger = logging.getLogger("core.obraz_photo")

FOLDER = "obraz"
MAX_BYTES = 10 * 1024 * 1024
LINK_MAX = 2000
CARD = "c_limit,h_1200,w_1200/f_auto,q_auto"          # the card: the whole thing, not cropped
THUMB = "c_fill,g_auto,h_320,w_320/f_auto,q_auto"     # lists: a square


class PhotoError(Exception):
    """Why a photo was not stored. `status` is the HTTP answer of the dashboard; the message is its detail."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def photo_urls(public_id: Optional[str]) -> Dict[str, Optional[str]]:
    """Signed URLs of an item's photo for the card and for lists; both None without a photo or storage."""
    return {"photo_url": storage.signed_url(public_id, CARD), "photo_thumb": storage.signed_url(public_id, THUMB)}


def check_link(url: Optional[str]) -> str:
    link = (url or "").strip()
    if len(link) > LINK_MAX or not link.lower().startswith(("http://", "https://")) or any(c.isspace() for c in link):
        raise ValueError("bad url")
    return link


def check_file(content: bytes, content_type: Optional[str]) -> bytes:
    if not (content_type or "").startswith("image/"):
        raise PhotoError(415, "only images")
    if not content:
        raise PhotoError(422, "empty file")
    if len(content) > MAX_BYTES:
        raise PhotoError(413, "photo too large")
    return content


async def store(source: "bytes | str", filename: str = "item.jpg") -> str:
    """Upload a photo (bytes or a direct link to an image) → public_id. PhotoError when it could not be stored."""
    if not storage.is_configured():
        raise PhotoError(501, "photo storage is not configured")
    public_id = await storage.upload_private(source, FOLDER, filename)
    if public_id:
        return public_id
    if isinstance(source, str):            # Cloudinary fetches the link: a page instead of a picture lands here
        raise PhotoError(422, "no image at this link")
    raise PhotoError(502, "photo upload failed")


async def forget(public_id: Optional[str]) -> None:
    """Drop a photo no row points to any more. Best effort: a leftover asset is not worth an error."""
    if public_id:
        await storage.destroy_private(public_id)


async def attach(user_id: str, item_id: int, source: "bytes | str", filename: str = "item.jpg") -> Dict[str, Any]:
    """Put a photo on the owner's item, replacing the previous one. NotFound for another owner's item."""
    before = await asyncio.to_thread(repo.get_item, user_id, item_id)
    if not before:
        raise repo.NotFound("item")
    public_id = await store(source, filename)
    changed = await asyncio.to_thread(repo.update_item, user_id, item_id, {"photo_public_id": public_id})
    if not changed:                         # deleted in between: nothing should point to the new asset
        await forget(public_id)
        raise repo.NotFound("item")
    if before.get("photo_public_id") != public_id:
        await forget(before.get("photo_public_id"))
    return changed


async def detach(user_id: str, item_id: int) -> Dict[str, Any]:
    before = await asyncio.to_thread(repo.get_item, user_id, item_id)
    if not before:
        raise repo.NotFound("item")
    if not before.get("photo_public_id"):
        return before
    changed = await asyncio.to_thread(repo.update_item, user_id, item_id, {"photo_public_id": None})
    if not changed:
        raise repo.NotFound("item")
    await forget(before["photo_public_id"])
    return changed


async def create_with_photo(user_id: str, values: Dict[str, Any], content: bytes) -> Tuple[Dict[str, Any], bool]:
    """A new item from a photo (the Nexus bot). The item is kept even when storage fails: → (item, photo stored)."""
    try:
        public_id: Optional[str] = await store(content)
    except PhotoError as e:
        logger.warning("item photo not stored: %s", e)
        public_id = None
    try:
        created = await asyncio.to_thread(repo.create_item, user_id, {**values, "photo_public_id": public_id})
    except Exception:
        await forget(public_id)
        raise
    return created, public_id is not None


async def similar_to(user_id: str, item: Dict[str, Any]) -> list:
    """Things she already has or wants that look like the one in the photo; [] when the lookup fails."""
    try:
        return await asyncio.to_thread(repo.similar_items, user_id, item.get("name"), type=item.get("type"),
                                       color=item.get("color"))
    except Exception as e:                               # a warning only: the preview goes on without it
        logger.warning("similar items lookup failed: %s", type(e).__name__)
        return []


# ── what is in the photo: one vision call, the answer is checked by code ─────────────────────────────────

_TYPE_LIST = ", ".join(f"{code} ({label})" for code, label in ITEM_TYPES.items())

_DESCRIBE_SYSTEM = f"""Ты смотришь на фото вещи, которую Кай хочет добавить в своё ателье (гардероб и уход).
Опиши главную вещь на фото. Если вещей несколько, бери ту, что крупнее и в центре.
Не выдумывай: бренд пиши, только если он читается на бирке, логотипе или упаковке; материал — только если он очевиден.

Ответь ТОЛЬКО JSON без markdown:
{{"is_item": true, "type": "код", "name": "...", "brand": null, "color": "...", "material": null, "seasons": []}}

- type — один код из списка: {_TYPE_LIST}
- name — короткое название по-русски, 2–5 слов, с большой буквы: «Кожаная косуха», «Ботинки на шнуровке»
- color — один-два слова по-русски: «чёрный», «хаки», «бордовый»
- seasons — коды из winter, spring, summer, autumn, если сезон очевиден; иначе []
- если на фото нет вещи (чек, скриншот, человек без явной вещи, пейзаж) → {{"is_item": false}}

Если Кай подписала фото, учитывай подпись: в ней может быть название, бренд или что это за вещь."""


def _text(value: Any, limit: int) -> Optional[str]:
    text = " ".join(str(value or "").split())
    return text[:limit] or None


def parse_description(raw: str) -> Optional[Dict[str, Any]]:
    """The model's JSON → item fields the repo accepts, or None when there is no item in the photo."""
    try:
        data = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
    except (json.JSONDecodeError, AttributeError):
        return None
    if not isinstance(data, dict) or not data.get("is_item"):
        return None
    kind = data.get("type") if data.get("type") in ITEM_TYPES else "clothing"
    seasons = data.get("seasons") or []
    return {
        "type": kind,
        "name": _text(data.get("name"), 200) or ITEM_TYPES[kind].capitalize(),
        "brand": _text(data.get("brand"), 120),
        "color": _text(data.get("color"), 80),
        "material": _text(data.get("material"), 200),
        "seasons": [s for s in SEASONS if isinstance(seasons, list) and s in seasons],
        "trust": "ai_generated",
    }


async def describe(content: bytes, hint: str = "", media_type: str = "image/jpeg") -> Optional[Dict[str, Any]]:
    """What item is in the photo → fields for create_item, or None (no item, or the model did not answer)."""
    from core.claude_client import ask_claude_vision

    prompt = "Что за вещь на фото? Только JSON."
    if hint.strip():
        prompt += f"\nПодпись Кай к фото: {hint.strip()[:500]}"
    raw = await ask_claude_vision(prompt=prompt, image_b64=base64.b64encode(content).decode(), media_type=media_type,
                                  system=_DESCRIBE_SYSTEM, temperature=0)
    return parse_description(raw or "")
