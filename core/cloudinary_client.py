"""core/cloudinary_client.py — общий клиент для signed-upload в Cloudinary.

Используется и в miniapp (фото расклада), и в боте (фото клиента).
Конфиг берётся из env в одном из двух форматов:
- `CLOUDINARY_URL=cloudinary://<api_key>:<api_secret>@<cloud_name>` (приоритет);
- три отдельных ключа: `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`,
  `CLOUDINARY_API_SECRET` (Cloudinary-стандарт).
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import time
from typing import Optional

import httpx

logger = logging.getLogger("core.cloudinary")

DEFAULT_FOLDER = "arcana-misc"

_log_once_state: dict[str, bool] = {"logged": False}


def _config() -> Optional[tuple[str, str, str]]:
    """→ (cloud_name, api_key, api_secret) или None.

    Один раз за процесс логирует источник конфига (без значений).
    """
    cu = os.environ.get("CLOUDINARY_URL", "").strip()
    if cu.startswith("cloudinary://"):
        try:
            rest = cu[len("cloudinary://"):]
            creds, cloud_name = rest.split("@", 1)
            api_key, api_secret = creds.split(":", 1)
            if cloud_name and api_key and api_secret:
                if not _log_once_state["logged"]:
                    logger.info("cloudinary configured via CLOUDINARY_URL")
                    _log_once_state["logged"] = True
                return cloud_name, api_key, api_secret
        except ValueError:
            logger.warning("CLOUDINARY_URL parse failed")

    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
    api_key = os.environ.get("CLOUDINARY_API_KEY", "").strip()
    api_secret = os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    if cloud_name and api_key and api_secret:
        if not _log_once_state["logged"]:
            logger.info("cloudinary configured via separate keys")
            _log_once_state["logged"] = True
        return cloud_name, api_key, api_secret

    if not _log_once_state["logged"]:
        logger.info("cloudinary not configured")
        _log_once_state["logged"] = True
    return None


async def cloudinary_upload(
    file_bytes: bytes,
    filename: str = "upload.jpg",
    folder: str = DEFAULT_FOLDER,
) -> Optional[str]:
    """Загрузка байтов в Cloudinary. Возвращает secure_url или None.

    Возвращает None если конфиг не задан или Cloudinary вернул ошибку —
    вызывающий код сам решает, что делать.
    """
    cfg = _config()
    if not cfg:
        return None
    cloud_name, api_key, api_secret = cfg

    timestamp = str(int(time.time()))
    params = {"folder": folder, "timestamp": timestamp}
    to_sign = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    signature = hashlib.sha1((to_sign + api_secret).encode()).hexdigest()

    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload"
    data = {
        "api_key": api_key,
        "timestamp": timestamp,
        "folder": folder,
        "signature": signature,
    }
    files = {"file": (filename, file_bytes)}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, data=data, files=files)
            if r.status_code >= 300:
                logger.warning("cloudinary upload %s: %s", r.status_code, r.text[:200])
                return None
            return r.json().get("secure_url")
    except Exception as e:
        logger.warning("cloudinary upload exception: %s", e)
        return None


# ── private assets: uploaded as `authenticated`, served only by a signed URL ─────────────────────────────

PRIVATE_TYPE = "authenticated"


def is_configured() -> bool:
    return _config() is not None


def _api_signature(params: dict, api_secret: str) -> str:
    """Signature of an Upload API call: the sorted `key=value` pairs joined by `&`, then the secret, SHA-1."""
    to_sign = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    return hashlib.sha1((to_sign + api_secret).encode()).hexdigest()


async def upload_private(source: "bytes | str", folder: str, filename: str = "upload.jpg") -> Optional[str]:
    """Upload a private image and return its public_id, or None (no config, or Cloudinary refused it).

    `source` is the file's bytes or an http(s) link: Cloudinary fetches the link itself, this process never
    opens it. The asset is `authenticated`, so the plain delivery URL does not open it; see `signed_url`.
    """
    cfg = _config()
    if not cfg:
        return None
    cloud_name, api_key, api_secret = cfg
    params = {"folder": folder, "timestamp": str(int(time.time())), "type": PRIVATE_TYPE}
    data = {**params, "api_key": api_key, "signature": _api_signature(params, api_secret)}
    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            if isinstance(source, str):
                r = await client.post(url, data={**data, "file": source})
            else:
                r = await client.post(url, data=data, files={"file": (filename, source)})
        if r.status_code >= 300:
            logger.warning("cloudinary private upload %s", r.status_code)
            return None
        return r.json().get("public_id") or None
    except Exception as e:
        logger.warning("cloudinary private upload exception: %s", type(e).__name__)
        return None


def signed_url(public_id: Optional[str], transformation: str = "") -> Optional[str]:
    """Delivery URL of a private image with a signature over (transformation, public_id); None without config.

    Only the server knows the secret, so only the transformations it signs can be opened.
    """
    cfg = _config() if public_id else None
    if not cfg:
        return None
    cloud_name, _, api_secret = cfg
    path = "/".join(part for part in (transformation, public_id) if part)
    digest = hashlib.sha1((path + api_secret).encode()).digest()
    signature = base64.urlsafe_b64encode(digest).decode()[:8]
    return f"https://res.cloudinary.com/{cloud_name}/image/{PRIVATE_TYPE}/s--{signature}--/{path}"


async def destroy_private(public_id: Optional[str]) -> bool:
    """Delete a private image. Best effort: a failure is logged and leaves an orphan, never breaks the caller."""
    cfg = _config() if public_id else None
    if not cfg:
        return False
    cloud_name, api_key, api_secret = cfg
    params = {"invalidate": "true", "public_id": public_id, "timestamp": str(int(time.time())), "type": PRIVATE_TYPE}
    data = {**params, "api_key": api_key, "signature": _api_signature(params, api_secret)}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"https://api.cloudinary.com/v1_1/{cloud_name}/image/destroy", data=data)
        return r.status_code < 300 and r.json().get("result") == "ok"
    except Exception as e:
        logger.warning("cloudinary destroy exception: %s", type(e).__name__)
        return False
