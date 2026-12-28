"""core/manner.py — how Nexus and Arcana talk in the chat (#658). The same twins as in the Mini App: `twins/lines.js` there.

The lines are written by hand and chosen by code; no model is called. The manner is not in any prompt: with it the model mixed
up whose fact it was telling (#647), so an answer from memory stays plain, and so do a record, a date, a sum and a reminder.
"""
from __future__ import annotations

import random
import re
from typing import Dict, Tuple

LINES: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "nexus": {
        "hello": ("О, пришла!", "Привет! Солнце на месте, я проверил.", "Привет. Ну что, с чего начнём?", "Тут я, тут."),
        "night": ("Спи. Узелки до утра подержу.", "Давай, до завтра. Сестра подежурит.", "Иди ложись, я тоже."),
        "bye": ("Давай, пока!", "Беги. Я тут.", "До скорого!"),
        "thanks": ("Да ладно, чего там.", "Обращайся.", "Мне не трудно. Почти."),
        "praise": ("Я такой. Сестре только передай.", "Ха, запомню! Узелок завяжу.", "Ещё раз, я не расслышал."),
        "laugh": ("Вот и я говорю!", "Ха!", "Сестра бы глаза закатила."),
        "lost": ("Не понял, куда это. Слова сохранил, лежат в «Не разобрано».",),
        "task": ("Завязал.", "Узелок готов.", "Ага, держу."),
        "note": ("Записал, а то забуду.", "О, хорошая мысль.", "Лежит, не потеряю."),
        "list": ("Вписал.", "И мне вкусного.", "Есть, в списке."),
        "fact": ("Запомнил.", "Буду знать.", "Ага, учту."),
    },
    "arcana": {
        "hello": ("Здравствуй.", "Я тебя ждала.", "О, это ты. Заходи."),
        "night": ("Спи спокойно. Я посторожу.", "Доброй ночи.", "Ложись. Подождёт до завтра."),
        "bye": ("До встречи.", "Иди. Я тут.", "Возвращайся."),
        "thanks": ("Не за что.", "Мне нетрудно.", "Всегда."),
        "praise": ("Я знаю. Но приятно.", "Брату не говори, расстроится.", "Спасибо. Тихо порадуюсь."),
        "laugh": ("Смешно. Правда.", "Это почти улыбка, если что.", "Брат бы ещё громче."),
    },
}

_WORDS = {
    "night": r"доброй ночи|спокойной ночи",
    "bye": r"пока",
    "thanks": r"спасибо\w*|спс|благодарю",
    "praise": r"молодец|умница",
    "laugh": r"а?(?:ха){2,}х?|(?:ах){2,}а?|хе(?:хе)+|лол|ору",
    "hello": r"привет\w*|здравствуй\w*|хай|доброе утро|добрый (?:день|вечер)|ку",
    "nod": r"ок|окей|ясно|понятно|ага",
}
_FILLER = r"ну|и|а|вот|да|это|же|тебе|большое|огромное|ты|класс|супер|день|денёк|денек|дела|конечно|жесть|ужас"
_ANY = "|".join(_WORDS.values())
_ONLY = re.compile(rf"^\W*(?:(?:{_ANY}|{_FILLER})(?![а-яё])\W*)+$", re.I)
_KINDS = {kind: re.compile(rf"(?<![а-яё])(?:{words})(?![а-яё])", re.I) for kind, words in _WORDS.items()}


def small_talk(text: str) -> str:
    """A greeting, a thanks, a laugh and nothing else: which one ('nod' for «ок», «ага»). A word over that is a thought: ''.
    It is neither a record nor a reason to call a model (#647)."""
    if not _ONLY.match(text or ""):
        return ""
    return next((kind for kind, words in _KINDS.items() if words.search(text)), "")


_last: Dict[Tuple[str, str], str] = {}


def line(who: str, moment: str) -> str:
    """One of the lines, never the same twice in a row. '' for a moment that has none."""
    options = LINES[who].get(moment, ())
    fresh = [x for x in options if x != _last.get((who, moment))] or list(options)
    if not fresh:
        return ""
    _last[(who, moment)] = said = random.choice(fresh)
    return said


EVERY = 3                      # a remark under every third record: under each one it is noise, and the record is what matters
_records = {"nexus": 0, "arcana": 0}


def remark(who: str, moment: str) -> str:
    """The short remark under a record, now and then."""
    _records[who] += 1
    return line(who, moment) if _records[who] % EVERY == 0 else ""
