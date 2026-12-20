"""tests/test_memory_repeats.py — repeated statements across Memory (ADR-0056): splitting, the check of new writes,
the run, accept / reject / undo. All names and facts are fictional; embeddings and the model are faked, no network."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, text

from core import memory_dedup as dedup
from core import memory_repeats as repeats
from core.db import get_engine
from core.rag import _vec_literal
from core.repos import pg_memory_repeats_repo as repo
from core.repos.memories_table import memories
from core.repos.people_tables import people
from tests._people_helpers import insert_person

MARK = "test-repeats-user"
TEA, VACUUM, SEA = "чай", "пылесос", "море"


def _clean():
    with get_engine().begin() as c:
        for table in ("memory_clusters", "memory_statements", "mcp_memory_writes", "memory_cleanup_groups"):
            c.exec_driver_sql(f"DELETE FROM {table} WHERE user_id = %s", (MARK,))
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.execute(delete(people).where(people.c.user_id == MARK))


@pytest.fixture(autouse=True)
def env():
    _clean()
    yield
    _clean()


def vec(value: str):
    """One axis per topic word: the same topic → cosine 1, different → 0."""
    v = [0.0] * 1024
    v[next((i for i, w in enumerate((TEA, VACUUM, SEA), 1) if w in value.lower()), 0)] = 1.0
    return v


def embed(texts):
    return [vec(t) for t in texts]


def person(name="Саша Пончик", **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(MARK, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, pid)
    return pid


def fact(pid, value, status="confirmed", source="manual", embedded=True):
    with get_engine().begin() as c:
        fid = c.execute(memories.insert().values(
            fact_text=value, key_name="", category="🛒 Предпочтения", user_id=MARK, person_id=pid,
            related_to="Саша Пончик", review_status=status, source=source).returning(memories.c.id)).scalar_one()
        if embedded:
            c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                      {"e": _vec_literal(vec(value)), "i": fid})
    return fid


def row(fid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE id = :i"), {"i": fid}).one()


def rows():
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar_one()


def judge(verdict, seen=None):
    """A model that gives `verdict` for every new statement against the first old record shown under it."""
    async def ask(system, user):
        if seen is not None:
            seen.append(user)
        out, n = [], 0
        for block in user.split("\n\n"):
            n += 1
            ids = [line.split()[1].rstrip(":") for line in block.splitlines() if line.strip().startswith("id ")]
            if ids and verdict != "new":
                out.append({"n": n, "verdict": verdict, "id": int(ids[0])})
        return json.dumps(out)
    return ask


# ── statements ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,parts", [
    ("любит чай", ["любит чай"]),
    ("любит чай; боится пылесоса.", ["любит чай", "боится пылесоса"]),
    ("Любит чай. Боится пылесоса", ["Любит чай", "Боится пылесоса"]),
    ("пьёт чай (чёрный; без сахара)", ["пьёт чай (чёрный; без сахара)"]),
    ("живёт на ул. Ромашковой", ["живёт на ул. Ромашковой"]),
    ("", []),
])
def test_split_by_code(value, parts):
    assert repeats.split(value) == parts


def test_the_models_parts_must_add_and_lose_nothing():
    source = "любит крепкий чай и не пьёт кофе"
    assert dedup.faithful(["любит крепкий чай", "не пьёт кофе"], source)
    assert not dedup.faithful(["любит крепкий чай", "пьёт кофе"], source)                  # the negation is gone
    assert not dedup.faithful(["любит крепкий чай", "не пьёт кофе по утрам"], source)      # words from nowhere
    assert not dedup.faithful(["любит чай", "не пьёт кофе"], source)                       # a word is lost
    assert dedup.canonical_of("любит чай", "любит крепкий чай", []) == "любит крепкий чай"   # nothing of the seed is lost
    assert dedup.canonical_of("крепкий чай любит", "любит крепкий чай", []) == "крепкий чай любит"
    assert dedup.canonical_of("обожает чай", "любит чай", []) == "любит чай"


# ── the check of a new write ─────────────────────────────────────────────────

def check(pid, value, ask, **kw):
    return asyncio.run(repeats.check(MARK, value, person_id=pid, embed=embed, ask=ask, **kw))


def test_the_check_tells_same_close_and_new():
    pid = person()
    old = fact(pid, "любит зелёный чай")
    assert check(pid, "Любит зелёный чай!", judge("new")).fact_id == old          # the same words need no model
    same = check(pid, "обожает зелёный чай", judge("same"))
    assert (same.kind, same.fact_id, same.text) == ("same", old, "любит зелёный чай")
    assert check(pid, "любит чай с мятой", judge("close")).kind == "close"
    assert check(pid, "не любит зелёный чай", judge("same")).kind == "close"      # a negation is never «the same»
    assert check(pid, "пьёт чай в 7 утра", judge("same")).kind == "close"         # nor another number
    assert check(pid, "боится пылесоса", judge("same")).kind == "new"             # nothing near: the model is not asked
    assert check(pid, "обожает зелёный чай", judge("same"), category="💰 Лимит").kind == "new"


def test_a_failed_check_lets_the_write_go_on():
    pid = person()
    fact(pid, "любит зелёный чай")

    async def broken(system, user):
        raise RuntimeError("model is down")

    assert check(pid, "обожает зелёный чай", broken).kind == "new"


def test_one_repeated_and_one_new_statement_is_close():
    pid = person()
    fact(pid, "любит зелёный чай")
    assert check(pid, "обожает чай; боится пылесоса", judge("same")).kind == "close"


def test_the_mcp_write_does_not_make_a_second_row(monkeypatch):
    from core import mcp_memory as mcp

    pid = person()
    old = fact(pid, "любит зелёный чай", status="pending")
    monkeypatch.setattr(repeats, "_embed", lambda texts, input_type="document": embed(texts))
    monkeypatch.setattr(repeats, "ask_model", judge("same"))
    out = asyncio.run(mcp.remember(MARK, fact="обожает зелёный чай", about="Саша Пончик"))
    assert (out["id"], out["duplicate"], out["status"], rows()) == (old, True, "saved", 1)
    assert (row(old).mention_count, row(old).review_status) == (2, "confirmed")
    asyncio.run(mcp.undo_write(MARK, out["undo_id"]))
    assert row(old).review_status == "pending"

    with get_engine().begin() as c:          # no Voyage in tests: the vector that undo rebuilds is put back by hand
        c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                  {"e": _vec_literal(vec(TEA)), "i": old})
    monkeypatch.setattr(repeats, "ask_model", judge("close"))
    near = asyncio.run(mcp.remember(MARK, fact="любит чай с мятой", about="Саша Пончик"))
    assert near["similar_to"] == old and row(near["id"]).similar_to == old and rows() == 2


def test_the_bot_says_it_knows_already(monkeypatch):
    from core import memory as mem

    pid = person()
    old = fact(pid, "любит зелёный чай")
    monkeypatch.setattr(repeats, "_embed", lambda texts, input_type="document": embed(texts))
    monkeypatch.setattr(repeats, "ask_model", judge("same"))

    async def parsed(value, cat_names, **kw):
        return "обожает зелёный чай", "👥 Люди", "Саша Пончик", "чай"

    monkeypatch.setattr(mem, "_parse_fact", parsed)
    monkeypatch.setattr(mem, "_resolve_alias", lambda link, user_id: asyncio.sleep(0, link))
    out = asyncio.run(mem.parse_and_store("запомни: Саша Пончик обожает зелёный чай", MARK, "☀️ Nexus"))
    assert out["duplicate"] and out["memory_id"] == str(old) and out["fact"] == "любит зелёный чай"
    assert rows() == 1 and row(old).mention_count == 2


def test_the_import_skips_a_repeat_and_marks_a_close_one():
    from core import memory_import as imp

    pid = person()
    old = fact(pid, "любит зелёный чай")
    item = {"n": 1, "about": "Саша Пончик", "fact": "обожает зелёный чай", "category": "👥 Люди", "original": "",
            "sources": ["claude:проект"], "stated_at": ""}
    plan = imp.build_plan(MARK, [item], embed=embed, judge=judge("same"))
    assert (plan.write, [r["id"] for r in plan.repeats]) == ([], [old])
    imp.apply_plan(MARK, plan)
    assert rows() == 1 and row(old).mention_count == 2 and row(old).import_sources == ["claude:проект"]

    plan = imp.build_plan(MARK, [dict(item, n=2, fact="любит чай с мятой")], embed=embed, judge=judge("close"))
    assert imp.apply_plan(MARK, plan) == 1
    with get_engine().connect() as c:
        assert c.execute(text("SELECT similar_to FROM memories WHERE fact_text = 'любит чай с мятой'")).scalar_one() == old


# ── the run, the proposals, accept and undo ──────────────────────────────────

async def model(system, user, max_tokens):
    if system == dedup.SYSTEM_SPLIT:
        return "{}"
    if system == dedup.SYSTEM_SAME:
        head, _, tail = user.partition("\nДругие:\n")
        return json.dumps({"same": [int(line.split(".")[0]) for line in tail.splitlines()],
                           "canonical": head.replace("Основное: ", "")})
    return json.dumps({str(n): "напитки" for n in range(1, 41)})


def plan_for():
    plan, stats = asyncio.run(dedup.build_plan(MARK, ask=model, embed=embed))
    return plan, stats


def applied():
    plan, _ = plan_for()
    vectors = {(f, p): vec(t) for f, p, t in plan["statements"]}
    repo.apply_plan(MARK, plan, vectors)
    return plan


def four():
    pid = person()
    keeper = fact(pid, "любит зелёный чай")
    compound = fact(pid, "любит зелёный чай; боится пылесоса", source="auto")
    waiting = fact(pid, "любит зелёный чай.", status="pending", source="import_claude")
    opposite = fact(pid, "не любит зелёный чай")
    return keeper, compound, waiting, opposite


def snapshot(*ids):
    return [(r.fact_text, r.is_archived, r.merged_into, r.review_status, r.mention_count) for r in map(row, ids)]


def test_the_run_finds_the_repeat_inside_a_longer_fact_and_writes_nothing():
    keeper, compound, waiting, opposite = four()
    before = snapshot(keeper, compound, waiting, opposite)
    plan, stats = plan_for()
    assert (stats["facts"], stats["statements"], stats["clusters"], stats["topics"]) == (4, 5, 1, 1)
    cluster = plan["clusters"][0]
    assert cluster["keeper"][0] == keeper and sorted(m[0] for m in cluster["members"]) == [compound, waiting]
    numbers = dedup.summary(plan)
    assert (numbers["facts_hidden"], numbers["confirmed_changed"], numbers["statements_removed"]) == (1, 1, 2)
    assert "боится пылесоса" in dedup.top_report(plan) and "скрыт как дубль" in dedup.top_report(plan)
    assert snapshot(keeper, compound, waiting, opposite) == before and repo.count_open(MARK) == 0


@pytest.mark.parametrize("answer,clusters", [("covered", 1), ("lost", 0)])
def test_a_statement_with_words_of_its_own_is_removed_only_when_nothing_is_lost(answer, clusters):
    pid = person()
    fact(pid, "любит крепкий зелёный чай")
    fact(pid, "обожает чай")
    asked = []

    async def strict(system, user, max_tokens):
        if system == dedup.SYSTEM_LOSS:
            asked.append(user)
            return json.dumps({"1": answer})
        return await model(system, user, max_tokens)

    plan, stats = asyncio.run(dedup.build_plan(MARK, ask=strict, embed=embed))
    assert len(asked) == 1 and "B: обожает чай" in asked[0]
    assert (len(plan["clusters"]), stats["kept_apart"]) == (clusters, 1 - clusters)


def test_accept_keeps_one_statement_and_undo_brings_everything_back():
    keeper, compound, waiting, opposite = four()
    before = snapshot(keeper, compound, waiting, opposite)
    applied()
    [shown] = repo.live(MARK)
    assert (shown["topic"], shown["count"], shown["about"]) == ("Напитки", 3, "Саша Пончик")
    assert snapshot(keeper, compound, waiting, opposite) == before                  # a proposal changes nothing

    out = repo.accept(MARK, shown["id"])
    assert [r["id"] for r in out["reindex"]] == [compound]
    assert (row(compound).fact_text, row(compound).review_status) == ("боится пылесоса", "confirmed")
    assert (row(waiting).is_archived, row(waiting).merged_into, row(waiting).review_status) == (True, keeper, "pending")
    assert (row(keeper).fact_text, row(keeper).mention_count) == ("любит зелёный чай", 3)
    assert row(opposite).fact_text == "не любит зелёный чай" and repo.live(MARK) == []

    repo.undo(MARK, shown["id"])
    assert snapshot(keeper, compound, waiting, opposite) == before and repo.count_open(MARK) == 1


def test_different_things_are_not_proposed_again():
    four()
    applied()
    [shown] = repo.live(MARK)
    repo.reject(MARK, shown["id"])
    plan, _ = plan_for()
    assert plan["clusters"] == []


def test_a_fact_edited_in_between_is_left_alone():
    keeper, compound, waiting, _ = four()
    plan, _ = plan_for()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET fact_text = 'боится грома' WHERE id = :i"), {"i": compound})
    assert repo.apply_plan(MARK, plan, {})["skipped_facts"] == 1
    [shown] = repo.live(MARK)
    assert sorted(c["fact_id"] for c in shown["changes"]) == [keeper, waiting]

    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET fact_text = 'пьёт какао' WHERE id = :i"), {"i": waiting})
    assert repo.live(MARK) == []
    with pytest.raises(repo.Outdated):
        repo.accept(MARK, shown["id"])


def test_a_fact_on_a_cleanup_card_waits_for_that_card():
    keeper, compound, waiting, _ = four()
    applied()
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category, model) "
                       "VALUES (:u, ARRAY[:i]::bigint[], 'итог', '🛒 Предпочтения', 'm')"), {"u": MARK, "i": waiting})
    [shown] = repo.live(MARK)
    assert sorted(c["fact_id"] for c in shown["changes"]) == [keeper, compound]


def test_the_screen_routes(monkeypatch):
    from miniapp.backend import app as app_module
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_repeats as routes

    keeper, compound, waiting, opposite = four()
    applied()

    async def owner(tg_id):
        return MARK

    monkeypatch.setattr(routes, "get_user_id", owner)
    monkeypatch.setattr(routes, "_embed", lambda texts, input_type="document": embed(texts))
    app_module.app.dependency_overrides[current_user_id] = lambda: 1
    try:
        http = TestClient(app_module.app)
        [shown] = http.get("/api/memory/repeats").json()["clusters"]
        assert http.get("/api/memory/repeats/count").json() == {"clusters": 1}
        assert http.post(f"/api/memory/repeats/{shown['id']}", json={"action": "accept"}).json() == {"changed": 3}
        assert http.post(f"/api/memory/repeats/{shown['id']}", json={"action": "accept"}).status_code == 409
        assert http.post(f"/api/memory/repeats/{shown['id']}", json={"action": "undo"}).status_code == 200
        assert http.post("/api/memory/repeats/999999999", json={"action": "accept"}).status_code == 404
    finally:
        app_module.app.dependency_overrides.clear()
