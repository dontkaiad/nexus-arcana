"""tests/test_cats_backend.py — CATS_BACKEND (ADR-0080, step 6): the same contract on both executors of core.cats_gate,
and what `frozen` and `api` change. The cat app is an in-memory fake behind httpx.MockTransport. Invented cats."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import delete, text

from core import assistant_writes, cats_gate, memory_domains, memory_search
from core.cat_health_chat import Item
from core.cats_gate.api import ApiCats
from core.cats_gate.frozen import FrozenCats
from core.cats_gate.local import LocalCats
from core.config import config
from core.db import get_engine
from core.repos import pg_cats_repo as crepo
from core.repos.cats_tables import cats
from core.repos.memories_table import memories
from core.repos.pg_memory_repo import PgMemoryRepo
from tests.deeds_stub import jobs_into

from core.repos.memory_repo import Memory

MARK = "test-cats-backend"
OWNER_TG = 700000124
TODAY = datetime.now(timezone(timedelta(hours=3))).date()


class FakeCatApp:
    def __init__(self) -> None:
        self.subjects = [{"id": 1, "name": "Тучка", "aliases": ["Туча"], "status": "confirmed", "photo_url": None}]
        self.facts = [{"id": 11, "cat_id": 1, "text": "Тучка: любит коробки", "type": "likes", "review_status": "confirmed",
                       "created_at": "2026-01-02T00:00:00+00:00"}]
        self.rows = {"weights": [], "visits": [], "courses": []}
        self.calls: list = []
        self.bodies: list = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        path = request.url.path.replace("/api/module/v1/", "")
        self.calls.append((request.method, path))
        body = json.loads(request.content) if request.content else {}
        self.bodies.append(body)
        if request.method == "GET":
            answers = {"subjects": {"subjects": self.subjects}, "facts": {"facts": self.facts}, "health": self.rows,
                       "summary": {"cats": [{"id": 1, "name": "Тучка"}], "due": []}, "writes": {"writes": [], "next": None}}
            cid = request.url.params.get("cat_id")
            if path == "facts" and cid:                                    # as the app filters
                return httpx.Response(200, json={"facts": [f for f in self.facts if f.get("cat_id") == int(cid)]})
            return httpx.Response(200, json=answers[path])
        if path == "facts":
            return httpx.Response(200, json={"id": 12, "write_id": 5})
        if path.endswith("/undo"):
            return httpx.Response(200, json={"status": "undone"})
        row = {**body, "id": len(self.rows[path]) + 1, "status": body.get("status", "active")}
        self.rows[path].append(row)
        return httpx.Response(200, json={"id": row["id"], "write_id": row["id"]})


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr("core.cats_gate.api.data_db_path", lambda name: str(tmp_path / name))
    with patch("core.cat_health.get_user_id", AsyncMock(return_value=MARK)), \
         patch("core.cat_health._today_tz", AsyncMock(side_effect=lambda tg: (TODAY, 3))), \
         jobs_into(AsyncMock()), patch("core.repos.pg_memory_repo._spawn_index"):
        yield
    cats_gate.set_gateway(None)
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.execute(text("DELETE FROM tasks WHERE user_id = :u"), {"u": MARK})
        c.execute(delete(cats).where(cats.c.user_id == MARK))


def use(monkeypatch, backend: str, app: FakeCatApp = None):
    monkeypatch.setattr(config, "cats_backend", backend)
    monkeypatch.setattr(config, "cats_api_owner_user_id", MARK)
    gate = {"local": LocalCats, "frozen": FrozenCats}.get(backend, lambda: ApiCats(
        "http://cats.test", "r", "w", MARK, transport=httpx.MockTransport(app or FakeCatApp())))()
    cats_gate.set_gateway(gate)
    return gate


@pytest.fixture(params=["local", "api"])
def gate(request, monkeypatch):
    """A gate that holds one cat, Тучка (Туча)."""
    g = use(monkeypatch, request.param)
    if request.param == "local":
        crepo.create(MARK, "Тучка", aliases=["Туча"])
    return g


# ── one contract, two executors ──────────────────────────────────────────────
def test_the_cat_is_listed_named_and_recognised(gate):
    (card,) = gate.cards(MARK)
    assert (card["name"], card["status"]) == ("Тучка", "confirmed")
    assert [c["name"] for c in gate.list_cats(MARK)] == ["Тучка"]
    assert gate.get_cat(MARK, card["id"])["name"] == "Тучка"
    assert gate.get_cat(MARK, card["id"] + 1000) is None
    assert set(gate.cat_names(MARK)) == {"Тучка", "Туча"}
    assert [c["id"] for c in gate.resolve_cat(MARK, ["тучу"])] == [card["id"]]
    assert gate.resolve_cat(MARK, ["Пончик"]) == []
    assert gate.list_cats("someone-else") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("item", [
    Item(type="weight", cat_name="Тучка", grams=4200),
    Item(type="visit", cat_name="Тучка", title="осмотр", kind="visit", on=TODAY + timedelta(days=5)),
    Item(type="med", cat_name="Тучка", title="капли", on=TODAY, days=3),
], ids=["weight", "visit", "course"])
async def test_health_said_in_a_chat_is_written_once(gate, item):
    cat = gate.resolve_cat(MARK, ["Тучка"])[0]
    first = await gate.store_health(OWNER_TG, MARK, cat, item, TODAY)
    again = await gate.store_health(OWNER_TG, MARK, cat, item, TODAY)
    assert first["type"] == item.type and first["cat"] == "Тучка" and "Тучка" in first["summary_html"]
    assert not first["duplicate"]
    if item.type != "weight":                                       # a weighing of the day is replaced, not doubled
        assert again["duplicate"] and again["id"] == first["id"]


# ── the cat app does not answer ──────────────────────────────────────────────
def test_a_silent_app_leaves_the_names_and_is_never_an_empty_list(monkeypatch, tmp_path):
    app = FakeCatApp()
    gate = use(monkeypatch, "api", app)
    app.down = True
    with pytest.raises(cats_gate.CatsUnavailable):                  # no snapshot yet
        gate.list_cats(MARK)
    app.down = False
    gate.list_cats(MARK)
    app.down = True
    assert [c["name"] for c in gate.list_cats(MARK)] == ["Тучка"]   # the last good one
    with pytest.raises(cats_gate.CatsUnavailable):
        gate.facts(MARK)


@pytest.mark.asyncio
async def test_search_and_bootstrap_name_a_silent_app(monkeypatch):
    app = FakeCatApp()
    gate = use(monkeypatch, "api", app)
    gate.list_cats(MARK)
    app.down = True

    class Open:
        def category_open(self, category):
            return True

    assert await memory_domains.cat_facts(MARK, Open(), cat_id=1) == ([], ["cats"])
    assert await memory_domains._cats_summary(MARK, Open()) == ([], ["cats"])
    res = await memory_search.answer("что любит Тучка", user_id=MARK)
    (group,) = res.groups
    assert "не отвечает" in group.hits[0].memory.fact


# ── api: the tables here are neither read nor written ────────────────────────
@pytest.mark.asyncio
async def test_facts_come_from_the_app_and_stale_rows_here_are_not_read(monkeypatch):
    stale = crepo.create(MARK, "Рыжик")
    repo = PgMemoryRepo()
    await repo.add("Рыжик: старая запись", "cat_%d_other_x" % stale, "🐾 Коты", "global", "Рыжик", "manual", MARK, cat_id=stale)
    await repo.add("про котов вообще: старая запись", "cats_x", "🐾 Коты", "global", "", "manual", MARK)
    app = FakeCatApp()
    app.subjects.append({"id": stale, "name": "Рыжик", "aliases": [], "status": "confirmed", "photo_url": None})
    use(monkeypatch, "api", app)
    params: dict = {}
    sql = memory_search.filters_sql(params, MARK)
    with get_engine().connect() as c:
        left = c.execute(text(f"SELECT count(*) FROM memories WHERE user_id = :u AND {sql}"), {**params, "u": MARK}).scalar_one()
    assert left == 0
    res = await memory_search.answer("что любит Тучка", user_id=MARK)
    (group,) = res.groups
    assert [h.memory.fact for h in group.hits] == ["Тучка: любит коробки"]
    assert int(group.hits[0].memory.id) < 0                         # no action of Memory reaches a row by it


@pytest.mark.asyncio
async def test_remember_writes_in_the_app_and_is_undone_there(monkeypatch):
    app = FakeCatApp()
    use(monkeypatch, "api", app)
    from core import memory as mem
    monkeypatch.setattr("core.rag._embed", lambda text, input_type: [[0.5] * 1024])
    said = await mem._cat_fact_elsewhere(MARK, "Тучка: боится пылесоса", {"id": 1, "name": "Тучка"}, "profile")
    assert said[0] and "Записал у котов" in said[1] and ("POST", "facts") in app.calls
    assert len(app.bodies[app.calls.index(("POST", "facts"))]["embedding"]) == 1024
    out = await memory_domains.undo_cat(MARK, memory_domains.CATS_ID_BASE + 5)
    assert out["outcome"] == "undone" and ("POST", "writes/5/undo") in app.calls
    assert await assistant_writes._read("cats", MARK, None, 10) == ([], False)
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar_one() == 0


# ── frozen ───────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_frozen_reads_as_before_and_writes_nothing(monkeypatch):
    crepo.create(MARK, "Тучка")
    gate = use(monkeypatch, "frozen")
    cat = gate.resolve_cat(MARK, ["Тучка"])[0]
    with pytest.raises(cats_gate.CatsMoving):
        await gate.store_health(OWNER_TG, MARK, cat, Item(type="weight", cat_name="Тучка", grams=4000), TODAY)
    assert await gate.finish_expired_courses(OWNER_TG) == 0
    with pytest.raises(cats_gate.CatsMoving):
        cats_gate.check_local_write()
    from core import memory as mem
    ok, say = await mem._cat_fact_elsewhere(MARK, "Тучка: боится пылесоса", cat, "profile")
    assert not ok and "переезжают" in say
    assert memory_search.cats_gate.moved_category(MARK) == ""


def test_the_writing_routes_are_closed_and_the_reading_ones_stay(monkeypatch):
    from fastapi import HTTPException

    from miniapp.backend.cats_closed import cats_local_writes

    class Request:
        def __init__(self, method):
            self.method, self.url = method, type("U", (), {"path": "/api/cats/3"})

    import asyncio
    for backend in ("frozen", "api"):
        use(monkeypatch, backend)
        if backend == "frozen":
            asyncio.run(cats_local_writes(Request("GET")))
        with pytest.raises(HTTPException) as e:
            asyncio.run(cats_local_writes(Request("POST")))
        assert e.value.status_code == 503
    use(monkeypatch, "local")
    asyncio.run(cats_local_writes(Request("POST")))


def test_a_typo_in_the_switch_is_not_local():
    from core.config import _cats_backend
    assert _cats_backend("") == "local" and _cats_backend(" api ") == "api"
    with pytest.raises(RuntimeError):
        _cats_backend("Api")


# ── found by the review of step 6 ────────────────────────────────────────────
class Open:
    def category_open(self, category):
        return True


@pytest.mark.asyncio
async def test_every_reader_asks_the_app_and_none_says_nothing(monkeypatch):
    app = FakeCatApp()
    app.facts.append({"id": 13, "cat_id": None, "text": "котам нельзя лук", "type": "important", "review_status": "confirmed"})
    app.facts.append({"id": 14, "cat_id": 1, "text": "Тучка: нельзя молоко", "type": "important", "review_status": "confirmed"})
    use(monkeypatch, "api", app)
    res = await memory_search.answer("что нельзя котам", user_id=MARK)
    said = [h.memory.fact for g in res.groups for h in g.hits]
    assert "котам нельзя лук" in said and "Тучка: нельзя молоко" in said
    from core import memory_map
    assert await memory_map._cat_bans(MARK, {"id": 1, "name": "Тучка"}) == ["Тучка: нельзя молоко"]
    app.down = True
    assert "не отвечает" in (await memory_map._cat_bans(MARK, {"id": 1, "name": "Тучка"}))[0]


@pytest.mark.asyncio
async def test_a_token_takes_back_only_what_it_wrote(monkeypatch, tmp_path):
    app = FakeCatApp()
    use(monkeypatch, "api", app)
    monkeypatch.setattr(memory_domains, "data_db_path", lambda name: str(tmp_path / name))
    out = await memory_domains.undo_cat(MARK, memory_domains.CATS_ID_BASE + 5, Open())
    assert out["outcome"] == "not_found" and ("POST", "writes/5/undo") not in app.calls
    memory_domains.keep_cat_write(MARK, 5)
    assert (await memory_domains.undo_cat(MARK, memory_domains.CATS_ID_BASE + 5, Open()))["outcome"] == "undone"


@pytest.mark.asyncio
async def test_another_user_keeps_their_cats_here_and_reaches_nothing_of_the_app(monkeypatch):
    app = FakeCatApp()
    gate = use(monkeypatch, "api", app)
    assert not cats_gate.writes_away("someone-else") and cats_gate.moved_category("someone-else") == ""
    with pytest.raises(cats_gate.CatsUnavailable):
        await gate.add_fact("someone-else", text="коты не едят лук", cat_id=None, fact_type="other", block="care")
    assert ("POST", "facts") not in app.calls


def test_api_closes_the_reading_routes_but_the_list_with_the_care_lines(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from miniapp.backend.cats_closed import cats_local_writes

    def get(path):
        return SimpleNamespace(method="GET", url=SimpleNamespace(path=path))

    use(monkeypatch, "api")
    asyncio.run(cats_local_writes(get("/api/cats")))
    for path in ("/api/cats/general", "/api/cats/3", "/api/cat-health/summary"):
        with pytest.raises(HTTPException):
            asyncio.run(cats_local_writes(get(path)))


@pytest.mark.parametrize("said, cats_meant", [
    ("что нельзя котам", True), ("что нельзя для кошек", True), ("как там котики", True), ("у меня аллергия на котов?", True),
    ("в котором часу я пью таблетки", False), ("что купить для котлет", False), ("котировки", False), ("телефон Котовой", False),
])
def test_only_a_whole_word_about_cats_sends_a_question_to_the_app(said, cats_meant):
    from core.cat_blocks import about_cats
    assert about_cats(said) is cats_meant


@pytest.mark.asyncio
async def test_a_question_that_only_says_cats_searches_the_owners_facts_too(monkeypatch):
    app = FakeCatApp()
    app.facts.append({"id": 13, "cat_id": None, "text": "котам нельзя лук", "type": "important", "review_status": "confirmed"})
    use(monkeypatch, "api", app)
    mine = Memory(id="7", fact="аллергия на котов", category="🏥 Здоровье", user_id=MARK)
    with patch("core.memory_search.hybrid_search", AsyncMock(return_value=[memory_search.Hit(memory_id=7, score=1.0, memory=mine)])):
        res = await memory_search.answer("у меня аллергия на котов?", user_id=MARK)
    said = [h.memory.fact for g in res.groups for h in g.hits]
    assert "аллергия на котов" in said and "котам нельзя лук" in said


@pytest.mark.asyncio
async def test_all_facts_shows_again_what_the_app_holds(monkeypatch):
    app = FakeCatApp()
    app.facts.append({"id": 13, "cat_id": None, "text": "котам нельзя лук", "type": "important", "review_status": "confirmed"})
    use(monkeypatch, "api", app)
    assert (await memory_search.load_shown([-13], "u-test"))[-13].fact == "котам нельзя лук"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["delete_memory", "deactivate_memory"])
async def test_forgetting_the_cats_category_touches_no_row_left_here(monkeypatch, name):
    from core import memory as core_memory
    with get_engine().begin() as c:
        c.execute(memories.insert().values(user_id=MARK, category="🐾 Коты", key_name="cats_old", fact_text="старая копия",
                                           review_status="confirmed"))
    use(monkeypatch, "api")
    message = AsyncMock()
    await getattr(core_memory, name)(message, "коты", user_id=MARK)
    assert message.answer.await_args.args[0] == cats_gate.CatsMoved.say
    with get_engine().connect() as c:
        row = c.execute(memories.select().where(memories.c.user_id == MARK)).one()
    assert row.is_current and not row.is_archived
    assert await core_memory._find_pages_by_hint("коты", use_semantic=False, user_id=MARK, confirmed_only=False) == []
