"""core/obraz_answer.py — a question about one's own things from the bot («какой у меня шампунь», «что у меня из обуви»).

The Atelier is the home of clothes and care products (ADR-0045). A question of that form is answered from it by code:
no LLM, deterministic matching over the owner's items. When nothing in the Atelier fits, the question is not
the Atelier's and goes on as before (memory search). Only reads; the bot never writes Atelier tables.
"""
from __future__ import annotations

import asyncio
import logging
import re
from html import escape
from typing import Any, Dict, List, Optional

from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import ITEM_AVAILABILITY, ITEM_TYPES
from core.repos.pg_obraz_wear_repo import stem

logger = logging.getLogger("obraz.answer")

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

_STATE_NOTE = {"wishlist": "в вишлисте", "archived": "в архиве"}
_STOCK_NOTE = {"in_stock": "есть", "running_low": "заканчивается", "out": "закончилось"}
assert set(_STOCK_NOTE) == set(ITEM_AVAILABILITY)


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


def _found(item: Dict[str, Any], wanted: List[str]) -> bool:
    words = _haystack(item)
    return all(any(w.startswith(s) or (len(w) >= 4 and s.startswith(w)) for w in words) for s in wanted)


def _order(item: Dict[str, Any]) -> tuple:
    state = {"owned": 0, "wishlist": 1, "archived": 2}.get(item["state"], 3)
    stock = {"out": 2, "running_low": 1}.get(item["availability"] or "", 0)
    return (state, stock, -item["id"])


def find(user_id: str, wanted: List[str]) -> List[Dict[str, Any]]:
    """The owner's things that match every asked word; decided-against candidates are left out."""
    if not user_id or not wanted:
        return []
    items = repo.list_items(user_id) + repo.list_items(user_id, state="archived")
    return sorted((i for i in items if _found(i, wanted)), key=_order)


async def find_for(user_id: str, text: str) -> List[Dict[str, Any]]:
    """`find` for a bot message; an error in the Atelier never breaks the message, it falls back to memory."""
    wanted = question_words(text)
    if not wanted:
        return []
    try:
        return await asyncio.to_thread(find, user_id, wanted)
    except Exception as e:  # noqa: BLE001 — the message goes on to memory search
        logger.warning("obraz answer lookup failed: %s", type(e).__name__)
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
