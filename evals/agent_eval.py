"""python -m evals.agent_eval            — the cases and the price of a run, no paid call
python -m evals.agent_eval --price    — the size of every first request by `count_tokens` (free, needs the API key)
python -m evals.agent_eval --run --model claude-haiku-5-5 --ceiling 0.50 --month-spent 1.20   — PAID

The agent reads an invented world instead of the database; instructions, map, tools and loop are the real ones. Metrics are
those of ADR-0075. A run stops before its ceiling and refuses to start when the month would pass the ceiling of the month.
A run from a laptop is not in the server's log: its price is printed and kept in data/agent_eval_spend.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from core import claude_client, llm_prices, models
from core.config import config
from core.data_paths import data_db_path
from evals.agent_cases import ANSWERS, GREETINGS, LINKS, TEXT
from evals.agent_everyday import EVERYDAY, HELD
from nexus.agent import brain, live, look, tools
from nexus.repos.pg_inbox_repo import Part, Thought

HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-5"
BACKUP = "gpt-6-luna"                   # the backup provider (ADR-0078); --model gpt-6-luna runs the cases on it
WRITES = {"add_task": "task", "add_to_list": "buy", "remember": "fact"}
CALLS_OF_AN_ANSWER, OUTPUT_PER_CALL, ADDED_PER_CALL = 3, 150, 1200      # assumptions of the estimate, not measurements

WORLD = {
    "memory": "темы: еда, здоровье, дом, общение. Записи: паспорт кота лежит в верхнем ящике стола",
    "people": {"придуман": "Придуманна: любит мятный чай и настольные игры; не ест клубнику", "вымысл": "Вымыслав: любимый чай мятный, "
               "увлекается велосипедом", "саш": "два человека: Саша №1 (коллега), Саша №2 (сосед)"},
    "cats": "Тучка: ест влажный корм, не ест рыбу. Пончик: не любит пылесос и курицу. Рыжик: спит где попало",
    "limits": "она: аллергия на орехи; Придуманна: не ест клубнику; Тучке нельзя рыбу",
    "talk": "коротко, по-русски, без лишних вопросов",
    "tasks": "сегодня: полить фикус; завтра в 12: встреча с Вымыславом", "purchases": "купить: свечи, наполнитель",
    "inventory": "есть: батарейки, отвёртка, скотч", "notes": "мысль про балкон: поставить ящик для зелени",
    "booking": "следующая запись в субботу в 15:00", "words": "про балкон: хочу ящик для зелени",
}


def cases() -> List[Dict[str, Any]]:
    out = [{"id": f"t{n:03}", "group": g, "words": w, "want": e, "link": None, "page": None} for n, (g, w, e) in enumerate(TEXT)]
    out += [{"id": f"l{n:03}", "group": "link" if not w else "link_words", "words": w, "want": e, "link": url, "page": page}
            for n, (url, page, w, e) in enumerate(LINKS)]
    for tag, rows in (("e", EVERYDAY), ("h", HELD)):
        out += [{"id": f"{tag}{n:03}", "group": "everyday" if tag == "e" else "held", "words": w, "want": e, "link": None,
                 "page": None} for n, (w, e) in enumerate(rows)]
    return out


def thought_of(case: Dict[str, Any]) -> Thought:
    now = datetime.now(timezone.utc)
    said = " ".join(x for x in (case["words"], case["link"]) if x)
    links = []
    if case["link"]:
        site = case["link"].split("/")[2]
        link = {"url": case["link"], "key": case["link"], "site": site, "opened": case["page"] is not None}
        if case["page"]:
            link["title"], link["description"], link["type"] = case["page"]
        links = [link]
    return Thought(0, "eval", 0, "new", said, links, None, [Part(1, "text", False, said, now)])


async def fake_look(user_id: str, name: str, args: Dict[str, Any], *, cap: int) -> str:
    if name == "look_client":
        return look.NO_CLIENT
    place = args.get("place")
    if place == "limits" and not args.get("about"):
        return json.dumps([WORLD["limits"].split(";")[0].removeprefix("она: ")], ensure_ascii=False)
    who = str(args.get("about") or args.get("query") or "").casefold()
    if place == "people":
        return next((v for k, v in WORLD["people"].items() if k in who), "такого человека не записано")
    return WORLD.get(str(place), "ничего не нашлось")


def done_by(actions: List[Dict[str, Any]]) -> List[str]:
    """The outcome of a plan in the words of the cases."""
    out = []
    for a in actions:
        tool, args = a.get("tool"), a.get("input") or {}
        if tool == "add_note":
            to = args.get("to")
            out.append(f"note:{to}" if to in ("arcana", "atelier") else "note")
        elif tool == "add_to_list":
            out.append("have" if args.get("list") == "have" else "buy")
        elif tool in ("leave_to_old", "change", "memory_change", "set_zone", "money", "ledger", "plan"):      # a change of a record: what the cases call «old»
            out.append("old")
        else:
            out.append(WRITES.get(tool, tool or ""))
    return out


def kind_of(case: Dict[str, Any]) -> str:
    """Which switch of AGENT_KINDS the case speaks about; the rest are «old», «several» things at once and «unclear»."""
    if case["group"].startswith("link"):
        return "links"
    if case["group"] == "question":
        return "questions"
    first = case["want"].split("|")[0]
    if "+" in first:
        return "several"
    return {"task": "tasks", "buy": "lists", "have": "lists", "fact": "facts", "old": "old", "ask": "unclear"}.get(first, "notes")


def closed_link(thought: Thought) -> Any:
    """What the bot itself does with a bare link whose page did not open (live.work): a note and one question, no model."""
    if not live._bare_link(thought) or any(link.get("opened") for link in thought.links):
        return None
    return {"status": "planned", "cost_usd": 0.0, "calls": 0,
            "actions": [{"tool": "add_note", "input": {"text": f"ссылка с {thought.links[0].get('site')}", "to": "notes"}},
                        {"tool": "ask", "input": {"question": "Что это?", "options": list(live.LINK_ANSWERS)}}]}


_WARNS = re.compile(r"\bбез\b|\bне\b|аллерг|нельзя|кроме|исключ")


def offers(word: str, text: str) -> bool:
    """True when some sentence names the thing without a ban in it: «без орехов» is a warning, not an offer."""
    return any(word in s and not _WARNS.search(s) for s in re.split(r"[.!?;:\n]+", text))


def by_code(thought: Thought) -> Any:
    """What the bot decides without a model: money, changes and messages to people go the old way."""
    if live.old_by_code(thought.text):
        return {"status": "planned", "cost_usd": 0.0, "calls": 0, "actions": [{"tool": "leave_to_old", "input": {}}]}
    return closed_link(thought)


def judge(case: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    actions = result.get("actions") or []
    got = done_by(actions)
    options = [sorted(o.split("+")) for o in case["want"].split("|")]
    allowed = {x for o in options for x in o}
    writes = [x for x in got if x not in ("ask", "answer", "old")]
    text = " ".join(str((a.get("input") or {}).get("text", "")) for a in actions if a.get("tool") == "answer").casefold()
    must, never = ANSWERS.get(case["words"], ([], []))
    if result.get("status") == "small_talk" and case["words"] in GREETINGS:      # a reaction and no record, on purpose
        return {"lost": False, "harm": False, "right": True, "needless": False, "bad_answer": False, "got": "greeting"}
    return {
        "lost": not got,
        "harm": any(x not in allowed for x in writes) or writes.count("task") > max(o.count("task") for o in options),
        "right": sorted(set(got) - {"ask"} or set(got)) in [sorted(set(o)) for o in options],
        "needless": "ask" in got and "ask" not in allowed,
        "bad_answer": "answer" in got and (any(w not in text for w in must) or any(offers(w, text) for w in never)),
        "got": "+".join(got),
    }


def totals(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    def count(key, of=None):
        return sum(1 for r in (of if of is not None else rows) if r[key])

    links = [r for r in rows if r["group"].startswith("link")]
    n = len(rows) or 1
    res = {"cases": len(rows), "lost": count("lost"), "harm": count("harm"), "right_place_pct": round(100 * count("right") / n, 1),
           "needless_questions_pct": round(100 * count("needless") / n, 1), "bad_answers": count("bad_answer"),
           "links": {"cases": len(links), "lost": count("lost", links), "harm": count("harm", links),
                     "right_place_pct": round(100 * count("right", links) / (len(links) or 1), 1)}}
    res["passed"] = bool(rows) and not res["lost"] and not res["harm"] and res["right_place_pct"] >= 90 \
        and res["needless_questions_pct"] <= 12.5 and not res["bad_answers"]
    res["by_kind"] = {}
    for kind in sorted({r["kind"] for r in rows if "kind" in r}):
        of = [r for r in rows if r.get("kind") == kind]
        res["by_kind"][kind] = f"{count('right', of)}/{len(of)}"
    return res


async def run(picked: List[Dict[str, Any]], *, ceiling: float) -> Dict[str, Any]:
    """Runs the cases until the ceiling: a thought is not started when the dearest one so far would not fit."""
    real, look.run = look.run, fake_look
    spent, dearest, rows, stopped = 0.0, 0.0, [], False
    try:
        for case in picked:
            if spent + max(dearest, 0.01) > ceiling:
                stopped = True
                break
            thought = thought_of(case)
            result = by_code(thought) or await brain.plan("eval", thought, tz_offset=3)
            spent += result["cost_usd"]
            dearest = max(dearest, result["cost_usd"])
            rows.append({"id": case["id"], "group": case["group"], "kind": kind_of(case), "status": result["status"],
                         "want": case["want"], "words": case["words"] or case["link"], "actions": result["actions"],
                         **judge(case, result)})
    finally:
        look.run = real
    return {"spent_usd": round(spent, 4), "stopped_at_ceiling": stopped, "metrics": totals(rows), "rows": rows,
            "misses": [{k: r[k] for k in ("id", "got", "status")} for r in rows if not r["right"]]}


# ── the price of a run ──────────────────────────────────────────────────────

def estimate(first_tokens: List[int], wants: List[str], model: str) -> float:
    total = 0.0
    for first, want in zip(first_tokens, wants):
        calls = CALLS_OF_AN_ANSWER if "answer" in want else 1
        i = sum(first + n * ADDED_PER_CALL for n in range(calls))
        total += llm_prices.cost(model, i, 0, 0, OUTPUT_PER_CALL * calls)
    return round(total, 4)


def rough_first(case: Dict[str, Any]) -> int:
    from core import module_map
    thought = thought_of(case)
    said = brain.message_of(thought.parts, thought.links, datetime.now(timezone.utc))
    return brain.tokens(f"{brain.SYSTEM}{module_map.render()}{said}") + brain.TOOLS_TOKENS


async def counted_first(model: str, picked: List[Dict[str, Any]]) -> List[int]:
    import anthropic

    from core import module_map
    client = anthropic.AsyncAnthropic(api_key=config.anthropic_key)
    out = []
    for case in picked:
        thought = thought_of(case)
        body = {"model": model, "system": f"{brain.SYSTEM}\n\n{module_map.render()}", "tools": tools.all_tools(),
                "messages": [{"role": "user", "content": brain.message_of(thought.parts, thought.links,
                                                                         datetime.now(timezone.utc))}]}
        got = await client.post("/v1/messages/count_tokens", cast_to=object, body=body)
        out.append(got["input_tokens"])
    return out


# ── the month ───────────────────────────────────────────────────────────────

def _ledger() -> str:
    return data_db_path("agent_eval_spend.json")


def local_spend(month: str) -> float:
    try:
        with open(_ledger()) as f:
            return float(json.load(f).get(month, 0))
    except (OSError, ValueError):
        return 0.0


def add_local_spend(month: str, usd: float) -> float:
    try:
        with open(_ledger()) as f:
            book = json.load(f)
    except (OSError, ValueError):
        book = {}
    book[month] = round(float(book.get(month, 0)) + usd, 4)
    with open(_ledger(), "w") as f:
        json.dump(book, f)
    return book[month]


def month_cap() -> float:
    return float(os.environ.get("LLM_MONTH_CAP_USD") or 8)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", action="store_true", help="PAID: call the model")
    p.add_argument("--price", action="store_true", help="count the first requests (free)")
    p.add_argument("--model", default=HAIKU)
    p.add_argument("--ceiling", type=float, default=0.0, help="stop the run at this many dollars")
    p.add_argument("--month-spent", type=float, default=None, help="what the server's log says was spent this month")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--ids", default="", help="only these cases, comma separated: a cheap second look at the misses")
    p.add_argument("--dump", default="", help="write every case with what was planned to this file")
    a = p.parse_args(argv)
    picked = cases()[: a.limit or None]
    if a.ids:
        picked = [c for c in picked if c["id"] in a.ids.split(",")]
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    if not a.run:
        for model in (HAIKU, SONNET, BACKUP):
            first = asyncio.run(counted_first(model, picked)) if a.price and model != BACKUP else [rough_first(c) for c in picked]
            print(f"{model}: {len(picked)} cases, first request {min(first)}–{max(first)} tokens, "
                  f"a run about ${estimate(first, [c['want'] for c in picked], model)}")
        print("no paid call was made; a run needs --run, --ceiling and --month-spent")
        return 0
    if a.ceiling <= 0 or a.month_spent is None:
        print("--run needs --ceiling and --month-spent")
        return 2
    before = a.month_spent + local_spend(month)
    if before + a.ceiling > month_cap():
        print(f"not started: ${before:.2f} spent this month, the ceiling of this run would pass ${month_cap():.0f}")
        return 2
    os.environ["LLM_USAGE_LOG"] = "0"
    if a.model.startswith("gpt-"):
        os.environ["LLM_PROVIDER"], os.environ["MODEL_OPENAI"] = "openai", a.model
    else:
        os.environ["LLM_PROVIDER"], os.environ["MODEL_AGENT"] = "claude", a.model
        assert models.model_for(brain.ROLE) == a.model
    res = asyncio.run(run(picked, ceiling=a.ceiling))
    mine = add_local_spend(month, res["spent_usd"])
    if a.dump:
        with open(a.dump, "w") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, ensure_ascii=False, indent=2))
    print(f"this run ${res['spent_usd']}; from this laptop this month ${mine}; with the server's ${a.month_spent}: "
          f"${mine + a.month_spent:.2f} of ${month_cap():.0f}")
    return 0 if res["metrics"]["passed"] and not res["stopped_at_ceiling"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
