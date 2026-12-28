"""core/verb_tense.py — was it done or is it planned: told by the form of the verb (#541).

No list of verbs for the tense and no model call: a morphology dictionary says whether a word is a past form, an
infinitive or a future form. The time of day says nothing about the tense. No verb and no future date → None, and the
caller asks.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional

import pymorphy3

DONE, PLANNED = "done", "planned"

_WORD_RE = re.compile(r"[а-яё]+")
# «хотела сходить», «забыла сделать»: a past form of these with an infinitive is an intention, not a deed
_INTENT_LEMMAS = frozenset({
    "хотеть", "захотеть", "собираться", "собраться", "планировать", "запланировать", "решить", "решиться",
    "думать", "подумать", "забыть", "обещать", "пообещать", "мочь", "смочь",
})
_MUST_WORDS = frozenset({"надо", "нужно", "должна", "должен", "пора", "планирую", "хочу"})
# A past verb form ends like one. Without this the noun «род» reads as «родился» in the dictionary.
_PAST_ENDING_RE = re.compile(r"(л[аои]?|[её][сгк]|[её]кл)(сь|ся)?$")
_PAST_WORDS_RE = re.compile(r"\b(вчера|позавчера)\b|\bна\s+(той|прошлой)\s+неделе\b|\bназад\b")
_FUTURE_WORDS_RE = re.compile(
    # «3 марта», «на растущую луну», «в полнолуние»: with no verb these name the day of a plan (#548)
    r"\b\d{1,2}(-?го)?\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\b|"
    r"\b(на|при|в|во|к)\s+(растущ|убывающ)\w+\s+лун\w+|\b(на|в|во|к)\s+(полнолуни|новолуни)\w+|"
    r"\b(завтра|послезавтра)\b|\bна\s+(этой|следующей|неделе|выходных)\b|"
    r"\bчерез\s+(\d+\s+)?(полчаса|час|минут|день|дн|дня|недел|месяц)\w*|"
    r"\bво?\s+(понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)\b|"
    r"\b[вк]\s+\d{1,2}([:.]\d{2})?\b"
)


@lru_cache(maxsize=1)
def _morph() -> pymorphy3.MorphAnalyzer:
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=4096)
def _forms(word: str) -> tuple:
    """(part of speech, tense, lemma) of the most likely readings; equally likely ones are all kept."""
    parses = _morph().parse(word)
    top = parses[0].score
    return tuple((p.tag.POS, p.tag.tense, p.normal_form) for p in parses if p.score >= top)


_WHAT_POS = frozenset({"NOUN", "ADJF", "ADJS"})
_LATIN_NOISE = frozenset({"http", "https", "www", "com"})


def things(text: str) -> set:
    """What the text is about, in dictionary forms, so that case endings do not matter: nouns and adjectives (no verbs, no
    little words) and latin words as they are."""
    out = set()
    for word in re.findall(r"[a-z]{3,}|[а-яё]{3,}", (text or "").lower()):
        if word.isascii():
            out.update({word} - _LATIN_NOISE)
            continue
        first = _morph().parse(word)[0]
        if first.tag.POS in _WHAT_POS:
            out.add(first.normal_form.replace("ё", "е"))
    return out


def verb_forms(word: str) -> tuple:
    """(part of speech, tense, lemma) of a lower-case word."""
    return _forms(word)


def has_must_word(text: str) -> bool:
    """«Надо», «хочу», «пора»: what follows is planned, whatever past form stands beside it."""
    return any(w in _MUST_WORDS for w in _WORD_RE.findall((text or "").lower()))


def has_infinitive(text: str) -> bool:
    return any(pos == "INFN" for w in _WORD_RE.findall((text or "").lower()) for pos, _, _ in _forms(w))


def has_present_form(text: str) -> bool:
    """«Работает», «любит»: the text tells how things are, it asks for nothing."""
    return any(pos == "VERB" and tense == "pres" for w in _WORD_RE.findall((text or "").lower()) for pos, tense, _ in _forms(w))


def has_imperative(text: str) -> bool:
    """«Купи», «позвони»: the most likely reading of a word is an order."""
    return any("impr" in _morph().parse(w)[0].tag for w in _WORD_RE.findall((text or "").lower()))


def has_past_form(text: str) -> bool:
    """A past verb that is neither negated nor only an intention."""
    words = _WORD_RE.findall((text or "").lower())
    infinitive = any(pos == "INFN" for w in words for pos, _, _ in _forms(w))
    for i, word in enumerate(words):
        if i and words[i - 1] in ("не", "чтобы"):
            continue
        for pos, tense, lemma in _forms(word):
            if pos not in ("VERB", "PRTS") or tense != "past":
                continue
            if pos == "VERB" and not _PAST_ENDING_RE.search(word):
                continue
            if infinitive and (lemma in _INTENT_LEMMAS or lemma == "быть"):
                continue
            return True
    return False


def _has_future_form(text: str) -> bool:
    words = _WORD_RE.findall(text)
    goal = False  # «ритуал, чтобы вернуть…»: an infinitive of a purpose plans nothing
    for i, word in enumerate(words):
        if word in _MUST_WORDS:
            return True
        if word == "чтобы":
            goal = True
        for pos, tense, _ in _forms(word):
            if pos == "INFN" and not goal and not (i and words[i - 1] == "не"):
                return True
            if pos == "VERB" and tense == "futr":
                return True
    return False


def tense_of(text: str) -> Optional[str]:
    """DONE, PLANNED or None (cannot tell: ask)."""
    t = (text or "").lower()
    if has_past_form(t):
        return DONE
    words = _WORD_RE.findall(t)
    negated = any(
        w == "не" and i + 1 < len(words) and any(pos == "VERB" and tense == "past" for pos, tense, _ in _forms(words[i + 1]))
        for i, w in enumerate(words)
    )
    if negated:
        return None
    if _has_future_form(t):
        return PLANNED
    if _PAST_WORDS_RE.search(t):
        return DONE
    if _FUTURE_WORDS_RE.search(t):
        return PLANNED
    return None
