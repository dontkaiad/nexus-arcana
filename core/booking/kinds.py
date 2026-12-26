"""What a guest of the practice may book: rows of `booking_meeting_type` for `arcana`, known here by their slug.

Only a consultation: the owner takes no work without a diagnosis first, so works are agreed after it, not booked.
The row is the owner's, written the first time the list is asked for (not by a migration: a freshly migrated database must
stay empty for a restore). A kind switched off (`active`) stays off; a deleted one comes back.
"""
from __future__ import annotations

KINDS = (("practice-consult", "Консультация"),)
# offered before; switched off once, when the consultation appears. Old bookings keep their kind.
RETIRED = ("practice-spread", "practice-ritual", "practice-cleanse", "practice-other")

DEFAULT_TITLE = "консультация"         # a booking without a kind (made in the bot)
WORK_CATEGORY = {
    "practice-spread": "🃏 Расклад",
    "practice-ritual": "✨ Ритуал",
    "practice-cleanse": "✨ Ритуал",
    "practice-other": "🗂️ Прочее",
}
DEFAULT_CATEGORY = "🃏 Расклад"        # a consultation is a diagnosis by the cards
