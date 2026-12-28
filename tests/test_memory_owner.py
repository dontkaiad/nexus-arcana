"""#367: a memory record by id is read and changed only by its owner; an ownerless one is not found."""
from __future__ import annotations

from unittest.mock import patch

from core.repos.pg_memory_repo import PgMemoryRepo

MINE, THEIRS = "owner-memory-a", "owner-memory-b"


async def test_somebody_elses_fact_is_not_found_and_not_changed():
    repo = PgMemoryRepo()
    with patch("core.repos.pg_memory_repo._spawn_index"):
        mid = await repo.add("Тучка любит коробки", "k", "🐾 Коты", "global", "Тучка", "manual", THEIRS)

        assert await repo.get_by_id(mid, user_id=MINE) is None
        assert await repo.update_fields(mid, fact="подменили", user_id=MINE) is False
        assert await repo.set_current([mid], False, user_id=MINE) == 0
        assert await repo.archive(mid, user_id=MINE) is False
        assert await repo.delete(mid, user_id=MINE) is False

        kept = await repo.get_by_id(mid, user_id=THEIRS)
        assert kept.fact == "Тучка любит коробки" and kept.is_current
        assert await repo.delete(mid, user_id=THEIRS) is True
