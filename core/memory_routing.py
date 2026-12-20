"""core/memory_routing.py — «Запомни …»: чей это факт (я / известный человек / тёзки / неизвестный / Разное).

Чистая логика маршрута без записи; запись делает core/memory.py. LLM здесь нет: имя человека даёт парсер (`связь`),
«про себя» определяется по лицу текста (я/мне/у меня/глагол 1 л.), «мы/у нас» — Разное (это не про Кай одну).
  keep    — путь как раньше (бюджет, фигуранты, категория «Коты», один известный человек из «Людей»);
  person  — названный в другой категории человек → его карточка; cat — названный кот → он;
  self    — факт про Кай → карточка «Я», категория из SELF_CATEGORIES: первое лицо (`sure_self`) или безличный факт
            темы, которая бывает только о ней (`only_mine`; тогда `assumed` — под ответом кнопка «Отменить»);
  who     — «он/она/они» или имя без карточки, либо тема бывает и про людей: «Это про тебя?»;
  choose  — несколько человек с таким именем → кнопки (подпись «Имя — друг, пояснение»);
  ask     — имени нет в карточках → «Не знаю X. Создать карточку?» [Да/Нет];
  misc    — «Разное» (person_id пуст), сказали «мы/у нас».
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from core.memory_subjects import (
    CATS_CATEGORY, FALLBACK_CATEGORY, SELF_CATEGORIES, SYSTEM_CATEGORIES, SYSTEM_KEY_PREFIXES,
    keyword_category,
)
from core.memory_subjects import _O1, _S1, _verb1       # лицо текста: тот же детектор, что в атрибуции по цитате
from core.memory_taxonomy import self_topic
from core.name_mentions import first_names, words
from core.people import RELATIONS, person_label

PEOPLE_CATEGORY = "👥 Люди"
_WE = re.compile(r"\b(?:мы|нас|нам|нами|наш[аеиу]?|наши[хм]?|у нас)\b", re.I)
_SELF_WORDS = {"я", "меня", "мне", "мной", "себя", "себе", "кай", "я сама"}
_ASK_KIND = "mem_route"
_THIRD = re.compile(r"\b(?:он|она|они|его|е[её]|их|ему|ей|им|ими|н[её]м|него|не[её]|них|нему|ней|ним|ними)\b", re.I)
_ONLY_MINE = {"food", "health", "adhd", "home", "interests", "money", "about"}   # темы, которые бывают только о Кай


def first_person(text: str) -> bool:
    t = text or ""
    return bool(_S1.search(t) or _O1.search(t) or _verb1(t))


def sure_self(text: str, link: str = "") -> bool:
    """«Я» only when code is sure (#420): the first person, or the parser named the owner. Otherwise she is asked."""
    return first_person(text) or (link or "").strip().lower() in _SELF_WORDS


def only_mine(text: str, category: str, link: str = "", section: str = "") -> bool:
    """A nameless fact written on the owner without asking: nobody is hinted at and its topic is only ever about her."""
    from core.obraz_memory import is_appearance
    if category == PEOPLE_CATEGORY or _THIRD.search(text or "") or is_appearance(text or "", category):
        return False                                   # a nameless look («рыжие волосы») may be about a client
    if any(first_names(w) for w in words(f"{text} {link}") if w.lower() not in _SELF_WORDS):
        return False
    return self_topic(text, category, section) in _ONLY_MINE


def _choose(found) -> Dict[str, Any]:
    return {"to": "choose", "candidates": [
        {"id": p["id"], "label": person_label(p["name"], p.get("relation"), p.get("about"))} for p in found]}


def _named(link: str, text: str, user_id: str) -> Dict[str, Any]:
    """A name outside the «Люди» category: one person → them, namesakes → ask, one cat → it, else nobody."""
    try:
        from core.repos import pg_cats_repo, pg_people_repo as prepo
        found, _ = prepo.resolve_mention(user_id, link, text)
        if len(found) == 1:
            return {"to": "person", "person_id": found[0]["id"]}
        if found:
            return _choose(found)
        cats = pg_cats_repo.resolve_cat(user_id, [link])
    except Exception:  # noqa: BLE001 — no lookup, no guess
        return {}
    return {"to": "cat", "cat_id": cats[0]["id"]} if len(cats) == 1 else {}


def self_category(category: str, fact: str, cat_names: List[str] = None) -> str:
    """Категория факта «Я»: своя из SELF_CATEGORIES остаётся (🦋 СДВГ читает /adhd), чужая (💡 Инсайт, 👥 Люди) — по словам или 🗂 Прочее."""
    if category in SELF_CATEGORIES and category != "❓ Проверить автора":
        return category
    return keyword_category(fact, cat_names or []) or FALLBACK_CATEGORY


def route_subject(text: str, category: str, link: str, key: str, user_id: str,
                  section: str = "") -> Dict[str, Any]:
    """→ {"to": keep|self|choose|ask|misc, ...}. Читает только people (resolve), ничего не пишет."""
    if category in SYSTEM_CATEGORIES or (key or "").startswith(SYSTEM_KEY_PREFIXES) or category == CATS_CATEGORY:
        return {"to": "keep"}
    if _WE.search(text or ""):
        return {"to": "misc"}
    link = (link or "").strip()
    if category == PEOPLE_CATEGORY and link:
        if link.lower() in _SELF_WORDS:
            return {"to": "self"}
        from core.repos import pg_people_repo as prepo
        found, offered = prepo.resolve_mention(user_id, link, text)
        if len(found) == 1:
            return {"to": "keep"}                                  # один человек — привязка как раньше (_single_person)
        if found or offered:
            return _choose(found or offered)
        return {"to": "ask", "name": link}
    named = bool(link) and link.lower() not in _SELF_WORDS
    if named and not first_person(text):
        found = _named(link, text, user_id)
        if found:
            return found
    if sure_self(text, link):
        return {"to": "self"}
    if only_mine(text, category, link, section):
        return {"to": "self", "assumed": True}
    return {"to": "who"}


def ask_payload(kind: str, route: Dict[str, Any], fact: str, category: str, key: str, link: str, scope: str) -> Dict[str, Any]:
    """Состояние диалога «кого ты имела в виду / создать карточку»: кладётся в pending_kv (бот) или возвращается клиенту (Mini App)."""
    return {"kind": kind, "fact": fact, "category": category, "key": key, "link": link, "scope": scope,
            "candidates": route.get("candidates") or [], "name": route.get("name") or ""}


def clean_relation(rel: str):
    return rel if rel in RELATIONS else None
