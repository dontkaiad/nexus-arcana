"""The one way from Nexus to the cats (#600, stage 4 of #415), after the model of core/atelier.

Today there is one executor, `LocalCats`, over the tables of this database. When the cats move to their own app, a second
executor takes its place and the consumers stay. tests/test_cats_boundary.py fails on an import that goes around.
"""
from __future__ import annotations

from typing import Optional

from core.cats_gate.local import LocalCats

_gateway: Optional[LocalCats] = None


def gateway() -> LocalCats:
    global _gateway
    if _gateway is None:
        _gateway = LocalCats()
    return _gateway


def set_gateway(value: Optional[LocalCats]) -> None:
    global _gateway
    _gateway = value
