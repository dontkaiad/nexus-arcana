"""core/name_mentions.py — whom a quote names (#389, ADR-0053). Pure code, no database.

A full name, a surname or a nickname of a person card identifies that person. A bare first name does not when two cards bear
it, whatever their other names are indexed as: «Саша», «Шура» and «Александр» are one first name here."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Sequence, Set, Tuple

# A common first name → its short and pet forms. A form may belong to several names.
_FIRST_NAMES = {
    "александр": "саша саня шура", "александра": "саша саня шура", "алексей": "леша алеша леха", "алена": "аленка",
    "анастасия": "настя", "андрей": "андрюша", "анна": "аня анюта", "антон": "антоша", "артем": "тема",
    "вадим": "вадик вадя", "валерия": "лера", "виктор": "витя", "виктория": "вика", "владимир": "влад вова володя",
    "владислав": "влад владик", "георгий": "гоша жора", "григорий": "гриша", "дарья": "даша", "денис": "дэн",
    "дмитрий": "дима митя", "евгений": "женя", "евгения": "женя", "екатерина": "катя", "елена": "лена", "иван": "ваня",
    "илья": "илюша илюха", "ирина": "ира", "кирилл": "киря", "константин": "костя", "любовь": "люба", "людмила": "люда",
    "максим": "макс", "мария": "маша", "михаил": "миша мишаня михай", "наталья": "наташа", "никита": "никитка",
    "николай": "коля", "олег": "олежа олежка", "ольга": "оля", "павел": "паша павлик", "петр": "петя", "роман": "рома",
    "сергей": "сережа", "софия": "соня софа", "софья": "соня софа", "степан": "степа", "татьяна": "таня", "юлия": "юля",
    "алина": "", "анатолий": "толя", "арина": "", "артур": "", "борис": "боря", "валентин": "валя", "валентина": "валя",
    "василий": "вася", "вера": "", "виталий": "виталик", "вячеслав": "слава", "галина": "галя", "глеб": "",
    "даниил": "даня данил", "диана": "", "егор": "", "игорь": "игорек", "карина": "", "кристина": "кристи",
    "ксения": "ксюша", "леонид": "леня", "марина": "", "марк": "", "матвей": "мотя", "надежда": "надя", "нина": "",
    "оксана": "", "полина": "", "руслан": "", "светлана": "света", "тимофей": "тима", "тимур": "", "федор": "федя",
    "эдуард": "эдик", "юрий": "юра", "ярослав": "ярик",
}
_FORMS = [(form, name) for name, forms in _FIRST_NAMES.items() for form in [name, *forms.split()]]
_NOT_A_NICKNAME = {"мама", "мать", "папа", "отец", "батя", "бабушка", "дедушка", "брат", "сестра", "жена", "подруга"}
_MIN_NICKNAME = 4


@dataclass(frozen=True)
class Card:
    id: int
    name: str
    aliases: Tuple[str, ...] = ()


def words(value: str) -> List[str]:
    return re.findall(r"\w+", (value or "").lower().replace("ё", "е"))


def inflects(word: str, name: str) -> bool:
    """`word` is `name` or a case form of it."""
    if word == name:
        return True
    if name.endswith(("ий", "ый", "ой")) and len(name) > 4:
        stem, endings = name[:-2], ("ого", "ому", "ым", "им", "ом", "ем", "ия", "ию", "ии")
    elif name.endswith(("а", "я")):
        stem, endings = name[:-1], ("а", "я", "ы", "и", "е", "у", "ю", "ой", "ей", "ою", "ею")
    elif name.endswith(("ь", "й")):
        stem, endings = name[:-1], ("я", "ю", "ем", "е", "и")
    else:
        stem, endings = name, ("а", "у", "ом", "ым", "им", "е", "ы")
    return word.startswith(stem) and word[len(stem):] in endings


def first_names(word: str) -> FrozenSet[str]:
    """The first names a word may stand for; empty when it is not one."""
    word = word.lower().replace("ё", "е")
    exact = {name for form, name in _FORMS if form == word}
    return frozenset(exact or {name for form, name in _FORMS if inflects(word, form)})


def _own_words(card: Card) -> Set[str]:
    """The words that are this card's by themselves: of the name, of one-word aliases, and the leading first name of a longer
    alias («Саша Пончик»). The rest of a longer alias is a description («сестра Маши»), not a name."""
    out = set(words(card.name))
    for alias in card.aliases:
        parts = words(alias)
        if len(parts) == 1 or (parts and first_names(parts[0])):
            out.add(parts[0])
    return out


def card_first_names(card: Card) -> FrozenSet[str]:
    return frozenset().union(*(first_names(w) for w in _own_words(card)))


def bearers(word: str, cards: Sequence[Card]) -> Set[int]:
    wanted = first_names(word)
    return {c.id for c in cards if wanted & card_first_names(c)}


def named(quote: str, cards: Sequence[Card]) -> Dict[int, Set[int]]:
    """Cards the quote names by a whole name of several words, or by a surname or nickname that only one card has:
    id → positions of the words that did it."""
    said = words(quote)
    owners: Dict[str, Set[int]] = {}
    for c in cards:
        for value in (c.name, *c.aliases):
            for w in words(value):
                owners.setdefault(w, set()).add(c.id)
    out: Dict[int, Set[int]] = {}
    for c in cards:
        for value in (c.name, *c.aliases):
            parts = words(value)
            for start in range(len(said) - len(parts) + 1) if len(parts) > 1 else ():
                if all(inflects(said[start + i], p) for i, p in enumerate(parts)):
                    out.setdefault(c.id, set()).update(range(start, start + len(parts)))
        singles = set(words(c.name)) | {words(a)[0] for a in c.aliases if len(words(a)) == 1}
        for w in singles:
            if len(w) < _MIN_NICKNAME or w in _NOT_A_NICKNAME or first_names(w) or owners[w] != {c.id}:
                continue
            for i, token in enumerate(said):
                if inflects(token, w):
                    out.setdefault(c.id, set()).add(i)
    return out


def check(quote: str, bound: int, cards: Sequence[Card]) -> Tuple[str, List[int]]:
    """Does the quote agree that the fact is about the card `bound`? → (verdict, ids of the others it may mean).
    `ok`; `rebind`: it names one namesake by a full name or nickname and not the bound one; `ask`: it names others that way,
    not the bound one; `bare`: only a first name that other cards bear too; `unnamed`: no name of the bound card, which has
    namesakes."""
    card = next((c for c in cards if c.id == bound), None)
    if card is None:
        return "ok", []
    mine = card_first_names(card)
    namesakes = sorted(c.id for c in cards if c.id != bound and mine & card_first_names(c))
    strong = named(quote, cards)
    if bound in strong:
        return "ok", []
    used = set().union(*strong.values()) if strong else set()
    free = [w for i, w in enumerate(words(quote)) if i not in used]
    by_name = any(mine & first_names(w) for w in free)
    if strong:
        if by_name or any(inflects(w, own) for w in free for own in _own_words(card)):
            return "ok", []
        others = sorted(strong)
        return ("rebind" if len(others) == 1 and others[0] in namesakes else "ask"), others
    if not namesakes:
        return "ok", []
    if by_name:
        return "bare", namesakes
    if any(inflects(w, own) for w in free for own in _own_words(card)):
        return "ok", []
    return "unnamed", namesakes


# «отца зовут Саша» is the father, whoever else is called Саша
_KIN = {
    "father": re.compile(r"^(отец|отца|отцу|отцом|отце|папа|папы|папе|папу|папой|батя|бати|батей|батю)$"),
    "mother": re.compile(r"^(мама|мамы|маме|маму|мамой|мать|матери|матерью)$"),
}
_OF_SOMEBODY = re.compile(r"^(друг|друга|подруга|подруги|коллега|коллеги|знакомый|знакомая|брат|брата|сестра|сестры)$")
_NAMED_AS = {"зовут", "по", "имени", "мой", "моя"}
_WORK = re.compile(r"начальник|босс|работ|уволи|основател|компани")


def _kin_of(word: str) -> str:
    return next((group for group, pattern in _KIN.items() if pattern.match(word)), "")


def card_kin(card: Card) -> Set[str]:
    return {g for g in (_kin_of(w) for w in _own_words(card)) if g}


def kin_next_to(mention: str, quote: str) -> str:
    """The kinship the quote gives to the mentioned name: «отец Саша», «папу зовут Саша», «Саша — мой отец»."""
    said, wanted = words(quote), first_names(mention)
    for i, token in enumerate(said):
        if not wanted & first_names(token):
            continue
        j = i - 1
        while j >= 0 and i - j <= 3 and said[j] in _NAMED_AS:
            j -= 1
        if j >= 0 and _kin_of(said[j]) and not (j and _OF_SOMEBODY.match(said[j - 1])):
            return _kin_of(said[j])
        after = said[i + 1:i + 3]
        if len(after) == 2 and after[0] in ("мой", "моя") and _kin_of(after[1]):
            return _kin_of(after[1])
    return ""


def candidates(mention: str, quote: str, found: Sequence[int], cards: Sequence[Card]) -> List[int]:
    """Who a mention may mean, given the cards the name index `found` and the quote it stands in: one id → that person,
    several → ask the owner. The one rule of the import, the MCP write and the bot."""
    found = list(found)
    if len(words(mention)) == 1 and first_names(mention):              # a bare first name: every bearer counts
        kin = kin_next_to(mention, quote)
        relatives = [c.id for c in cards if kin in card_kin(c)] if kin else []
        if len(relatives) == 1:                                        # the relative, even if the card has no such name
            return relatives
        bear = bearers(mention, cards)
        said = bear & set(named(quote, cards))
        if len(said) == 1:
            return [said.pop()]
        pool = found + [i for i in sorted(bear) if i not in found]
        if len(pool) > 1 and _WORK.search(quote.lower()) and not said:  # work talk is not about a relative
            pool = [c for c in pool if not card_kin(next(x for x in cards if x.id == c))]
        if len(pool) > 1:
            return pool
    if len(found) == 1:
        verdict, others = check(quote, found[0], cards)
        if verdict in ("rebind", "ask"):                               # the quote names somebody else instead
            return found + others
    return found
