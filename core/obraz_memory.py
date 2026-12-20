"""core/obraz_memory.py — «🪞 Внешность» о Кай живёт в ателье, а не в общей Памяти (ADR-0055, #352).

У факта один дом: вещи, профиль стиля и мерки — таблицы `obraz_*` (ADR-0045). Факт о внешности владелицы, который пришёл из
бота или из формы Mini App, добавляется строкой в раздел профиля стиля и в Память не пишется.

Что считается внешностью (`is_appearance`, только код): категория «🪞 Внешность»; или «мягкая» категория разбора (Инсайт,
Предпочтения, Прочее — парсер бота «🪞 Внешность» не выдаёт) вместе со словами тела из `memory_subjects.keyword_category`
(тату, волосы, обхват, рост…) или словами одежды и ношения ниже. Здоровье, работа, быт и прочие категории не трогаются.

Раздел выбирает код, без LLM:
  цветотип                          → color_type («Цветотип»);
  тату, волосы, пирсинг, шрамы       → figure («Фигура»);
  одежда, обувь, украшения, ношение → wear_rules («Правила ношения»);
  цвета и оттенки                   → palette («Палитра»);
  остальное (рост, обхваты, тело)   → figure.

Только запись строки через репозиторий ателье (`extend_profile_section`): существующий текст и строки раздела не трогаются,
повтор той же строки не дублируется. Не вышло записать — вызывающий кладёт факт в Память как раньше: ввод не теряется.
"""
from __future__ import annotations

import re
from typing import Any, Dict

from core.memory_subjects import keyword_category
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import PROFILE_LABELS

APPEARANCE_CATEGORY = "🪞 Внешность"
# categories of the bot parser that say little about a fact: appearance words decide there
_SOFT = ("💡 Инсайт", "🛒 Предпочтения", "🗂 Прочее")

_COLOR_TYPE = re.compile(r"цветотип", re.I)
_WEAR = re.compile(
    r"\b(?:нош|носи|носит|надева|наден|одежд|обув|стил[ьяеи]|фасон|крой|вырез|рукав|юбк|брюк|штан|джинс|карго|куртк|пальто|"
    r"бомбер|косух|плащ|худи|свитер|водолазк|рубашк|футболк|топ\b|майк|боди\b|корсет|платье|колготк|чулк|носк|ботин|ботфорт|"
    r"сапог|кроссов|кед|туфл|сандал|перчат|сумк|ремен|ремн|аксессуар|украшен|кольц|колец|цепоч|цепь|браслет|чокер|серьг|"
    r"кулон|подвеск|бель[ёея]|бюстгальтер|лифчик)", re.I)
_COLOR = re.compile(r"\b(?:цвет|оттен|палитр)", re.I)
_BODY = re.compile(r"\b(?:тату|татуир|волос|причёск|прическ|стрижк|пирсинг|шрам|родинк|веснушк)", re.I)


def is_appearance(fact: str, category: str) -> bool:
    if category == APPEARANCE_CATEGORY:
        return True
    if category not in _SOFT:
        return False
    return keyword_category(fact or "") == APPEARANCE_CATEGORY or bool(_WEAR.search(fact or ""))


def section_for(fact: str) -> str:
    t = fact or ""
    if _COLOR_TYPE.search(t):
        return "color_type"
    if _BODY.search(t):
        return "figure"
    if _WEAR.search(t):
        return "wear_rules"
    if _COLOR.search(t):
        return "palette"
    return "figure"


def store_appearance(user_id: str, fact: str) -> Dict[str, Any]:
    """Строка в раздел профиля стиля. → {section, label}. Ошибка репозитория (раздел полон и т. п.) идёт наружу."""
    section = section_for(fact)
    repo.extend_profile_section(user_id, section, entries=[fact], trust="stated")
    return {"section": section, "label": PROFILE_LABELS[section]}
