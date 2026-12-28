"""The contract between Nexus and the Atelier. Methods are synchronous (call them through asyncio.to_thread), except the
photo upload. Errors: AtelierUnavailable — it did not answer (never read that as «there is no such thing»);
AtelierRejected — it answered and refused. A write is never retried: after a timeout its outcome is unknown.
"""
from __future__ import annotations

from datetime import date
from typing import IO, Any, Dict, List, Optional, Tuple

CANNOT_LOOK = "Сейчас не могу посмотреть в ателье. Спроси чуть позже."


class AtelierError(Exception):
    pass


class AtelierUnavailable(AtelierError):
    def __init__(self, message: str = "the Atelier does not answer", *, sent: bool = False):
        super().__init__(message)
        self.sent = sent                  # True: a write may have reached it (timeout after sending)


class AtelierRejected(AtelierError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class CardError(ValueError):
    """Why a memory-cleanup card could not go to the Atelier or come back: the words the screen shows."""


CARD_UNKNOWN = "Ателье не ответило, и я не знаю, записалось ли. Можно принять ещё раз: второй записи не будет."
CARD_UNAVAILABLE = "Ателье сейчас не отвечает, карточка осталась как была. Попробуй позже."
CARD_REFUSED = "Ателье не приняло эту запись, карточка осталась как была."
CARD_WRITTEN = "Эта карточка уже записана в Ателье, и запись там с тех пор меняли: поправь там."
CARD_MOVED = "Эта запись уже переехала в Ателье: отменить отсюда нельзя, поправь там."
CARD_CHANGED = "Запись в Ателье уже изменена или срок отмены вышел: карточку не трогаю."


class AtelierGateway:
    # ── read ────────────────────────────────────────────────────────────────
    def find_things(self, user_id: str) -> List[Dict[str, Any]]:
        """Owned, wanted and archived things: {id, name, brand, type, color, material, areas, state, availability}."""
        raise NotImplementedError

    def owned(self, user_id: str) -> Dict[str, Any]:
        """What she has, for the Inventory: {available, generated_at, url, items: [{id, name, brand, type, state, availability}]}.
        A silent module: the last list with `available: False`; `generated_at: None` if nothing was ever read."""
        raise NotImplementedError

    def to_buy(self, user_id: str) -> Dict[str, Any]:
        """What is to be bought, for the purchases of Nexus: what ran out or runs out and the urgent wishes. The shape of `owned`."""
        raise NotImplementedError

    def bought(self, user_id: str, item_id: int, *, wish: bool, today: date) -> int:
        """A wish becomes hers, what ran out is in stock again. The id for `undo_write`."""
        raise NotImplementedError

    def similar(self, user_id: str, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Things that look like `item` ({name, type, color}): {id, name, state}."""
        raise NotImplementedError

    def board(self, user_id: str, day: date) -> Dict[str, Any]:
        """The Atelier section of the Mini App (heylark-atelier ADR-0066): {available, generated_at, url, look, attention}, the
        look and the attention as the Atelier gives them; for anyone but its owner an empty one. A silent module: the last
        ones with `available: False`, the look only when it is of `day`; `generated_at: None` if nothing was ever read."""
        raise NotImplementedError

    def summary(self, user_id: str) -> Dict[str, Any]:
        """ADR-0059 bootstrap: {domain, version, counts, lines, note}."""
        raise NotImplementedError

    def search_appearance(self, user_id: str, query: Optional[str], limit: int = 50) -> List[Dict[str, Any]]:
        """ADR-0059 search: {section, label, kind, text, trust}."""
        raise NotImplementedError

    def map(self, user_id: str) -> Dict[str, Any]:
        """The Atelier's piece of the map (ADR-0075, #552): {module, version, available, generated_at, lives, not_here,
        shelves: [{code, title, count}], look: [{code, title}], add: [{code, title}]}. Names and counts, no facts.
        When the module does not answer: the last piece with `available: False` (empty shelves if there is none)."""
        raise NotImplementedError

    def today(self, user_id: str, day: date) -> Dict[str, Any]:
        """ADR-0063 read: {available, generated_at, url, items}; an item of kind `steps` is {id, kind, title, part, time,
        steps: [{id, title, done, situational}], actions, link} and how it stands in the plan, each may be null: card (the
        name of a card of its own), time (HH:MM), minutes, about (`cats`). A silent module: the last items of this day with
        `available: False` (none if nothing was ever read)."""
        raise NotImplementedError

    def plan(self, user_id: str, start: date, days: int) -> Dict[str, Any]:
        """The items of several days in a row, for the week: {available, generated_at, url, days: [{day, items}]}. A silent
        module: the last ones read for these days with `available: False`."""
        raise NotImplementedError

    def export_extra(self, user_id: str) -> Optional[Dict[str, Any]]:
        """The Atelier's own data for the export (its tables are not in this database)."""
        raise NotImplementedError

    def export_photo(self, user_id: str, photo_id: str, sink: IO[bytes]) -> str:
        """The original file of one photo listed in the export into `sink` → its content type."""
        raise NotImplementedError

    # ── write ───────────────────────────────────────────────────────────────
    def write_profile(self, user_id: str, section: str, *, add: Optional[List[str]] = None,
                      remove: Optional[List[str]] = None) -> None:
        """Lines added to and removed from one section of the style profile (exact text)."""
        raise NotImplementedError

    def add_appearance_fact(self, user_id: str, section: str, fact: str) -> Dict[str, str]:
        """One stated entry of a profile section → {section, label}."""
        raise NotImplementedError

    async def create_from_photo(self, user_id: str, values: Dict[str, Any], content: bytes) -> Tuple[Dict[str, Any], bool]:
        """A recognised thing with its photo → (item {id, name}, photo stored)."""
        raise NotImplementedError

    def add_care(self, user_id: str, name: str, *, have: bool, note: str = "", price: Optional[float] = None,
                 priority: Optional[int] = None, expires_on: str = "") -> int:
        """A thing of care: hers (`have`) or a wish (priority 1–3, planned price). The id for `undo_write`."""
        raise NotImplementedError

    def writes(self, user_id: str, before_id: Optional[int], limit: int) -> Dict[str, Any]:
        """What assistants changed in the wardrobe, newest first: {writes, next} (#495)."""
        ...

    def undo_write(self, user_id: str, write_id: int) -> Dict[str, Any]:
        """The «Отменить» button → {outcome, action?, ref_id?}; outcome is a key of vocab.UNDO_WORDS."""
        raise NotImplementedError

    def handover(self, conn, user_id: str, kind: str, final: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """A memory-cleanup card sent to the Atelier (`appearance` | `item` | `routine`) → the state its undo needs.
        `conn` is the card's own transaction."""
        raise NotImplementedError

    def revert_handover(self, conn, user_id: str, state: Dict[str, Any]) -> None:
        raise NotImplementedError

    def board_act(self, user_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """One tap on the board (other | occasion | swap | wear | bought | back) → the board as it is now."""
        raise NotImplementedError

    def today_act(self, user_id: str, *, item_id: str, step_id: str, action: str, day: date, key: str,
                  today: date) -> Dict[str, Any]:
        """ADR-0063 act: `done` | `undo` of one step of a day. Saying the same twice changes nothing."""
        raise NotImplementedError
