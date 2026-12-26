"""core/llm_fallback.py — when a call may go to the backup provider, and which one (ADR-0078).

Claude is the main provider. A call reaches another one only inside `allowed()`: the area is opened by the Nexus agent, so
Arcana, readings, budget and photos stay on Claude without saying anything. A thought that has seen a client's data is
kept at home (`keep_home`), and after the first write of a thought the provider does not change (`Scope.written`).

`LLM_PROVIDER` in .env: claude (default) | auto | openai.

A third provider is one more module with `NAME`, `configured()` and `turn(...)`, added to `BACKUPS`.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

import anthropic

from core import llm_health, llm_openai, models

logger = logging.getLogger("core.llm_fallback")

AUTO, CLAUDE, OPENAI = "auto", "claude", "openai"
BACKUPS = (llm_openai,)                       # tried in this order; only the first configured one is used today
BACKUP_ROLES = ("agent", "parse")             # what the agent needs to write a task or a purchase
# how long Claude is left alone before the next real call tries it again, by what went wrong
PAUSE_SEC = {"api": 5 * 60, "billing": 30 * 60, "auth": 30 * 60}
_KV_UID, _KV_KIND, _KV_TTL = 0, "llm_backup", 30 * 24 * 3600
_WHY = {"api": "Claude не отвечает", "billing": "на Claude кончился баланс", "auth": "ключ Claude отклонён"}
_tasks: set = set()


@dataclass
class Scope:
    home_only: bool = False      # a client's data is in the conversation: Claude only
    written: bool = False        # something of this thought is on record
    on_backup: bool = False      # this thought is already talking to the backup


_scope: contextvars.ContextVar[Optional[Scope]] = contextvars.ContextVar("llm_fallback_scope", default=None)


@contextmanager
def allowed(*, home_only: bool = False, on_backup: bool = False) -> Iterator[Scope]:
    """The area of one thought. Inside an open area the same one is used."""
    outer = _scope.get()
    if outer is not None:
        outer.home_only, outer.on_backup = outer.home_only or home_only, outer.on_backup or on_backup
        yield outer
        return
    scope = Scope(home_only=home_only, on_backup=on_backup)
    token = _scope.set(scope)
    try:
        yield scope
    finally:
        _scope.reset(token)


def keep_home() -> None:
    scope = _scope.get()
    if scope:
        scope.home_only = True


def on_backup() -> bool:
    scope = _scope.get()
    return bool(scope and scope.on_backup)


def mode() -> str:
    value = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    return value if value in (AUTO, OPENAI) else CLAUDE


def backup_for(role: str):
    """The provider this call may go to, or None."""
    scope = _scope.get()
    if scope is None or scope.home_only or role not in BACKUP_ROLES or mode() == CLAUDE:
        return None
    return next((p for p in BACKUPS if p.configured()), None)


def _state() -> Optional[dict]:
    from core import pending_kv
    try:
        return pending_kv.get(_KV_UID, _KV_KIND, ttl=_KV_TTL)
    except Exception as e:  # noqa: BLE001
        logger.warning("backup state not read (%s)", type(e).__name__)
        return None


def skip_claude(now: Optional[float] = None) -> bool:
    """True when this call should not try Claude first."""
    scope = _scope.get()
    if mode() == OPENAI or (scope and scope.on_backup):
        return True
    state = _state()
    return bool(state and (now or time.time()) < state.get("until", 0) and not (scope and scope.written))


def switch_reason(exc: BaseException) -> Optional[str]:
    """'billing' | 'auth' | 'api' when Claude is not available; None when the request itself was at fault (a bug)."""
    kind = llm_health.classify_error(exc)
    if kind:
        return kind
    if isinstance(exc, (anthropic.RateLimitError, anthropic.APIConnectionError)):
        return "api"
    status = getattr(exc, "status_code", None)
    return "api" if isinstance(status, int) and status >= 500 else None


def may_switch() -> bool:
    scope = _scope.get()
    return bool(scope and (scope.on_backup or not scope.written))


def claude_down() -> bool:
    """True while Claude is left alone after a failure: the old way, which knows Claude only, would not understand."""
    state = _state()
    return mode() == AUTO and bool(state and time.time() < state.get("until", 0))


def used_backup(provider, reason: Optional[str] = None, failed_model: str = "") -> None:
    """The backup answered. With a reason Claude has just failed: it is left alone for a while, and the owner is told once."""
    scope = _scope.get()
    if scope:
        scope.on_backup = True
    if not reason:
        return
    from core import pending_kv
    was = _state()
    until = time.time() + PAUSE_SEC.get(reason, PAUSE_SEC["api"])
    try:
        pending_kv.save(_KV_UID, _KV_KIND, {"until": until, "since": (was or {}).get("since") or time.time(),
                                            "model": failed_model}, ttl=_KV_TTL)
    except Exception as e:  # noqa: BLE001
        logger.warning("backup state not saved (%s)", type(e).__name__)
    if not was:
        _alert("🟠", f"Агент перешёл на запасную модель ({provider.NAME})", f"{_WHY.get(reason, reason)}; вернётся сам")


def claude_ok(model: str) -> None:
    """Claude answered. Only the model that failed, or the agent's own, ends the backup: another one working says nothing."""
    if mode() != AUTO:
        return
    state = _state()
    if not state or model not in (state.get("model"), models.model_for("agent")):
        return
    from core import pending_kv
    try:
        pending_kv.delete(_KV_UID, _KV_KIND)
    except Exception as e:  # noqa: BLE001
        logger.warning("backup state not cleared (%s)", type(e).__name__)
        return
    _alert("🟢", "Агент вернулся на Claude", "запасная модель больше не нужна")


def _alert(emoji: str, title: str, body: str) -> None:
    from core import ops_alert
    try:
        task = asyncio.get_running_loop().create_task(ops_alert.send_alert("nexus", emoji, "модели", title, body))
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
