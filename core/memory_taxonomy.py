"""core/memory_taxonomy.py — which section of Memory a fact goes to (ADR-0058 §3 and §9). Pure: no database, no model.

The topics and sections themselves are rows (`core/repos/pg_memory_taxonomy_repo.py`). Here: what code can tell for sure
(allergy, «не ест», «любит»), then the section the parser model named in the same request, then a fallback by the old
category. An unknown section becomes «общее» of its topic."""
from __future__ import annotations

import re
from typing import Iterable, Mapping, Optional

from core.memory_subjects import _PSYCH, _RULES, keyword_category
from core.query_parse import DISLIKES, IMPORTANT, LIKES, fact_type_from_text, signals, tokens

SELF, PERSON, CAT = "self", "person", "cat"

_ALLERGY = re.compile(r"аллерг|непереносим", re.I)
_EATS = re.compile(r"\b(?:ем|ест|ешь|едим|пью|пь[её]т|кушает|кушаю)\b", re.I)
_NOT_EATS = re.compile(r"\bне\s+(?:\w+\s+){0,2}?(?:ем|ест|пью|пь[её]т|кушает|кушаю)\b", re.I)
_FOOD = re.compile(
    r"\bед[аыуе]\b|кофе|\bчай\b|мяс|рыб[аыуе]|суши|пицц|\bсыр|молок|молоч|сладк|шоколад|фрукт|овощ|\bсуп|салат|напит|"
    r"алкогол|\bвино\b|пиво|веган|вегетар|блюд|\bкорм|курицу|орех|мёд|\bмед\b|сахар|глютен|лактоз", re.I)
_FEARS = re.compile(r"\bбо(?:ится|юсь|ятся)\b", re.I)
_HEALTH = re.compile("|".join([dict(_RULES)["🏥 Здоровье"], _PSYCH.pattern]), re.I)

# A rule for whoever talks or works with the owner (#638): an agent reads the «Общение» topic before answering and never
# looks into «Работа». That topic goes to every agent unasked, so a fact counts only when it OPENS as an instruction to the
# listener: a story about another person, a quote or a habit of hers must stay where it was.
_OPEN = r"^\W*(?:пожалуйста,?\s+)?"
_NEG = r"(?:(?:никогда\s+)?не\s+(?:(?:надо|нужно)\s+)?|никогда\s+)"
_ORDERS = (r"(?:отвечай|отвлекай|спрашивай|зови|обращайся|перебивай|торопи|беспокой|д[её]ргай|чини|сливай|называй|хвали|"
           r"пиши|говори|предлагай|присылай|объясняй)(?:те)?")
_QUIET = r"(?:отвлекать|беспокоить|д[её]ргать|перебивать|торопить)"           # negated, they need no «меня»
_SAYING = r"(?:спрашивать|обращаться|звать|писать|присылать|предлагать|объяснять|отвечать|называть|хвалить|говорить)"
_RULE = (
    re.compile(_OPEN + r"(?:как\s+(?:(?:надо|нужно)\s+)?)?(?:общаться|говорить|разговаривать|работать|переписываться|"
                       r"обращаться)\s+(?:со мной|ко мне)\b", re.I),
    re.compile(_OPEN + r"(?:как\s+)?со мной в работе\b", re.I),
    re.compile(_OPEN + r"как\s+(?:со мной|ко мне)\s+(?:(?:надо|нужно)\s+)?(?:общаться|говорить|разговаривать|работать|"
                       r"переписываться|обращаться)\b", re.I),
    re.compile(_OPEN + rf"(?:{_NEG})?{_ORDERS}(?!\w)", re.I),
    re.compile(_OPEN + rf"{_NEG}(?:меня\s+)?{_QUIET}\b", re.I),
    re.compile(_OPEN + rf"(?:{_NEG})?(?:{_SAYING}|{_QUIET})\s+(?:меня|мне)\b", re.I),
    re.compile(_OPEN + rf"{_NEG}(?:меня|мне)\s+(?:{_SAYING}|{_QUIET})\b", re.I),
    re.compile(_OPEN + r"(?:агент(?:ы|ам)?\s+(?:не\s+)?(?:должн\w*|нужно|надо)|для агентов)\b", re.I),
    re.compile(r"\b(?:чини|сливай)(?:те)?\b[^.!?]{0,20}\bсам(?:а|и|остоятельно)?\b", re.I),
    re.compile(_OPEN + r"(?:найденн\w+\s+)?(?:баг|ошибк)\w*\b[^.!?]{0,60}\bчинить\b[^.!?]{0,30}\bсам", re.I),
)
_PROHIBITION = re.compile(_OPEN + r"(?:(?:меня|мне)\s+)?(?:никогда\s+)?не\s", re.I)
# somebody else's words are not her rule
_REPORTED = re.compile(r"\b(?:просил|сказал|говорил|велел|пишет|написал)(?:а|и)?\b[^.!?:]{0,30}:", re.I)


def behaviour_rule(fact: str) -> str:
    """The section of «Общение» for a rule about how to treat the owner; empty — it is not one."""
    if _REPORTED.search(fact) or not any(p.search(fact) for p in _RULE):
        return ""
    return "communication.never" if _PROHIBITION.search(fact) else "communication.work_with"


