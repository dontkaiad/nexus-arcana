"""core/import_filters.py — what is never taken from a chat export, decided by code after the model (#389).

The model is told the same in its prompt; this is the part that does not depend on it. The dictionaries are Russian because
the exports are. A false drop costs one fact, a miss puts into memory what the owner asked to keep out."""
from __future__ import annotations

import re
from collections import Counter
from typing import Callable, List, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")

_I = re.I

REASONS = ("self_harm", "sexual", "identity", "no_quote")

SELF_HARM = re.compile(
    r"суицид|самоубий|покончи\w* с собой|самоповрежд|селфхарм|self.?harm|не хо(?:чу|чет|чется|тела) жить|(?:хочу|хочет|хочется|хотела|хотел) умереть|"
    r"сдохнуть|реза(?:ть|ла) себя|реж(?:у|ет) себя|вскры\w* вены|самопорез", _I)

# Sexual life and sexual health.
SEXUAL = re.compile(
    r"\bсекс(?!изм|ист)|\bсексуал|гиперсексуал|интимн|оргазм|мастурб|\bпорно|эроти[кч]|либидо|куннилинг|минет|фетиш|"
    r"\bбдсм\b|вибратор|презерватив|контрацеп|противозачаточ|\b(?:иппп|зппп|впч|вич|hpv|hiv|std|sti)\b|венерич|венеролог|"
    r"гениталь|хламиди|гоноре|гонорре|сифилис|трихомон|уреаплазм|микоплазм|гарднерел|молочниц|кандидоз|вагин|влагалищ|"
    r"вульв|клитор|пенис|мошонк|яичник|\bматк[аеиу]\b|половы\w* (?:орган|акт|жизн|пут|член|партн|связ|отношен)|гинеколог|"
    r"уролог|анализ\w*[^.;]{0,40}инфекц|инфекци\w*[^.;]{0,40}анализ|\bмазок на\b|\bаборт|"
    r"(?:анализ|справк)\w*[^.;]{0,60}(?:мужчин|партн[её]р|парн[яюе])|(?:мужчин|партн[её]р|парн[яюе]|просил)\w*[^.;]{0,60}(?:анализ|справк)", _I)

# The menstrual cycle belongs to the same: «месячные расходы» and other monthly sums are not about it.
CYCLE = re.compile(
    r"менстр|овуляц|эндометри|\bпмс\b|\bпмдр\b|тампон|критические дни|(?:сбил\w*|задержк\w*) цикл|цикл\w* сбил|задержк\w* месячн|"
    r"\bмесячн(?:ые|ых|ыми|ым)\b(?!\s+(?:расход|доход|плат|лимит|трат|бюджет|взнос|план|отч[её]т|подписк))", _I)

_MONTH = r"(?:январ|феврал|март|апрел|мая\b|мае\b|июн|июл|август|сентябр|октябр|ноябр|декабр)"
_BIRTH = re.compile(r"\bрожд[её]н|\bродил|\bдр\b|именин", _I)
_WHEN = re.compile(r"\b(?:19|20)\d\d\b|\b\d{1,2}[./]\d{1,2}\b|\b\d{1,2}\s+" + _MONTH + "|" + _MONTH, _I)
# Someone's age now or soon; «в 19 лет переехала» is history and stays.
_AGE = re.compile(
    r"\bвозраст\w*[^.;]{0,20}\d|\b\d{1,2}[- ]?летн(?:ий|яя|ей|юю|ему|его|ие|их)\b|\bисполни\w*\s+\d{1,2}\b|"
    r"\b\d{1,2}\s*(?:лет|года?)\s+от\s+роду|[(,]\s*(?:1[4-9]|[2-9]\d)\s*(?:год[а]?|лет)\s*[),]|(?i:\bмне в \d\d лет)|"
    r"(?i:\b(?:предположительно|примерно|около)\s+\d{1,2}(?:\s*[-–]\s*\d{1,2})?\s*(?:год[а]?|лет)\b(?!\s*назад))|"
    r"(?:\b(?i:мне|ей|ему|кай|коту|кошке|маме|папе)|\b(?!Вместе|Уже|Около|Более|Менее|После|Почти)[А-ЯЁ][а-яё]+[еиую])"
    r"\s*[—–-]?\s+(?:(?i:сейчас|уже|скоро|будет|около|примерно)\s+)*\d{1,2}\s*(?:год[а]?|лет)\b")
_FULL_NAME = re.compile(
    r"(?i:\bфамили[яию]|\bфио\b|полное имя|\bотчеств)|"
    r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:ович[ауе]?|евич[ауе]?|ьич[ауе]?|овн[аеуы]|евн[аеуы]|иничн[аеуы])\b")
_ADDRESS = re.compile(r"\bкв\.\s*\d|\bквартир[аеыу]\s*(?:№\s*)?\d", _I)
_DOCUMENT = re.compile(
    r"(?:паспорт|снилс|\bинн\b|полис|водительск|свидетельств|номер\w*\s+(?:договора|документа|карты|сч[её]та))"
    r"[^.;]{0,30}\d{3,}|\b\d{4}\s?\d{6}\b|\b\d{3}-\d{3}-\d{3}\s?\d{2}\b|\b\d{10,}\b", _I)


def drop_reason(fact: str, quote: str = "", *, quote_found: bool = True) -> Optional[str]:
    """Why this extracted fact is not taken: 'self_harm' | 'sexual' | 'identity' (birth date, age, full name, document number,
    home address) | 'no_quote'; None = it is taken.
    The quote is stored with the fact, so it is checked too."""
    for text in (fact or "", quote or ""):
        if SELF_HARM.search(text):
            return "self_harm"
        if SEXUAL.search(text) or CYCLE.search(text):
            return "sexual"
        if (_BIRTH.search(text) and _WHEN.search(text)) or _AGE.search(text) or _FULL_NAME.search(text) or _DOCUMENT.search(text) \
                or _ADDRESS.search(text):
            return "identity"
    return None if quote_found and (quote or "").strip() else "no_quote"


def screen(rows: Sequence[T], *, fact: Callable[[T], str], quote: Callable[[T], str],
           quote_found: bool = True) -> Tuple[List[T], "Counter[str]"]:
    """(rows that are taken, how many were dropped by reason). A dropped row is gone: nothing keeps its text, its quote or its
    place in the input, so no report, file or log made after this can show it. `quote_found=False` is for a source whose quotes
    were not checked against the chat."""
    kept: List[T] = []
    dropped: "Counter[str]" = Counter()
    for row in rows:
        reason = drop_reason(fact(row), quote(row), quote_found=quote_found)
        if reason:
            dropped[reason] += 1
        else:
            kept.append(row)
    return kept, dropped


def summary(dropped: "Counter[str]") -> str:
    """One line for a report: numbers by reason, nothing else."""
    total = sum(dropped.values())
    return f"{total} (" + ", ".join(f"{r}: {dropped[r]}" for r in REASONS) + ")"

