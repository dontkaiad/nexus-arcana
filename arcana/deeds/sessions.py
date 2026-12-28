"""Readings of the practice: draft, save, «сбылось / не сбылось», take a write back (ADR-0083).

A draft writes nothing: the caller shows it and saves only after a confirmation. Money of a reading is not an action
here: a reading that carries money is taken back by hand, not by «Вернуть».
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from arcana.deeds import reading_parse, works
from arcana.repos import pg_practice_journal as journal
from arcana.repos.clients_repo import ClientsRepo
from arcana.repos.sessions_repo import SessionsRepo

_repo = SessionsRepo()
_clients = ClientsRepo()

SAVED, ALREADY, NO_OWNER, NO_CLIENT, EMPTY, FAILED = "saved", "already", "no_owner", "no_client", "empty", "failed"
SEVERAL = "several"


@dataclass
class Draft:
    outcome: str                                    # SAVED here means «ready to save»
    fields: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Saved:
    outcome: str
    page_id: str = ""
    write_id: int = 0                               # in the journal; 0: nothing to take back

    @property
    def ok(self) -> bool:
        return self.outcome in (SAVED, ALREADY)


async def draft(user_id: str, **fields: Any) -> Draft:
    """The fields of `SessionsRepo.add`. Checked, not written."""
    if not user_id:
        return Draft(NO_OWNER)
    if not any((fields.get(k) or "").strip() for k in ("question", "cards", "interpretation")):
        return Draft(EMPTY)
    if fields.get("client_id") and await _clients.find_by_id(fields["client_id"], user_id=user_id) is None:
        return Draft(NO_CLIENT)
    return Draft(SAVED, fields)


async def preview(user_id: str, data: dict, *, client_id: str, client_name: Optional[str] = None) -> Tuple[Draft, str]:
    """A parsed reading as a checked draft and the card to show before it is saved. No interpretation: that is a paid
    call of its own. Nothing is written."""
    if len(data.get("triplets") or data.get("items") or []) >= 2:
        return Draft(SEVERAL), ""                   # each question is a reading of its own: the caller takes them apart
    got = reading_parse.fields(data)
    cards = reading_parse.canon_cards_str(got["cards_text"], got["deck"]) or got["cards_text"]
    drafted = await draft(
        user_id, title=got["question"], question=got["question"], cards=cards, client_id=client_id,
        bottom_card=reading_parse.canon_card(got["bottom_card"], got["deck"]) or None, area=got["area"],
        deck=got["deck"], amount=got["amount"], paid=got["paid"], payment_source=got["payment_source"],
        session_type="Клиентский" if client_name else "Личный",
    )
    lines = reading_parse.card(question=got["question"], deck=got["deck"], client_name=client_name,
                               cards_text=got["cards_text"], bottom_card=got["bottom_card"])
    return drafted, "\n".join(lines) if drafted.outcome == SAVED else ""


async def save(*, user_id: str, **fields: Any) -> Saved:
    """The same reading of the same owner (client, day, question, cards, deck, theme) is not written twice."""
    if not user_id:
        return Saved(NO_OWNER)
    found = await _repo.record(user_id=user_id, **fields)
    if found is None:
        return Saved(FAILED)
    page_id, write_id = found
    if not write_id:
        return Saved(ALREADY, page_id)
    has_money = fields.get("amount") or fields.get("paid") or fields.get("payment_source")
    return Saved(SAVED, page_id, 0 if has_money else write_id)


async def link_work(user_id: str, page_ids: List[str], client_id: str, title: str) -> Tuple[Optional[str], bool]:
    """Close the client's open work of a reading, or make a done one; both are remembered for «Вернуть»."""
    from core.work_relation import link_practice_record
    closed: List[int] = []
    work_id, created = await link_practice_record("session", page_ids, client_id, "🃏 Расклад", title, user_id, closed)
    if work_id and (created or closed):
        await _repo.note_work(page_ids, work_id, user_id, 0 if created else closed[0])
    return work_id, created


async def verdict(user_id: str, page_id: str, code: str) -> Tuple[bool, int]:
    """«сбылось / не сбылось». (saved, write_id); 0: it already said so."""
    if not user_id:
        return False, 0
    before = await journal.snapshot("sessions", page_id, user_id)
    if not await _repo.set_outcome(page_id, code, user_id):     # only the owner's reading is written
        return False, 0
    if before is None:
        return True, 0
    return True, await journal.changed(user_id, "session_verdict", "sessions", page_id, before, ("outcome_id",))


async def batch(user_id: str, write_ids: List[int]) -> int:
    """The id that «Вернуть» takes for everything one message saved; 0: nothing to take back."""
    if not user_id or not write_ids:
        return 0
    return write_ids[0] if len(write_ids) == 1 else await _repo.note_batch(write_ids, user_id)


async def undo_save(user_id: str, write_id: int) -> Tuple[str, List[str]]:
    """Take back a saved reading or a `batch`. (outcome, removed page ids)."""
    if not user_id:
        return journal.NOT_FOUND, []
    outcome, removed = await _repo.undo_saved(write_id, user_id)
    for page_id in removed:
        done = await _repo.closed_work(page_id, user_id)
        if done:
            await works.undo(user_id, done)                 # the work it closed is open again
    return outcome, removed


async def undo_verdict(user_id: str, write_id: int) -> str:
    return (await journal.undo_change(write_id, user_id, "session_verdict", "sessions"))[0] if user_id else journal.NOT_FOUND
