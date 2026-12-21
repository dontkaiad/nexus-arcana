"""core/memory_words.py — the meaningful words of a fact as lemmas, to compare a rewritten fact with its sources.

Two texts say the same words when every meaningful word of one has a word of the other with a common lemma and the same
negation. Endings and word order are free; synonyms, additions and omissions are not."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import FrozenSet, Iterable, List, NamedTuple, Set

# only words that carry no meaning of their own; «не», «без», «нет», «только», «очень», «часто» are not here on purpose
_STOP = frozenset((
    "и а но или да в во на с со к ко по из у о об обо за для от до при про под над перед через между как что чтобы то же "
    "ли бы это этот эта эти этого этой этим он она оно они его ее их ему ей им ими него нее них нему ней ним нею я мне "
    "меня мной мой моя мое мои моего моей моих моим свой своя свое свои своего своей своих своим который которая которое "
    "которые которого которому которым которой которую которыми которых котором").split())
_WORD = re.compile(r"[a-zа-я]+|\d+")


class Word(NamedTuple):
    text: str
    lemmas: FrozenSet[str]
    negated: bool


@lru_cache(maxsize=1)
def _morph():
    import pymorphy3                       # loading the dictionaries takes a moment: only when something is compared
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=50_000)
def lemmas(word: str) -> FrozenSet[str]:
    """Every normal form the word may have: an ambiguous form matches any of its readings."""
    word = word.lower().replace("ё", "е")
    if not re.match(r"[а-я]", word):
        return frozenset({word})
    return frozenset(p.normal_form.replace("ё", "е") for p in _morph().parse(word))


def meaningful(value: str) -> List[Word]:
    """Words without the empty ones; «не» and «без» are not words of their own but the negation of the word after them."""
    out, negated = [], False
    for token in _WORD.findall((value or "").lower().replace("ё", "е")):
        if token in ("не", "без"):
            negated = True
        elif token not in _STOP:
            out.append(Word(token, lemmas(token), negated))
            negated = False
    return out


def lemmas_of(names: Iterable[str]) -> Set[str]:
    return {lemma for name in names for token in _WORD.findall((name or "").lower().replace("ё", "е"))
            for lemma in lemmas(token)}


def absent(words: List[Word], others: List[Word], ignore: Set[str]) -> List[str]:
    """Words of the first list that the second does not say (with their «не»)."""
    out = []
    for word in words:
        if word.lemmas & ignore:
            continue
        if not any(word.negated == other.negated and word.lemmas & other.lemmas for other in others):
            out.append(("не " if word.negated else "") + word.text)
    return list(dict.fromkeys(out))


def has_subject(value: str) -> bool:
    """Does the sentence have a subject: a noun or a pronoun in the nominative (a name, «Кай», он, она). Any reading of an
    ambiguous word counts if it is likely enough."""
    for token in _WORD.findall((value or "").lower()):
        if re.match(r"[a-z]{2,}", token):
            return True                                   # a Latin name or title
        if not re.match(r"[а-я]", token):
            continue
        for parse in _morph().parse(token):
            if parse.tag.POS in ("NOUN", "NPRO") and parse.tag.case == "nomn" and parse.score >= 0.25:
                return True
    return False


def feminine_past(token: str) -> bool:
    """A verb in the past tense, feminine: «приняла», «ушла» — in her own facts the owner speaks about herself."""
    return any(p.tag.POS == "VERB" and p.tag.tense == "past" and p.tag.gender == "femn" and p.score >= 0.5
               for p in _morph().parse((token or "").lower()))
