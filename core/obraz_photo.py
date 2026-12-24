"""core/obraz_photo.py — photos of Atelier items: the one way in for the dashboard and the Nexus bot.

A photo is a private Cloudinary asset (`authenticated`); the item keeps only its `photo_public_id`. The dashboard
gets URLs signed here for two fixed sizes, so neither the plain delivery URL nor any other size opens the asset.
Storage calls go through core.cloudinary_client; rows change only through core.repos.pg_obraz_repo.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional, Tuple

from core import cloudinary_client as storage
from core.repos import pg_obraz_repo as repo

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
