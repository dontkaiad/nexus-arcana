"""A question about one's own things from the bot («какой у меня шампунь», «что у меня из обуви»), answered by code from
the Atelier (#348). No LLM. When nothing there fits, the question is not the Atelier's and goes on to memory search; when
the Atelier does not answer, the bot says so instead of «нет такого».
"""
from __future__ import annotations

import asyncio
import logging
import re
from html import escape
from typing import Any, Dict, List, Optional

from core.atelier import AtelierUnavailable, gateway
from core.atelier.vocab import ITEM_TYPES

logger = logging.getLogger("atelier.answer")

SHOWN = 5

# «какой у меня шампунь?», «какие у меня ботинки», «что у меня из обуви». «Есть ли у меня X» stays with the inventory.
_QUESTION_RE = re.compile(
    r"^\s*(?:а\s+)?(?:(?:как(?:ой|ая|ое|ие)|чем)\s+(?:у\s+меня|мой|моя|моё|мое|мои)"
    r"|что\s+у\s+меня\s+(?:есть\s+)?из)\s+(?P<what>[^?!.\n]{2,60}?)\s*[?!.]*\s*$",
    re.IGNORECASE,
)
_FILLER = {"сейчас", "щас", "вообще", "есть", "дома", "из", "для", "на", "в", "с", "по", "и", "мой", "моя",
           "моё", "мое", "мои", "у", "меня", "был", "была", "было", "были", "любимый", "любимая", "любимые"}
# what other answers own: tasks, money, plans and stored facts like numbers and documents
_NOT_ATELIER = re.compile(
    r"\b(задач|дел[аоу]?\b|план|встреч|напомин|трат|расход|доход|бюджет|баланс|долг|лимит|подписк|деньг|"
    r"номер|код|пароль|снилс|инн|паспорт|почт|адрес|телефон|карт[аыу]\b|счет|счёт|кот|кошк)",
    re.IGNORECASE,
)
_ENDING = re.compile(r"(ами|ями|ого|его|ому|ему|ыми|ими|ов|ев|ей|ой|ий|ый|ая|яя|ое|ее|ые|ие|ам|ям|ах|ях|ом|ем|ую|юю|"
                     r"ы|и|а|я|у|ю|е|о|ь|й)$")

_STATE_NOTE = {"wishlist": "в вишлисте", "archived": "в архиве"}
_STOCK_NOTE = {"in_stock": "есть", "running_low": "заканчивается", "out": "закончилось"}


def stem(word: str) -> str:
    """A crude Russian stem, enough for «лес» / «лесу» / «лесной» to meet: a short word is kept whole."""
    word = str(word or "").casefold().replace("ё", "е")
    if len(word) < 4:
        return word
    cut = _ENDING.sub("", word)
    return cut if len(cut) >= 3 else word


def question_words(text: str) -> Optional[List[str]]:
    """Stems of what is asked about, or None when the text is not such a question."""
    m = _QUESTION_RE.match(text or "")
    if not m or _NOT_ATELIER.search(m.group("what")):
        return None
    words = [w for w in re.findall(r"[\w-]+", m.group("what").casefold().replace("ё", "е")) if w not in _FILLER]
    return [stem(w) for w in words][:4] or None


def _haystack(item: Dict[str, Any]) -> List[str]:
    text = " ".join(str(v or "") for v in (item["name"], item["brand"], ITEM_TYPES.get(item["type"], ""),
                                           item["color"], item["material"], " ".join(item.get("areas") or [])))
    return [stem(w) for w in re.findall(r"[\w-]+", text.casefold().replace("ё", "е"))]


def matches(text: str, wanted: List[str]) -> bool:
    """Every stem is met by some word of the text, whatever its ending."""
    words = [stem(w) for w in re.findall(r"[\w-]+", str(text or "").casefold().replace("ё", "е"))]
    return _all_met(words, wanted)


def _all_met(words: List[str], wanted: List[str]) -> bool:
    return all(any(w.startswith(s) or (len(w) >= 4 and s.startswith(w)) for w in words) for s in wanted)


def _found(item: Dict[str, Any], wanted: List[str]) -> bool:
    return _all_met(_haystack(item), wanted)


def _order(item: Dict[str, Any]) -> tuple:
    state = {"owned": 0, "wishlist": 1, "archived": 2}.get(item["state"], 3)
    stock = {"out": 2, "running_low": 1}.get(item["availability"] or "", 0)
    return (state, stock, -item["id"])


def find(user_id: str, wanted: List[str]) -> List[Dict[str, Any]]:
    """The owner's things that match every asked word; decided-against candidates are left out."""
    if not user_id or not wanted:
        return []
    return sorted((i for i in gateway().find_things(user_id) if _found(i, wanted)), key=_order)


async def find_for(user_id: str, text: str) -> List[Dict[str, Any]]:
    """`find` for a bot message. AtelierUnavailable goes up; any other error falls back to memory."""
    wanted = question_words(text)
    if not wanted:
        return []
    try:
        return await asyncio.to_thread(find, user_id, wanted)
    except AtelierUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 — the message goes on to memory search
        logger.warning("atelier answer lookup failed: %s", type(e).__name__)
        return []


def _line(item: Dict[str, Any]) -> str:
    notes = [_STATE_NOTE.get(item["state"], "")]
    if item["state"] == "owned" and item["availability"] in ("running_low", "out"):
        notes.append(_STOCK_NOTE[item["availability"]])
    head = f"<b>{escape(item['name'])}</b>" + (f" · {escape(item['brand'])}" if item["brand"] else "")
    tail = ", ".join(n for n in notes if n)
    return f"• {head}" + (f" — {tail}" if tail else "")


def render(items: List[Dict[str, Any]]) -> str:
    """The answer in the bot's HTML: up to SHOWN things, the rest counted."""
    lines = ["🪞 В ателье:"] + [_line(i) for i in items[:SHOWN]]
    if len(items) > SHOWN:
        lines.append(f"…и ещё {len(items) - SHOWN}")
    return "\n".join(lines)
