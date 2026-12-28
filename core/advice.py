"""core/advice.py — what helps with ADHD, in the words of Nexus and Arcana (#658). Under it goes a sticker of core/faces.

Written by hand and chosen by code from how the day stands: the hour, what is overdue, how much there is, what comes first.
No model: it does not see the day, so it said general things, and it was asked for every summary. Rules for a line: one step
that can be made now; no shame, no «должна», no clinic, no timer that Nexus would have to set.
"""
from __future__ import annotations

import random
import re
from html import escape
from typing import Dict, Optional, Tuple

_DAY: Dict[str, Tuple[str, ...]] = {
    "late": ("Поздно уже. Что не успела, утром перевяжу, иди спать.",
             "Ночью дела кажутся страшнее, чем они есть. Утром глянем.",
             "На сегодня хватит. Одно на завтра выбери, и отбой."),
    "overdue": ("Просроченное не долг. Одно перенеси, одно выкинь, уже легче.",
                "Старые дела давят, даже когда на них не смотришь. Давай с одним решим: делаем, переносим или выкидываем?",
                "Если дело третий день лежит, оно, может, и не нужно. Проверь одно."),
    "many": ("Тут на троих. Выбери два, остальное я подержу.",
             "Все не надо. Одно выбери, а список пока закрой.",
             "Много. Спроси себя, что сегодня и правда сгорит. Вот это и делай."),
    "first": ("Начни с «{first}». Не всё, а первые пять минут.",
              "«{first}»: какой там самый маленький кусок? Вот его и сделай.",
              "Открой «{first}» и просто посмотри. Дальше само пойдёт."),
    "one": ("Одно всего. Сделаешь, и гулять.",
            "«{first}», и день твой.",
            "Одно осталось. Давай сейчас, пока помнишь?"),
    "any": ("Делай плохо. Поправить проще, чем начать.",
            "Застряла? Поменяй место. Кухня тоже годится.",
            "Скажи вслух, что сейчас делаешь. Я проверял, работает.",
            "Телефон в другую комнату. На чуть-чуть.",
            "Скучное делай вместе с приятным: песня, чай, созвон с кем-нибудь.",
            "Воды попей и встань. Я подожду."),
    "money": ("Записала, и ладно. Ругать себя за траты не надо, они уже были.",
              "Хочется прямо сейчас? Кинь в покупки, завтра глянешь, хочется ли ещё.",
              "Мелочь забывается первой. Пиши сразу, хоть одним словом.",
              "Смотри только на то, что на грани. Остальное само держится."),
}

# a fact about herself that was just written down: the words it is about → what helps right with that
_FACT = (
    (r"врем|опазд|опозд|не замеча|дедлайн", ("Время считай от выхода, а не от начала: во сколько обуться, а не во сколько там быть.",
                                             "Поставь часы туда, куда смотришь, когда увлеклась. На стену, не в телефон.")),
    (r"начать|начина|приступ|отклад|прокрастин|тяну", ("Назови первый шаг так, чтобы он был смешно маленьким: открыть файл, достать ведро.",
                                                       "Договорись с собой на пять минут. Бросить потом можно, честно.")),
    (r"забыва|теря|вылета|не помн", ("Записывай там же, где вспомнила, хоть одним словом. Мне кидай, я разберу.",
                                     "Нужное клади на то, без чего не выйдешь. Хоть в ботинок.")),
    (r"отвлек|шум|уведомлен|фокус|сосредоточ|вкладк|вниман", ("Прежде чем отвлечься, напиши одно слово, где остановилась. Вернёшься за секунду.",
                                                                "Лишнее не закрывай, а убирай с глаз: другой стол, другая комната, наушники.")),
    (r"скучн|рутин|монотон|нудн", ("Скучное ставь в пару с приятным и только с ним: этот подкаст живёт в мытье посуды.",
                                   "Скучное лучше делать при ком-то. Созвонись с кем-нибудь, и каждый своё.")),
    (r"гиперфокус|увлек|не могу остановиться|залип", ("До того как нырнуть, поставь рядом воду и еду. Вынырнешь живая.",
                                                      "Попроси кого-нибудь тебя вытащить. Себя изнутри не слышно.")),
    (r"устал|выгора|нет сил|перегруз|сил нет", ("В такой день одно дело это норма, а не провал.",
                                                "Сначала еда, вода и полежать. Список никуда не убежит.")),
)

LATE, EARLY = 22, 5
MANY = 6


def _pick(options: Tuple[str, ...], first: str = "") -> str:
    fit = [x for x in options if first or "{first}" not in x]
    return random.choice(fit).replace("{first}", first)


def for_day(*, hour: int, overdue: int = 0, count: int = 0, first: str = "") -> str:
    """One line under the summary of a day (HTML). `count`: all that is to be done today, `first`: what stands first in it."""
    title = (first or "").strip()
    title = escape(title) if len(title) <= 60 else ""        # a long one is not read twice
    if hour >= LATE or hour < EARLY:
        return _pick(_DAY["late"])
    if overdue >= 2:
        return _pick(_DAY["overdue"])
    if count >= MANY:
        return _pick(_DAY["many"])
    if count == 1:
        return _pick(_DAY["one"], title)
    return _pick(_DAY["first"] if title and random.random() < .6 else _DAY["any"], title)


def for_money() -> str:
    return _pick(_DAY["money"])


def for_fact(fact: str) -> Optional[str]:
    """What helps with just this, or None: a general advice under a fact is noise."""
    low = (fact or "").lower().replace("ё", "е")
    for words, options in _FACT:
        if re.search(rf"(?<![а-я])(?:{words})", low):
            return _pick(options)
    return None
