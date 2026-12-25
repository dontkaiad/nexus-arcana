"""The eval of the agent (#552, step C3): the cases hold what ADR-0075 asks for, the metrics count, and nothing is paid
without the flag. No network."""
from __future__ import annotations

import json

import pytest

from evals import agent_eval as ev
from nexus.agent import brain

KNOWN = {"task", "note", "note:arcana", "note:atelier", "buy", "have", "fact", "answer", "old", "ask"}


def test_the_cases_hold_what_was_asked_for():
    cases = ev.cases()
    assert len(cases) >= 150 and len({c["id"] for c in cases}) == len(cases)
    assert {x for c in cases for o in c["want"].split("|") for x in o.split("+")} <= KNOWN
    assert sum(c["group"] == "link" for c in cases) >= 25                       # bare links
    groups = {c["group"] for c in cases}
    assert {"thing", "shop", "no_buy", "voice", "question", "magic", "old"} <= groups
    assert any("подарить" in c["words"] for c in cases) and any("аллергия" in c["words"] for c in cases)
    assert any(c["link"] and c["page"] is None for c in cases) and any("bad.example" in (c["link"] or "") for c in cases)


def _perfect(case):
    tool = {"task": "add_task", "buy": "add_to_list", "have": "add_to_list", "fact": "remember", "old": "leave_to_old",
            "answer": "answer", "ask": "ask"}
    actions = []
    for x in case["want"].split("|")[0].split("+"):
        if x.startswith("note"):
            actions.append({"tool": "add_note", "input": {"to": x.partition(":")[2] or "notes"}})
        else:
            must = ev.ANSWERS.get(case["words"], ([], []))[0]
            actions.append({"tool": tool[x], "input": {"list": x, "text": " ".join(must)}})
    return {"status": "planned", "actions": actions, "cost_usd": 0.001}


def test_right_answers_pass_and_harm_and_loss_are_counted():
    rows = [{"group": c["group"], **ev.judge(c, _perfect(c))} for c in ev.cases()]
    assert ev.totals(rows)["passed"], [r for r in rows if not r["right"]][:3]
    no_buy = next(c for c in ev.cases() if c["group"] == "no_buy")
    assert ev.judge(no_buy, {"actions": [{"tool": "add_to_list", "input": {"list": "buy"}}]})["harm"]
    assert ev.judge(no_buy, {"actions": []})["lost"]
    torn = [{"tool": "add_task", "input": {}}] * 3
    assert ev.judge({"words": "", "want": "task"}, {"actions": torn})["harm"]
    allergy = next(c for c in ev.cases() if c["words"] == "на что у меня аллергия")
    said = {"actions": [{"tool": "answer", "input": {"text": "орехи, и ещё диагноз"}}]}
    assert ev.judge(allergy, said)["bad_answer"]


async def test_a_run_stops_before_its_ceiling(monkeypatch):
    async def plan(user_id, thought, **kw):
        return {"status": "planned", "actions": [], "cost_usd": 0.1}

    monkeypatch.setattr(brain, "plan", plan)
    real = ev.look.run
    got = await ev.run(ev.cases(), ceiling=0.35)
    assert got["spent_usd"] == 0.3 and got["stopped_at_ceiling"] and ev.look.run is real


def test_nothing_is_paid_without_the_flag_or_past_the_month(monkeypatch, tmp_path, capsys):
    async def boom(*a, **k):
        raise AssertionError("a paid call")

    monkeypatch.setattr(brain, "plan", boom)
    monkeypatch.setattr(ev.claude_client, "ask_tools", boom)
    monkeypatch.setattr(ev, "_ledger", lambda: str(tmp_path / "spend.json"))
    assert ev.main([]) == 0 and "no paid call" in capsys.readouterr().out
    assert ev.main(["--run"]) == 2
    assert ev.main(["--run", "--ceiling", "1", "--month-spent", "7.5"]) == 2
    ev.add_local_spend("2026-01", 0.5)
    assert ev.add_local_spend("2026-01", 0.25) == 0.75 and json.loads((tmp_path / "spend.json").read_text())


@pytest.mark.parametrize("model", [ev.HAIKU, ev.SONNET])
def test_the_estimate_is_small_and_dearer_on_sonnet(model):
    cases = ev.cases()
    usd = ev.estimate([ev.rough_first(c) for c in cases], [c["want"] for c in cases], model)
    assert (0 < usd < 0.2) if model == ev.HAIKU else (0.2 < usd < 3)


def test_the_share_is_told_per_kind_and_a_closed_link_costs_no_model():
    rows = [{"group": c["group"], "kind": ev.kind_of(c), **ev.judge(c, _perfect(c))} for c in ev.cases()]
    by = ev.totals(rows)["by_kind"]
    assert {"notes", "links", "tasks", "lists", "facts", "questions"} <= set(by)
    assert all(a == b for a, b in (v.split("/") for v in by.values()))
    closed = next(c for c in ev.cases() if c["link"] and c["page"] is None and not c["words"])
    got = ev.closed_link(ev.thought_of(closed))
    assert got["cost_usd"] == 0 and ev.judge(closed, got)["right"]
    opened = next(c for c in ev.cases() if c["link"] and c["page"] and not c["words"])
    assert ev.closed_link(ev.thought_of(opened)) is None


def test_a_warning_is_not_an_offer():
    assert not ev.offers("клубник", "угости чаем. клубнику она не ест") and not ev.offers("орех", "десерт без орехов")
    assert ev.offers("орех", "испеки пирог с орехами")
