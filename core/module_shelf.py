"""A list another app owns, shown in Nexus and never copied: read live; from a silent app the last answer with its time.

The Atelier's things (core/atelier) and the cats' supplies (core/cats_gate) stand on such shelves (#677).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Type

from core.data_paths import data_db_path

logger = logging.getLogger("core.module_shelf")


def store(name: str, value: Dict[str, Any]) -> None:
    try:
        with open(data_db_path(name), "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False)
    except OSError as e:
        logger.warning("module answer not stored: %s", type(e).__name__)


def stored(name: str) -> Optional[Dict[str, Any]]:
    try:
        with open(data_db_path(name), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def shelf(kept_in: str, user_id: str, url: str, read: Callable[[], List[Dict[str, Any]]],
          silent: Type[Exception], *, keep: bool = True) -> Dict[str, Any]:
    """{available, url, items, generated_at}. `read` raising `silent`: the last items of this user with `available:
    False`; `generated_at: None` if nothing was ever read."""
    try:
        items = read()
    except silent:
        last = stored(kept_in) or {}
        same = last.get("user_id") == user_id
        return {"available": False, "url": url, "items": last["items"] if same else [],
                "generated_at": last["generated_at"] if same else None}
    kept = {"items": items, "generated_at": datetime.now(timezone.utc).isoformat()}
    if keep:
        store(kept_in, {"user_id": user_id, **kept})
    return {"available": True, "url": url, **kept}
