"""Случайные сценарии напоминаний (#492). В CI — короткий прогон; длинный:

    SIM_SCENARIOS=10000 SIM_SEED=0 SIM_REPORT=/tmp/sim scripts/test.sh tests/test_reminder_sim.py -n 8 --dist load -q

Повторить один сценарий: ``SIM_SEED=<зерно> SIM_SCENARIOS=1 SIM_CHUNKS=1``.
"""
from __future__ import annotations

import json
import os
from collections import Counter

import pytest

from tests.reminder_sim import World, run_scenario

TOTAL = int(os.environ.get("SIM_SCENARIOS", "24"))
SEED = int(os.environ.get("SIM_SEED", "0"))
CHUNKS = min(int(os.environ.get("SIM_CHUNKS", "1" if TOTAL <= 100 else "200")), max(TOTAL, 1))


_WORLD: list = []                     # один на процесс: роутеры ботов можно подключить только один раз


@pytest.fixture(scope="module", autouse=True)
def _close_world():
    yield
    while _WORLD:
        _WORLD.pop().close()


@pytest.mark.parametrize("chunk", range(CHUNKS))
async def test_random_reminder_scenarios(chunk, _frozen_clock):
    if not _WORLD:
        _WORLD.append(World(_frozen_clock))
    world = _WORLD[0]
    violations, stats, ran = [], Counter(), 0
    for seed in range(SEED + chunk, SEED + TOTAL, CHUNKS):
        scenario = await run_scenario(world, seed)
        violations += scenario.violations
        stats.update(scenario.stats)
        ran += 1
    report = os.environ.get("SIM_REPORT")
    if report:
        os.makedirs(report, exist_ok=True)
        with open(os.path.join(report, f"chunk{chunk}.json"), "w") as f:
            json.dump({"ran": ran, "stats": stats, "violations": [v.__dict__ for v in violations]}, f,
                      ensure_ascii=False)
    first = {}
    for v in violations:
        first.setdefault(v.rule, v)
    assert not violations, f"{dict(Counter(v.rule for v in violations))}\n" + "\n".join(
        f"[{v.rule}] seed={v.seed} {v.detail}" for v in first.values())


async def test_a_zone_change_does_not_ring_the_same_cycle_again(_frozen_clock):
    """#547, seed 8272: a daily reminder at 00:00, the zone moves an hour west in the evening. The stored moment then reads
    as the day before, and the step from it gave the cycle that had already rung: a fourth ring."""
    if not _WORLD:
        _WORLD.append(World(_frozen_clock))
    scenario = await run_scenario(_WORLD[0], 8272)
    assert not scenario.violations, scenario.violations[0].detail
