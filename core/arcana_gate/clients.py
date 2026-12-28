"""The door to the clients of the practice (core/arcana_gate): today the tables of this database."""
from __future__ import annotations

from arcana.deeds.clients import change, changed, create, find, get, similar, snapshot, undo

__all__ = ["change", "changed", "create", "find", "get", "similar", "snapshot", "undo"]
