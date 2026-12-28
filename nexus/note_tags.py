"""Теги заметки: один выбор для старого пути и для агента. Теги бота, а не слова из ответа модели, где есть из чего выбрать."""
from __future__ import annotations

import json
import logging
import re
from typing import List

from core.claude_client import ask_claude
from core.option_helper import strip_emoji

logger = logging.getLogger("nexus.notes")

THOUGHT = "🧠 Мысль"
TAGS_SYSTEM = """Выбери теги для заметки из предложенного списка существующих.
Если ни один не подходит — предложи новые (максимум 2).
Ответь ТОЛЬКО JSON без markdown:
{"selected": ["тег1"], "new": ["новый_тег"]}
- new: [] если все нужные теги есть в existing
- Новый тег — только по теме, прямо названной в тексте. Бессодержательный текст — selected: [], new: []"""

_WORD_RE = re.compile(r"(?<![\w])[^\W\d_]{3,}(?![\w])")
_IDEA_RE = re.compile(r"^\W*иде[яюи]\b", re.IGNORECASE)


def _has_content(text: str) -> bool:
    """Есть ли о чём судить: хотя бы два слова из букв. Иначе новый тег был бы выдумкой (#365)."""
    return len(_WORD_RE.findall(text or "")) >= 2


def _key(tag: str) -> str:
    return strip_emoji(tag or "").strip().casefold()


async def pick_tags(text: str, existing: List[str]) -> List[str]:
    """Всегда хотя бы один тег. Названное словом «идея» получает этот тег от кода; модель недоступна — заметка всё равно
    с тегом."""
    known = {_key(t): t for t in existing}
    said = [known["идея"]] if "идея" in known and _IDEA_RE.match(text or "") else []
    selected, new = [], []
    try:
        raw = await ask_claude(f"Заметка: {text}\nСуществующие теги: {existing}", system=TAGS_SYSTEM, max_tokens=100,
                               role="parse", temperature=0)
        data = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
        selected = [t for t in data.get("selected") or [] if isinstance(t, str)]
        new = [t for t in data.get("new") or [] if isinstance(t, str)] if _has_content(text) else []
    except Exception as e:  # noqa: BLE001 — a note is written whatever the model says
        logger.warning("note tags not picked: %s", type(e).__name__)
    out, seen = [], set()
    for tag in said + selected + new:
        if _key(tag) and _key(tag) not in seen:
            seen.add(_key(tag))
            out.append(known.get(_key(tag), tag))       # «Идея» of the model is «💡 Идея» of hers, not a second tag
    return out or [THOUGHT]
