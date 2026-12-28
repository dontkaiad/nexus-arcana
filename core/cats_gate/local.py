"""What Nexus asks of the cats. Every method is a question another process could answer: plain values in and out.

The cat screen and its API (miniapp/backend/routes/cats.py, cat_health.py) belong to the cats and are not here: they
leave together with the tables.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from core import cat_health, cat_health_chat, sitter_cat_care
from core.repos import pg_cats_repo as repo


class LocalCats:
    def list_cats(self, user_id: str) -> List[Dict[str, Any]]:
        return repo.list_cats(user_id)

    def cards(self, user_id: str, conn=None) -> List[Dict[str, Any]]:
        """Every card, rejected ones too: id, name, status, subject_id."""
        return repo.cards(user_id, conn=conn)

    def set_subject(self, conn, user_id: str, cat_id: int, subject_id: int) -> None:
        """Subjects of Memory (ADR-0058): the backfill writes the card's one inside its own transaction."""
        repo.set_subject(conn, user_id, cat_id, subject_id)
    async def finish_expired_courses(self, owner_tg: int) -> int:
        """Courses of the health records that are over: closed, and their tasks."""
        return await cat_health.finish_expired(owner_tg)

    def get_cat(self, user_id: str, cat_id: int) -> Optional[Dict[str, Any]]:
        return repo.get_cat(user_id, cat_id)

    def cat_names(self, user_id: str) -> List[str]:
        """Names and nicknames of the cats."""
        return repo.cat_names(user_id)

    def resolve_cat(self, user_id: str, mentions: List[str]) -> List[Dict[str, Any]]:
        return repo.resolve_cat(user_id, mentions)

    async def sitter_passports(self, user_id: str, owner_tg: int) -> Dict[str, Any]:
        """What the sitter sees about the cats."""
        return await sitter_cat_care.build(user_id, owner_tg)

    # health said in the chat
    def wants_health(self, text: str, cat_names: List[str]) -> bool:
        return cat_health_chat.wants_health(text, cat_names)

    def health_prompt(self, health: bool) -> str:
        return cat_health_chat.prompt_block(health)

    def validate_health(self, raw: Dict[str, Any], today: date, text: str) -> Any:
        return cat_health_chat.validate(raw, today, text)

    async def store_health(self, owner_tg: int, user_id: str, cat: Dict[str, Any], item: Any, today: date) -> Any:
        return await cat_health_chat.store(owner_tg, user_id, cat, item, today)

    def export(self, user_id: str) -> None:
        return None                      # the cats are in the tables of this database: the export has them already
