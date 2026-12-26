"""core/atelier — the one way Nexus reaches the Atelier, a service of its own (dontkaiad/heylark-atelier): `gateway()`
is the client of its module API.
"""
from __future__ import annotations

from typing import Optional

from core.atelier.port import CANNOT_LOOK, AtelierError, AtelierGateway, AtelierRejected, AtelierUnavailable, CardError

__all__ = ["gateway", "set_gateway", "AtelierError", "AtelierGateway", "AtelierRejected", "AtelierUnavailable"]

_gateway: Optional[AtelierGateway] = None


def gateway() -> AtelierGateway:
    global _gateway
    if _gateway is None:
        from core.atelier.api import ApiAtelier
        from core.config import config
        _gateway = ApiAtelier(config.atelier_api_url, config.atelier_module_read_token,
                              config.atelier_module_write_token, config.atelier_api_owner_user_id,
                              public_url=config.atelier_public_url)
    return _gateway


def set_gateway(value: Optional[AtelierGateway]) -> None:
    """For tests; None makes the next call read the settings again."""
    global _gateway
    _gateway = value
