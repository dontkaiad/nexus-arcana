"""core/atelier — the one way Nexus reaches the Atelier. `gateway()` gives the executor chosen by ATELIER_BACKEND:
`local` (default) — the Atelier code that still lives in this repository; `api` — the module API of the standalone Atelier.
Nothing outside this package and the old Atelier code imports its tables or repos (tests/test_atelier_boundary.py).
"""
from __future__ import annotations

from typing import Optional

from core.atelier.port import CANNOT_LOOK, AtelierError, AtelierGateway, AtelierRejected, AtelierUnavailable, CardError

__all__ = ["gateway", "set_gateway", "AtelierError", "AtelierGateway", "AtelierRejected", "AtelierUnavailable"]

_gateway: Optional[AtelierGateway] = None


def gateway() -> AtelierGateway:
    global _gateway
    if _gateway is None:
        from core.config import config
        if config.atelier_backend == "api":
            from core.atelier.api import ApiAtelier
            _gateway = ApiAtelier(config.atelier_api_url, config.atelier_module_read_token,
                                  config.atelier_module_write_token, config.atelier_api_owner_user_id,
                                  public_url=config.atelier_public_url)
        elif config.atelier_backend == "local":
            from core.atelier.local import LocalAtelier
            _gateway = LocalAtelier()
        else:
            raise RuntimeError("ATELIER_BACKEND is `local` or `api`")
    return _gateway


def set_gateway(value: Optional[AtelierGateway]) -> None:
    """For tests; None makes the next call read the settings again."""
    global _gateway
    _gateway = value
