"""Is it the same name: a Russian first or family name said in any case («для Тестаны» is «Тестана»).

The forms a name takes are listed by its ending, not cut to a stem: a cut stem glues different names together.
A part of a name, a nickname or a diminutive is another name here: whoever asks decides about it."""
from __future__ import annotations

import re
from typing import List

_WORD = re.compile(r"[\w-]+", re.UNICODE)
_ADJECTIVE = {"ая": ("ой", "ую", "ою"), "ий": ("ого", "ому", "им", "ем", "ом"), "ый": ("ого", "ому", "ым", "ом"),
              "ой": ("ого", "ому", "ым", "ом")}


def words(name: str) -> List[str]:
    return _WORD.findall((name or "").lower().replace("ё", "е"))


def forms(word: str) -> set:
    """The word and what it becomes in the other cases."""
    out = {word}
    if len(word) < 2:
        return out
    end2, stem2, last, stem = word[-2:], word[:-2], word[-1], word[:-1]
    if end2 in _ADJECTIVE and len(stem2) >= 3:
        out |= {stem2 + e for e in _ADJECTIVE[end2]}
    if last == "а":
        out |= {stem + e for e in ("ы", "и", "е", "у", "ой", "ою", "ей", "ею")}
    elif last == "я":
        out |= {stem + e for e in ("и", "е", "ю", "ей", "ею")}
    elif last == "й":
        out |= {stem + e for e in ("я", "ю", "ем", "е", "и")}
    elif last == "ь":
        out |= {stem + e for e in ("я", "ю", "ем", "е", "и", "ью")}
    elif last not in "еиоуыэю":                       # a consonant: a man's name or family name
        out |= {word + e for e in ("а", "у", "ом", "ем", "е", "ым")}
        if end2 == "ел":                              # Павел → Павла
            out |= {stem2 + "л" + e for e in ("а", "у", "ом", "е")}
    return out


def same_word(a: str, b: str) -> bool:
    return b in forms(a) or a in forms(b)


def same_name(a: str, b: str) -> bool:
    """Every word of one is the word of the other in some case; the same number of words."""
    x, y = words(a), words(b)
    return bool(x) and len(x) == len(y) and all(same_word(p, q) for p, q in zip(x, y))
