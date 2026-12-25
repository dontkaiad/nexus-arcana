"""Nexus's own word rules: what counts as the owner's appearance and which profile section it goes to (ADR-0055, #352).
Code only, no LLM. The write itself goes through core.atelier.gateway().

Appearance is the category «🪞 Внешность», or a «soft» category of the parser with words of the body or of clothes.
Sections: цветотип → color_type; тату, волосы, пирсинг, шрамы → figure; одежда, обувь, ношение → wear_rules;
цвета и оттенки → palette; the rest → figure.
"""
from __future__ import annotations

import re

from core.memory_subjects import keyword_category

APPEARANCE_CATEGORY = "🪞 Внешность"
UNKNOWN_OUTCOME = "⚠️ Ателье не ответило, не знаю, записалось ли. Пришли то же самое ещё раз чуть позже: повтор не задвоится."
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


def asked_about(question: str) -> bool:
    """Does a question ask about the owner's appearance (her body, hair, clothes, colours)."""
    q = question or ""
    return (keyword_category(q) == APPEARANCE_CATEGORY or "внешност" in q.lower()
            or any(rx.search(q) for rx in (_COLOR_TYPE, _BODY, _WEAR, _COLOR)))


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
