"""The one way from Nexus to the cats (#600, stage 4 of #415), after the model of core/atelier.

Today there is one executor, `LocalCats`, over the tables of this database. When the cats move to their own app, a second
executor takes its place and the consumers stay. tests/test_cats_boundary.py fails on an import that goes around.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:  # the executor imports the cats' services, which read Memory, which asks here: import it late
    from core.cats_gate.local import LocalCats

_gateway: Optional["LocalCats"] = None


def gateway() -> "LocalCats":
    global _gateway
    if _gateway is None:
        from core.cats_gate.local import LocalCats
        _gateway = LocalCats()
    return _gateway


def cards_sql(alias: str, user_id: str, params: dict, conn=None) -> str:
    """The owner's cards as a table of a query: `<alias>(id, name, status)`. Fills `params`.

    What SQL of Nexus joins instead of the table `cats`. Rejected cards are in: the caller decides."""
    rows = gateway().cards(user_id, conn=conn)
    params["cat_card_ids"] = [r["id"] for r in rows]
    params["cat_card_names"] = [r["name"] for r in rows]
    params["cat_card_statuses"] = [r["status"] for r in rows]
    return ("unnest(CAST(:cat_card_ids AS bigint[]), CAST(:cat_card_names AS text[]), "
            f"CAST(:cat_card_statuses AS text[])) AS {alias}(id, name, status)")


def hidden_ids(user_id: str) -> List[int]:
    """Cats whose card is removed: their facts are read nowhere."""
    return [r["id"] for r in gateway().cards(user_id) if r["status"] == "rejected"]


def set_gateway(value: Optional["LocalCats"]) -> None:
    global _gateway
    _gateway = value
