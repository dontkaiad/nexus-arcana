"""The one way to the actions of the practice (ADR-0083), after the model of core/cats_gate.

Today the executor is the tables of this database (core/arcana_gate/local.py). When Arcana moves to its repository
(#415) the executor becomes a client of its API, and callers stay. tests/test_arcana_gate_boundary.py fails on an import
of arcana.deeds that goes around.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from core.arcana_gate.local import LocalPractice

_gateway: Optional["LocalPractice"] = None


def gateway() -> "LocalPractice":
    global _gateway
    if _gateway is None:
        from core.arcana_gate.local import LocalPractice
        _gateway = LocalPractice()
    return _gateway
