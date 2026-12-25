"""«Plan only»: the scheduled pass over fresh thoughts. Off unless AGENT_PLAN is set: it costs money and changes nothing
the owner sees."""
from __future__ import annotations

import asyncio
import logging
import os

from core import llm_budget
from core.location import get_user_tz
from nexus.repos import pg_inbox_repo as inbox

logger = logging.getLogger("nexus.agent")

EVERY_SECONDS = 30


def enabled() -> bool:
    return os.environ.get("AGENT_PLAN", "").strip().lower() in ("1", "true", "on", "yes")


async def run_once() -> int:
    """Plans the thoughts that are due. Never raises: it runs as a scheduled job."""
    done = 0
    try:
        from nexus.agent import live
        if not enabled() or live.enabled() or not await asyncio.to_thread(llm_budget.agent_may_run):
            return 0
        from nexus.agent import brain
        for thought in await asyncio.to_thread(inbox.claim_for_plan):
            if not await asyncio.to_thread(llm_budget.agent_may_run):
                await asyncio.to_thread(inbox.set_result, thought.user_id, thought.id, None)   # for another day
                continue
            try:
                result = await brain.plan(thought.user_id, thought, tz_offset=await get_user_tz(thought.chat_id))
            except Exception as e:  # noqa: BLE001 — only the class: the text of an error may carry her words
                logger.warning("agent plan failed (%s)", type(e).__name__)
                result = {"mode": "plan", "status": "failed"}
            await asyncio.to_thread(inbox.set_result, thought.user_id, thought.id, result)
            done += 1
    except Exception as e:  # noqa: BLE001
        logger.warning("agent pass failed (%s)", type(e).__name__)
    return done
