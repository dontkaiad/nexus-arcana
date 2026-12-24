"""What is in the photo the bot got: one vision call, the answer checked by code. It stays in Nexus: the Atelier calls
no model and receives ready fields (ADR-0064, point 5)."""
from __future__ import annotations

import base64
import json
from typing import Any, Dict, Optional

from core.atelier.vocab import ITEM_TYPES, SEASONS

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
