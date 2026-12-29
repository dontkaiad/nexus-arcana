"""Words that are Arcana's business, told by code before any model sees them (#377): money earned by the practice and work
for a client. Nexus writes nothing, keeps nothing and logs nothing of such a message; it says where to go.

Her own spending on the practice (a course, a deck, «расход …») stays her spending, as before."""
from __future__ import annotations

import re
from typing import Iterable

from core.mcp_practice import title_has_client_name
from nexus.agent.money import sums

_WORD = r"(?<![а-яё])(?:{})"


def _rx(words: str) -> re.Pattern:
    return re.compile(_WORD.format(words), re.IGNORECASE)


_SERVICE = _rx(r"расклад\w*|ритуал\w*|таро(?![а-яё])|гадани\w*|гримуар\w*|приворот\w*|оберег\w*|амулет\w*|"
               r"чистк\w+\s+энерг\w*|клиент\w*|заказчи\w+")
_SESSION = _rx(r"сеанс\w*|сесси\w*")                    # a therapy and a massage have them too
_WORK = _rx(r"расклад\w*|ритуал\w*|таро(?![а-яё])|гадани\w*|сеанс\w*")
_CLIENT = _rx(r"клиент\w*|заказчи\w+")
_PAID = _rx(r"(?:за|о|пере)платил\w*|оплатил\w*|перев[её]л\w*|перевод\w*|скинул\w*|прислал\w*|отдал\w*")
_INCOMING = _rx(r"доход\w*|заработал\w*|получил\w*|выручк\w*|гонорар\w*|прислали|перевели|скинули|оплатили|заплатили|"
                r"поступил\w*|за\s+деньги|пров[её]л\w*")
_OWN = _rx(r"расход\w*|потратил\w*|купил\w*|купить|куплю|обучени\w*|курс(?:а|ы|е|ов)?(?![а-яё])|урок\w*|наставни\w*|"
           r"колод\w*|у\s+(?:мастер\w*|таролог\w*)")
_I_PAID = _rx(r"(?:заплатил|оплатил|отдал|перевела?|скинул)а?(?![а-яё])")
# not a record of money: a thing to do, a thought to keep
_NOT_A_RECORD = re.compile(r"^\W*(?:идея|мысль|заметка|запиши|запомни|напомни|надо|нужно|задач)", re.IGNORECASE)
SMALLEST_PRICE = 100                                    # «на 10 карт», «в 18» are not the price of a reading

MONEY = ("🔮 Похоже на деньги практики: в финансы Nexus не записал.\n"
         "Доход с практики записывается в Аркане: https://t.me/arcana_kailark_bot\n"
         "Если это твоя трата, напиши со словом «расход».")
WORK = ("🔮 Это работа для Арканы, здесь ничего не записал.\n"
        "Отправь это туда: https://t.me/arcana_kailark_bot")


def _money(text: str) -> bool:
    return any(v >= SMALLEST_PRICE for v in sums(text)) or bool(re.search(r"(?<![а-яё])(?:доход|за\s+деньги)", text, re.I))


def needs_names(text: str) -> bool:
    """Whether the names of the clients are worth reading for this message at all."""
    return bool(_WORK.search(text or ""))


def verdict(text: str, client_names: Iterable[str] = ()) -> str:
    """MONEY, WORK or «» when it is Nexus's own."""
    t = text or ""
    client = bool(_CLIENT.search(t)) or title_has_client_name(t, client_names)
    if _money(t) and not _NOT_A_RECORD.search(t):
        if _CLIENT.search(t) and _PAID.search(t):
            return MONEY
        if _OWN.search(t):
            return ""
        if client and _WORK.search(t):
            return MONEY
        if _INCOMING.search(t) and (_SERVICE.search(t) or _SESSION.search(t)):
            return MONEY
        if _SERVICE.search(t) and not _CLIENT.search(t) and not _I_PAID.search(t):
            return MONEY
        return ""
    return WORK if client and _WORK.search(t) else ""
