"""The kinds of practice a guest chooses: rows of `booking_meeting_type` for `arcana`, known here by their slug.

They are the owner's rows, written the first time the list is asked for (not by a migration: a freshly migrated database
must stay empty for a restore). A kind switched off (`active`) stays off; a deleted one comes back.
"""
from __future__ import annotations

KINDS = (("practice-spread", "Расклад"), ("practice-ritual", "Ритуал"),
         ("practice-cleanse", "Чистка"), ("practice-other", "Другое"))

WORK_CATEGORY = {
    "practice-spread": "🃏 Расклад",
    "practice-ritual": "✨ Ритуал",
    "practice-cleanse": "✨ Ритуал",
    "practice-other": "🗂️ Прочее",
}
DEFAULT_CATEGORY = "🃏 Расклад"        # a booking without a kind, as before the kinds
