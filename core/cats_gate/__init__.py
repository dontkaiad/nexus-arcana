"""The one way from Nexus to the cats (#600, stage 4 of #415), after the model of core/atelier.

The executor is chosen by CATS_BACKEND (ADR-0080): `local` (default, the tables of this database), `frozen` (the switch is
going on: reads as local, writes refused) and `api` (the cat app). Consumers stay. tests/test_cats_boundary.py fails on an
import that goes around. A write of the cats made outside the gate asks `check_local_write` first.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

from core.cats_gate.port import CatsError, CatsMoved, CatsMoving, CatsUnavailable

if TYPE_CHECKING:  # the executor imports the cats' services, which read Memory, which asks here: import it late
    from core.cats_gate.api import ApiCats
    from core.cats_gate.local import LocalCats

_gateway: Optional["LocalCats"] = None


def backend() -> str:
    from core.config import config
    return config.cats_backend


def gateway() -> "LocalCats":
    global _gateway
    if _gateway is None:
        chosen = backend()
        if chosen == "api":
            from core.cats_gate.api import ApiCats
            from core.config import config
            _gateway = ApiCats(config.cats_api_url, config.cats_module_read_token, config.cats_module_write_token,
                               config.cats_api_owner_user_id)
        elif chosen == "frozen":
            from core.cats_gate.frozen import FrozenCats
            _gateway = FrozenCats()
        else:
            from core.cats_gate.local import LocalCats
            _gateway = LocalCats()
    return _gateway


def supplies() -> "Optional[ApiCats]":
    """The cat app's supplies (#677). They are born there, so this does not ask CATS_BACKEND: the module settings are
    enough, the switch is not needed. None until they are set."""
    from core.config import config
    settings = (config.cats_api_url, config.cats_module_read_token, config.cats_module_write_token, config.cats_api_owner_user_id)
    if not all(settings):
        return None
    from core.cats_gate.api import ApiCats
    return ApiCats(*settings)


def elsewhere(user_id: str) -> bool:
    """Do this user's cats live in the cat app now? Only the one owner's ever do."""
    from core.config import config
    return backend() == "api" and user_id == config.cats_api_owner_user_id


def writes_away(user_id: str) -> bool:
    """Is a fact of this user about cats not written into the tables here."""
    return backend() == "frozen" or elsewhere(user_id)


def check_local_write() -> None:
    """Before a write into the tables of the cats or their facts here: raises unless this database still holds them."""
    chosen = backend()
    if chosen == "frozen":
        raise CatsMoving()
    if chosen == "api":
        raise CatsMoved()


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
    """Cats whose facts here are read nowhere: a removed card; with the cats in their app, every cat (the rows are stale)."""
    away = elsewhere(user_id)
    return [r["id"] for r in gateway().cards(user_id) if away or r["status"] == "rejected"]


def moved_category(user_id: str) -> str:
    """The category of the facts about all cats once they live in the app; "" while they are read here."""
    return "🐾 Коты" if elsewhere(user_id) else ""


def set_gateway(value: Optional["LocalCats"]) -> None:
    global _gateway
    _gateway = value
