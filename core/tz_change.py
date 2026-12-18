"""core/tz_change.py — the ONE way to change the owner's time zone (docs/specs/TIMEZONE.md).

The bot text («я в Уфе»), `/tz` of both bots and the Mini App «set city» all end here, so they give the same result:

  1. the zone and the city are written by `core.location.set_user_location` (one writer) — to every telegram account
     of the owner, because the zone belongs to the person and the series of the owner are read in one zone;
  2. rows are re-based in PostgreSQL: a one-off task/work keeps its MOMENT, a recurring one keeps its LOCAL CLOCK,
     an all-day date keeps its DAY (`rebase_tz` of the two repos);
  3. the live APScheduler jobs of this process are re-armed from PostgreSQL (the other bot picks the change up in its
     periodic re-arm, ≤ 90 s: jobs are instants, only the series bases moved).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from core.location import get_user_tz, set_user_location

logger = logging.getLogger("core.tz_change")


@dataclass
class TzChange:
    old: int
    new: int
    recurring_moved: int = 0

    @property
    def changed(self) -> bool:
        return self.old != self.new


def _plural(n: int, one: str, few: str, many: str) -> str:
    last, last100 = n % 10, n % 100
    if last == 1 and last100 != 11:
        return one
    if 2 <= last <= 4 and not 12 <= last100 <= 14:
        return few
    return many


def tz_change_reply(res: TzChange) -> str:
    """The short answer after a move. Nothing changed → just the zone."""
    zone = f"UTC{res.new:+d}"
    if not res.changed:
        return f"Пояс {zone}, без изменений."
    n = res.recurring_moved
    if n == 0:
        tail = "повторяющихся нет."
    else:
        tail = f"{n} {_plural(n, 'повтор переставлен', 'повтора переставлено', 'повторов переставлено')} по местным часам."
    return f"Пояс {zone}. Разовые остались в те же моменты, {tail}"


async def change_user_tz(
    tg_id: int, *, offset: int, city: Optional[str] = None, user_id: str = "",
) -> TzChange:
    """Set the owner's zone to `offset` (whole hours) and move their data by the rule above. `city` goes to the weather.

    Callers decide WHETHER the zone is known; this function never guesses one: it takes a resolved offset only."""
    from core.user_manager import get_tg_ids_for_user, get_user_id

    old = await get_user_tz(tg_id)
    user_id = user_id or (await get_user_id(tg_id)) or ""

    await set_user_location(tg_id, offset=offset, city=city, user_id=user_id)
    for other in await get_tg_ids_for_user(user_id):
        if other != tg_id:
            await set_user_location(other, offset=offset, user_id=user_id)

    res = TzChange(old=old, new=offset)
    if not res.changed or not user_id:
        return res

    from arcana.repos.pg_works_repo import PgWorksRepo
    from nexus.repos.pg_tasks_repo import PgTasksRepo

    res.recurring_moved = await PgTasksRepo().rebase_tz(user_id, old, offset)
    res.recurring_moved += await PgWorksRepo().rebase_tz(user_id, old, offset)
    logger.info("tz change %s→%s: %d recurring moved", old, offset, res.recurring_moved)
    await _rearm_jobs()
    return res


async def _rearm_jobs() -> None:
    """Re-arm the live jobs of THIS process from PostgreSQL (idempotent: `replace_existing`). A flow that is not
    running here (the other bot) is skipped by `restore` itself."""
    flows = []
    try:
        from nexus.handlers.tasks import _flow as nexus_flow
        flows.append(nexus_flow)
    except Exception as e:
        logger.warning("tz change: nexus flow unavailable: %s", e)
    try:
        from arcana.reminder_adapter import arcana_reminder_flow
        flows.append(arcana_reminder_flow)
    except Exception as e:
        logger.warning("tz change: arcana flow unavailable: %s", e)
    for flow in flows:
        try:
            if flow.ready:
                await flow.restore(periodic=True)
        except Exception as e:
            logger.warning("tz change: re-arm failed: %s", e)
