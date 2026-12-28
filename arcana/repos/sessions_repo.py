"""arcana/repos/sessions_repo.py — domain repository for 🃏 Расклады (Sessions).

Pure PG — no Notion calls. Callers receive plain dataclasses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as _date
from decimal import Decimal
from typing import List, Optional


@dataclass
class TripletEntry:
    id: str
    question: str
    cards: str
    interpretation: str
    deck: str
    session_name: str
    client_id: Optional[str]
    date: str = ""            # "YYYY-MM-DD" or ""
    outcome: str = ""         # PG code: yes/no/partial/unverified
    amount: Decimal = field(default_factory=lambda: Decimal("0"))
    paid: Decimal = field(default_factory=lambda: Decimal("0"))
    category_id: Optional[int] = None  # FK → session_category (#174)
    category_display: str = ""        # emoji + label из session_category, пустая если NULL
    subject_id: Optional[int] = None  # якорь на core.memory.memories.id (#189)
    area: str = ""            # Область
    triplet_summary: str = "" # Саммари / AI_Summary
    session_summary: str = "" # Саммари СОБЫТИЯ — триплеты одной отправки, #162
    theme_summary: str = ""   # Кросс-дневная сводка ТЕМЫ (name, client), #165
    barter_what: str = ""     # Бартер · что
    bottom_card: str = ""     # Дно колоды
    photo_url: Optional[str] = None
    user_id: str = ""  # владелец записи, для ownership-проверок (#108)
    payment_source: Optional[str] = None  # display label «💳 Карта»/«💵 Наличные»/«🔄 Бартер» (#7)
    # #10: обратная связь на плановую Работу (sessions.work_id → works, #151)
    work_id: Optional[str] = None
    work_title: Optional[str] = None
    # #84: связь расклада-просмотра с ритуалом (sessions.ritual_id → rituals)
    ritual_id: Optional[str] = None
    ritual_title: Optional[str] = None


@dataclass
class PrevSessionSnippet:
    date: str
    question: str
    cards: str
    interpretation_excerpt: str


@dataclass
class SessionSearchResult:
    date: str
    theme: str
    category_name: str   # category_display (was spread_name) (#174)
    area_name: str
    cards_short: str


def _pg_repo():
    from arcana.repos.pg_sessions_repo import PgSessionsRepo
    return PgSessionsRepo()


class SessionsRepo:
    async def add(self, *args, **kwargs) -> Optional[str]:
        return await _pg_repo().create(**await self._values(*args, **kwargs))

    async def record(self, **kwargs):
        """`add` once: (session id, journal id), journal id 0 when the same reading is already there."""
        return await _pg_repo().record(**await self._values(**kwargs))

    async def set_outcome(self, session_id: str, outcome_code: str, user_id: str) -> bool:
        return await _pg_repo().set_outcome(session_id, outcome_code, user_id)

    async def note_work(self, session_ids: list, work_id: str, user_id: str, done_write: int = 0) -> None:
        await _pg_repo().note_work(session_ids, work_id, user_id, done_write)

    async def closed_work(self, session_id: str, user_id: str):
        return await _pg_repo().closed_work(session_id, user_id)

    async def undo_saved(self, write_id: int, user_id: str) -> tuple:
        return await _pg_repo().undo_saved(write_id, user_id)

    async def note_batch(self, write_ids: list, user_id: str) -> int:
        return await _pg_repo().note_batch(write_ids, user_id)

    async def _values(
        self,
        date: str,
        question: str = "",
        cards: str = "",
        interpretation: str = "",
        amount: float = 0,
        paid: float = 0,
        session_type: str = "Личный",
        client_id: Optional[str] = None,
        user_id: str = "",
        area: Optional[str] = None,
        deck: Optional[str] = None,
        payment_source: Optional[str] = None,
        title: Optional[str] = None,
        session: Optional[str] = None,
        triplet_summary: Optional[str] = None,
        bottom_card: Optional[str] = None,
        category_id: Optional[int] = None,
        subject_id: Optional[int] = None,
    ) -> dict:
        # Resolve canonical session name for multi-triplet grouping
        session_name = session or ""
        if session_name:
            session_name = await _pg_repo().canonical_session_name(
                session_name, client_id, user_id
            )

        occurred_at: Optional[_date] = None
        if date:
            try:
                occurred_at = _date.fromisoformat(date[:10])
            except ValueError:
                pass

        return dict(
            title=title or question or "Сеанс",
            occurred_at=occurred_at,
            question=question,
            cards=cards,
            interpretation=interpretation,
            triplet_summary=triplet_summary or "",
            bottom_card=bottom_card or "",
            session_name=session_name,
            area=area or "",
            deck=deck or "",
            amount=amount,
            paid=paid,
            session_type=session_type,
            payment_source=payment_source,
            outcome_code="unverified",
            client_id=client_id,
            user_id=user_id,
            category_id=category_id,
            subject_id=subject_id,
        )

    async def prev_for_client(
        self, client_id: str, user_id: str = ""
    ) -> List[PrevSessionSnippet]:
        return await _pg_repo().list_by_client(client_id, user_id)

    async def search(
        self,
        keywords: List[str],
        user_id: str = "",
        limit: int = 10,
    ) -> List[SessionSearchResult]:
        return await _pg_repo().search(keywords, user_id=user_id, limit=limit)

    async def find_by_short_id(
        self, short_id: str, user_id: str = ""
    ) -> Optional[TripletEntry]:
        """short_id = str(pg_id) after PG migration."""
        return await _pg_repo().find_by_id(short_id, user_id)

    async def update_interpretation(
        self, page_id: str, interpretation: str, summary: str, user_id: str) -> None:
        await _pg_repo().update_interpretation(page_id, interpretation, summary, user_id)

    async def update_cards(
        self, page_id: str, cards: str, bottom_card: Optional[str], user_id: str) -> None:
        await _pg_repo().update_cards(page_id, cards, bottom_card, user_id)

    async def archive(self, page_id: str, user_id: str) -> bool:
        return await _pg_repo().archive(page_id, user_id)

    async def set_props(self, session_id: str, user_id: str, **fields) -> bool:
        return await _pg().set_props(session_id, user_id, **fields)

    async def set_photo_url(self, page_id: str, url: str, user_id: str) -> bool:
        return await _pg_repo().set_photo_url(page_id, url, user_id)

    async def set_session_summary(self, page_id: str, summary: str, user_id: str) -> bool:
        return await _pg_repo().set_session_summary(page_id, summary, user_id)

    async def clear_session_summary(
        self, session_name: str, client_id: Optional[str], user_id: str) -> int:
        return await _pg_repo().clear_session_summary(session_name, client_id, user_id)

    async def set_theme_summary(self, page_id: str, summary: str, user_id: str) -> bool:
        return await _pg_repo().set_theme_summary(page_id, summary, user_id)

    async def clear_theme_summary(
        self, session_name: str, client_id: Optional[str], user_id: str) -> int:
        return await _pg_repo().clear_theme_summary(session_name, client_id, user_id)

    async def session_group_exists(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> bool:
        return await _pg_repo().session_group_exists(
            session_name, client_id, user_id
        )

    async def get_mode_category_for_client(self, client_id: str, user_id: str):
        """Mode (category_id, category_code) for client — deterministic anchor (#174)."""
        return await _pg_repo().get_mode_category_for_client(client_id, user_id)

    async def resolve_category_code(self, code: str) -> Optional[int]:
        """Lookup session_category.id by stable code string (#174)."""
        return await _pg_repo().resolve_category_code(code)

    async def set_subject(self, page_ids: List[str], subject_id: int, user_id: str) -> int:
        """Проставить subject_id (якорь core.memory) на список триплетов —
        подтверждено ботом через диалог (#189). Возвращает число обновлённых строк."""
        return await _pg_repo().set_subject(page_ids, subject_id, user_id)

    async def group_subject_id(
        self, session_name: str, client_id: Optional[str], user_id: str
    ) -> Optional[int]:
        """Если у ТЕМЫ (session_name+client, ilike) уже есть подтверждённый
        subject_id на любой строке — вернуть его, чтобы новая отправка
        унаследовала его молча, без повторного вопроса (#189)."""
        return await _pg_repo().group_subject_id(session_name, client_id, user_id)

    async def recent_areas_for_subject(self, subject_id: int, user_id: str, limit: int = 3) -> List[str]:
        """Последние непустые area темы — контекстная подсказка для
        area-классификатора, НЕ анкер (#190)."""
        return await _pg_repo().recent_areas_for_subject(subject_id, user_id, limit)

    async def set_ritual_id(self, page_id: str, ritual_id: str, user_id: str) -> bool:
        """#84: привязать расклад-просмотр к записи ритуала."""
        return await _pg_repo().set_ritual_id(page_id, ritual_id, user_id)
