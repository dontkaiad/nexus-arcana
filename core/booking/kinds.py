"""The kinds of practice a guest chooses: rows of `booking_meeting_type` for `arcana`, known here by their slug.

The migration that seeds them owns the list of rows; this file owns what a kind becomes in Arcana.
"""
from __future__ import annotations

WORK_CATEGORY = {
    "practice-spread": "🃏 Расклад",
    "practice-ritual": "✨ Ритуал",
    "practice-cleanse": "✨ Ритуал",
    "practice-other": "🗂️ Прочее",
}
DEFAULT_CATEGORY = "🃏 Расклад"        # a booking without a kind, as before the kinds