_CATS_GENERAL = "cats_general.general"
_PERSON_KEY = re.compile(r"^person_\d+_([a-z]+)_[0-9a-f]{8}$")
_CAT_KEY = re.compile(r"^cat_\d+_([a-z]+)_[0-9a-f]{8}$")
_CAT_TOPIC = {"profile": "cat_profile", "care": "cat_care", "health": "cat_health", "relations": "cat_relations"}
# the old category → the topic it names; the categories that name no topic are not here
_CATEGORY_TOPIC = {"🏥 Здоровье": "health", "🦋 СДВГ": "adhd", "💼 Работа": "work", "🏠 Быт": "home",
                   "💞 Отношения": "relationships", "🎮 Хобби": "interests", "🔮 Практика": "practice",
                   "🪞 Внешность": "appearance"}


def _by_code(kind: str, fact: str) -> str:
    """The sections code is sure about; empty — the model or the fallback decides."""
    allergy = bool(_ALLERGY.search(fact))
    refuses = bool(_NOT_EATS.search(fact))
    said = fact_type_from_text(fact)
    food = bool(_FOOD.search(fact) or _EATS.search(fact))
    if kind == SELF:
        if allergy:
            return "food.allergies" if food else "health.allergies"
        if behaviour_rule(fact):
            return behaviour_rule(fact)
        if refuses:
            return "food.dislikes"
        if food and said in (LIKES, DISLIKES):
            return f"food.{said}"
        return ""
    if kind == PERSON:
        if allergy or refuses:
            return "person.food"
        if _HEALTH.search(fact):
            return "person.health"
        return f"person.{said}" if said in (LIKES, DISLIKES) else ""
    if allergy:
        return "cat_health.allergies"
    if refuses:
        return "cat_care.food_dislikes"
    if food and signals(tokens(fact))[2]:
        return "cat_care.food_likes"
    return ""


def _fallback(kind: str, fact: str, category: str, cat_block: Optional[str]) -> str:
    said = fact_type_from_text(fact)
    if kind == PERSON:
        return "person.important" if said == IMPORTANT else "person.general"
    if kind == CAT:
        topic = _CAT_TOPIC.get(cat_block or "")
        if topic in (None, "cat_profile"):
            if _FEARS.search(fact):
                return "cat_profile.dislikes"
            if said in (LIKES, DISLIKES):
                return f"cat_profile.{said}"
        return f"{topic or 'cat_profile'}.general"
    if category == "🔄 Паттерн":
        return "about.character"
    if category == "💡 Инсайт" and not keyword_category(fact):
        return "about.insights"
    topic = _CATEGORY_TOPIC.get(category) or _CATEGORY_TOPIC.get(keyword_category(fact) or "")
    if not topic:
        topic = "food" if _FOOD.search(fact) else "interests" if said in (LIKES, DISLIKES) else "about"
    if topic in ("work", "interests") and said in (LIKES, DISLIKES):
        return f"{topic}.{said}"
    return f"{topic}.general"


def self_topic(fact: str, category: str, proposed: str = "") -> str:
    """The topic a fact would get if it is the owner's: what code is sure of, then the parser, then the category."""
    code = _by_code(SELF, fact or "") or (proposed or "").strip().lower() or _fallback(SELF, fact or "", category, None)
    return code.split(".", 1)[0]


def choose(kind: Optional[str], fact: str, known: Iterable[str], *, category: str = "", cat_block: Optional[str] = None,
           proposed: str = "") -> str:
    """«тема.раздел» for a fact of a subject of this kind; empty when the subject is unknown.
    `known` — the codes of the sections open to this kind; `proposed` — what the parser model said."""
    known = set(known)
    if not kind or not known:
        return ""
    if kind == SELF and category == "🐾 Коты" and _CATS_GENERAL in known:    # «про котов вообще»: the cats domain
        return _CATS_GENERAL
    sure = _by_code(kind, fact or "")
    if sure in known:
        return sure
    proposed = (proposed or "").strip().lower()
    if proposed in known:
        return proposed
    topic = proposed.split(".", 1)[0]
    if f"{topic}.general" in known:                                   # a section that does not exist → «общее» of its topic
        return f"{topic}.general"
    out = _fallback(kind, fact or "", category, cat_block)
    return out if out in known else ""


# ── the parser prompt ────────────────────────────────────────────────────────

_WHO = ((SELF, "Про саму Кай"), (PERSON, "Про другого человека"), (CAT, "Про кота"))


def prompt_block(sections: Mapping[str, object]) -> str:
    """The sections for the SAME parse request (no extra call). `sections` — {code: Section}."""
    if not sections:
        return ""
    lines = ["\n\nРАЗДЕЛ ПАМЯТИ. Добавь в JSON ключ \"раздел\" — код раздела, куда положить факт. "
             "Не уверена — <тема>.general. Чувства Кай к человеку — relationships.feelings, связь = имя этого человека."]
    for kind, title in _WHO:
        topics: dict = {}
        for code, s in sections.items():
            if s.subject == kind and not code.endswith(".general"):
                topics.setdefault((s.topic, s.topic_name), []).append(f"{code} ({s.name})")
        lines.append(f"{title}:")
        lines += [f"  {name}: {', '.join(codes)}" for (_, name), codes in topics.items()]
    lines.append("  Внешность Кай: appearance.general")
    return "\n".join(lines)


def open_to(sections: Mapping[str, object], kind: Optional[str]) -> list:
    return [code for code, s in sections.items() if s.subject == kind]
