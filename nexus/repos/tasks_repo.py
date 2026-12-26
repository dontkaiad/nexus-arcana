"""nexus/repos/tasks_repo.py — repository seam for ✅ Задачи (Tasks): the one instance the actions use too."""
from __future__ import annotations

from core.deeds import _repo  # noqa: F401 — handlers and core/deeds read and write the same object
from core.repos.pg_tasks_repo import Task  # noqa: F401 — re-export Task
