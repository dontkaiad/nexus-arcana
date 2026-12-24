"""core/task_categories.py — сырой ввод категории задачи → каноническая из справочника (бот и reply-правка)."""
from __future__ import annotations

from typing import Optional

from core import categories


def resolve_task_category(raw: str) -> "tuple[Optional[str], list[str]]":
    """Матчит сырой ввод пользователя ("работа", "коты" ...) на канонический
    список категорий задач (`core.categories`).

    Возвращает (matched_category, similar_suggestions).
    matched_category is None когда точного/подстрочного совпадения нет —
    вызывающий код НЕ должен писать raw в Notion в этом случае (см.
    match_select() правило в NEXUS_CAPABILITIES.md: "НЕ пишет в Notion без
    совпадения"), а должен показать похожие варианты и переспросить.
    """
    import difflib

    raw_clean = (raw or "").strip()
    if not raw_clean:
        return None, []
    names = categories.task_names()

    # 1) точное совпадение: нынешнее или прежнее название, с эмодзи или без, ё = е
    found = categories.find(raw_clean)
    if found and categories.TASKS in found.domains:
        return found.name, []

    # 2) подстрочное совпадение в любую сторону
    low = categories.fold(raw_clean)
    for name in names:
        word = categories.fold(name)
        if low and (low in word or word in low):
            return name, []

    # 3) не нашли — предлагаем похожие через fuzzy-матчинг
    words = {categories.fold(n): n for n in names}
    close = difflib.get_close_matches(low, words.keys(), n=3, cutoff=0.5)
    return None, [words[w] for w in close]
