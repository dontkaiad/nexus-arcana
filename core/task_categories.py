"""core/task_categories.py — сырой ввод категории задачи → каноническая из справочника (бот и reply-правка)."""
from __future__ import annotations

from typing import Optional


def resolve_task_category(raw: str) -> "tuple[Optional[str], list[str]]":
    """Матчит сырой ввод пользователя ("работа", "коты" ...) на канонический
    список категорий задач (`core.classifier._TASK_CATS`).

    Возвращает (matched_category, similar_suggestions).
    matched_category is None когда точного/подстрочного совпадения нет —
    вызывающий код НЕ должен писать raw в Notion в этом случае (см.
    match_select() правило в NEXUS_CAPABILITIES.md: "НЕ пишет в Notion без
    совпадения"), а должен показать похожие варианты и переспросить.
    """
    import difflib
    from core.classifier import _TASK_CATS

    raw_clean = (raw or "").strip()
    if not raw_clean:
        return None, []

    raw_low = raw_clean.lower()

    # 1) точное совпадение (с эмодзи или без)
    for tc in _TASK_CATS:
        if raw_low == tc.lower() or raw_low == tc.split(" ", 1)[-1].lower():
            return tc, []

    # 2) подстрочное совпадение в любую сторону
    for tc in _TASK_CATS:
        tc_word = tc.split(" ", 1)[-1].lower()
        if raw_low in tc_word or tc_word in raw_low:
            return tc, []

    # 3) не нашли — предлагаем похожие через fuzzy-матчинг
    words = {tc.split(" ", 1)[-1].lower(): tc for tc in _TASK_CATS}
    close = difflib.get_close_matches(raw_low, words.keys(), n=3, cutoff=0.5)
    suggestions = [words[w] for w in close]
    return None, suggestions
