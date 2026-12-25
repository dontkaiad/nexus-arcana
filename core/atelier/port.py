"""The contract between Nexus and the Atelier. Methods are synchronous (call them through asyncio.to_thread), except the
photo upload. Errors: AtelierUnavailable — it did not answer (never read that as «there is no such thing»);
AtelierRejected — it answered and refused. A write is never retried: after a timeout its outcome is unknown.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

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

    def similar(self, user_id: str, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Things that look like `item` ({name, type, color}): {id, name, state}."""
        raise NotImplementedError

    def card(self, user_id: str) -> Dict[str, Any]:
        """The Atelier section of the Mini App: {total, archived, url}."""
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
        steps: [{id, title, done, situational}], actions, link}. A silent module: the last items of this day with
        `available: False` (none if nothing was ever read)."""
        raise NotImplementedError

    def export_extra(self, user_id: str) -> Optional[Dict[str, Any]]:
        """What the data export must add on top of this database; None when the tables are here."""
        return None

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

    def undo_write(self, user_id: str, write_id: int) -> Dict[str, Any]:
        """The «Отменить» button → {outcome, action?, ref_id?}; outcome is a key of vocab.UNDO_WORDS."""
        raise NotImplementedError

    async def after_undo(self, result: Dict[str, Any]) -> None:
        """The log-group line about an undo; a module of its own writes it itself."""

    def handover(self, conn, user_id: str, kind: str, final: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """A memory-cleanup card sent to the Atelier (`appearance` | `item` | `routine`) → the state its undo needs.
        `conn` is the card's own transaction."""
        raise NotImplementedError

    def revert_handover(self, conn, user_id: str, state: Dict[str, Any]) -> None:
        raise NotImplementedError

    def today_act(self, user_id: str, *, item_id: str, step_id: str, action: str, day: date, key: str,
                  today: date) -> Dict[str, Any]:
        """ADR-0063 act: `done` | `undo` of one step of a day. Saying the same twice changes nothing."""
        raise NotImplementedError

    # ── lifecycle ───────────────────────────────────────────────────────────
    def schedule_jobs(self, scheduler) -> None:
        """Daily jobs Nexus runs for the Atelier; none when it runs them itself."""
