"""core/obraz_colors.py — the colour category of a thing from its colour text (#447).

The categories are `COLOR_CATEGORIES` in core/repos/obraz_tables.py. A text names its main colour first: «чёрный,
еле видная бордовая клетка», «петроль / серо-костяной», «чёрный или бордо» are black, petrol, black. Inside that first
part the last colour word is the head of a Russian compound: «тёмно-серый графит» is graphite, «бежево-серо-коричневый»
is brown, «коричневый хаки» is khaki. «#rrggbb» goes to the nearest swatch. Nothing known → None.
"""
from __future__ import annotations

import re
from typing import Optional

from core.repos.obraz_tables import COLOR_CATEGORIES

# whole phrases first (folded: lower case, ё → е)
_PHRASES = (
    ("khaki dim", "olive"), ("void black", "black"), ("deep black", "black"), ("темный хаки", "olive"),
    ("темно-хаки", "olive"), ("морской волны", "petrol"), ("слоновой кости", "white"),
)
# word stems in order: a longer or more particular stem goes before a shorter one («серебр» before «сер»)
_STEMS = (
    ("серебр", "silver"), ("металл", "silver"), ("стальн", "silver"), ("сталь", "silver"), ("хром", "silver"),
    ("silver", "silver"), ("steel", "silver"), ("metal", "silver"),
    ("золот", "gold"), ("латун", "gold"), ("бронз", "gold"), ("gold", "gold"),
    ("графит", "graphite"), ("асфальт", "graphite"), ("антрацит", "graphite"), ("graphite", "graphite"),
    ("charcoal", "graphite"),
    ("черн", "black"), ("black", "black"), ("void", "black"),
    ("сер", "grey"), ("пепельн", "grey"), ("grey", "grey"), ("gray", "grey"), ("ash", "grey"),
    ("бел", "white"), ("молочн", "white"), ("кост", "white"), ("айвори", "white"), ("white", "white"),
    ("ivory", "white"), ("bone", "white"),
    ("беж", "beige"), ("песочн", "beige"), ("кремов", "beige"), ("нюд", "beige"), ("кэмел", "beige"),
    ("beige", "beige"), ("sand", "beige"), ("camel", "beige"), ("nude", "beige"),
    ("коричн", "brown"), ("шоколад", "brown"), ("кофейн", "brown"), ("табачн", "brown"), ("коньячн", "brown"),
    ("brown", "brown"), ("chocolate", "brown"),
    ("хаки", "khaki"), ("шалфе", "khaki"), ("khaki", "khaki"), ("sage", "khaki"),
    ("олив", "olive"), ("болотн", "olive"), ("olive", "olive"),
    ("зелен", "green"), ("изумруд", "green"), ("green", "green"),
    ("горчичн", "mustard"), ("желт", "mustard"), ("охр", "mustard"), ("mustard", "mustard"), ("yellow", "mustard"),
    ("оранж", "orange"), ("рыж", "orange"), ("терракот", "orange"), ("ржав", "orange"), ("orange", "orange"),
    ("rust", "orange"),
    ("бордо", "burgundy"), ("бордов", "burgundy"), ("винн", "burgundy"), ("марсал", "burgundy"),
    ("вишнев", "burgundy"), ("burgundy", "burgundy"), ("wine", "burgundy"), ("bordeaux", "burgundy"),
    ("красн", "red"), ("алый", "red"), ("red", "red"), ("scarlet", "red"),
    ("роз", "pink"), ("фукси", "pink"), ("pink", "pink"),
    ("фиолет", "purple"), ("сирен", "purple"), ("лилов", "purple"), ("лаванд", "purple"), ("purple", "purple"),
    ("violet", "purple"),
    ("петрол", "petrol"), ("petrol", "petrol"), ("teal", "petrol"),
    ("бирюз", "turquoise"), ("turquoise", "turquoise"), ("aqua", "turquoise"),
    ("син", "blue"), ("голуб", "blue"), ("индиго", "blue"), ("navy", "blue"), ("blue", "blue"),
    ("принт", "multi"), ("разноцвет", "multi"), ("мульти", "multi"), ("пестр", "multi"), ("камуфл", "multi"),
    ("леопард", "multi"), ("multi", "multi"), ("print", "multi"), ("camo", "multi"),
)
# what separates the main colour from the rest: a list, an alternative, a bracket
_PARTS = re.compile(r"[/,;(]|\s+или\s+|\s+и\s+|\s+or\s+|\s+and\s+|\s+with\s+")
_WORDS = re.compile(r"[\s\-–]+")
_HEX = re.compile(r"^#([0-9a-f]{6})$")


def _fold(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


def _nearest(hex_digits: str) -> str:
    r, g, b = (int(hex_digits[i:i + 2], 16) for i in (0, 2, 4))

    def distance(swatch: str) -> int:
        sr, sg, sb = (int(swatch[i:i + 2], 16) for i in (1, 3, 5))
        return (r - sr) ** 2 + (g - sg) ** 2 + (b - sb) ** 2
    return min((code for code, (_, hex_) in COLOR_CATEGORIES.items() if hex_), key=lambda code: distance(
        COLOR_CATEGORIES[code][1]))


def category_of(text: Optional[str]) -> Optional[str]:
    """The category code of a colour text, or None when the text names no known colour."""
    folded = _fold(text or "")
    if not folded:
        return None
    hex_match = _HEX.match(folded)
    if hex_match:
        return _nearest(hex_match.group(1))
    for part in _PARTS.split(folded):
        part = part.strip()
        if not part:
            continue
        for phrase, code in _PHRASES:
            if part == phrase or part.startswith(phrase + " ") or part.endswith(" " + phrase):
                return code
        found = None
        for word in _WORDS.split(part):
            for stem, code in _STEMS:
                if word.startswith(stem):
                    found = code
                    break
        if found:
            return found
    return None
