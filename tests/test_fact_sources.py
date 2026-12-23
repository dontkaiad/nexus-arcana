"""#422: `fact_sources` — one fact, many sources. The write path adds a source next to the old columns; the move script copies
the old columns of facts that have no source row yet. Fictional owner `test-fact-sources`."""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_fact_sources_repo as src
from core.repos.pg_memory_repo import PgMemoryRepo
from scripts import fact_sources_move as move

MARK = "test-fact-sources"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))
    monkeypatch.setattr("core.repos.pg_memory_repo._spawn_index", lambda *a, **k: None)

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": MARK})   # the sources go with them (cascade)
    wipe()
    yield
    wipe()


def fact(text_="Тучка не любит дождь", **cols):
    cols = {"fact_text": text_, "key_name": text_, "category": "🐾 Коты", "user_id": MARK, **cols}
    names = ", ".join(cols)
    with get_engine().begin() as c:
        return c.execute(text(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id"), cols).scalar_one()


def sources(fid):
    return src.of(MARK, fid)


# ── the write path ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_write_with_a_quote_adds_a_source_and_a_repeat_adds_another():
    repo = PgMemoryRepo()
    prov = {"source_chat_id": 77, "source_message_date": date(2026, 12, 1), "quote_author": "kai", "source_platform": "tg"}
    fid = int(await repo.add("Пончик спит на подоконнике", key="k1", category="🐾 Коты", user_id=MARK, index=False,
                             source_quote="Пончик опять на подоконнике", provenance=prov))
    [s] = sources(fid)
    assert (s["quote"], s["chat_id"], s["message_date"], s["quote_author"], s["platform"]) == (
        "Пончик опять на подоконнике", 77, date(2026, 12, 1), "kai", "tg")
    same = await repo.upsert("Пончик спит на подоконнике", key="k1", category="🐾 Коты", user_id=MARK, index=False,
                             source_quote="Пончик опять на подоконнике", provenance=prov)
    assert same == (str(fid), True) and len(sources(fid)) == 1            # the same source is not added twice
    prov2 = {**prov, "source_message_date": date(2026, 12, 5)}
    await repo.upsert("Пончик спит на подоконнике", key="k1", category="🐾 Коты", user_id=MARK, index=False,
                      source_quote="Опять Пончик на подоконнике", provenance=prov2)
    assert len(sources(fid)) == 2
    st = src.stats(MARK, [fid])[fid]
    assert (st["count"], st["first"], st["last"]) == (2, date(2026, 12, 1), date(2026, 12, 5))


@pytest.mark.asyncio
async def test_a_write_without_a_source_adds_none():
    fid = int(await PgMemoryRepo().add("Рыжик любит рыбу", key="k2", category="🐾 Коты", user_id=MARK, index=False))
    assert sources(fid) == [] and src.stats(MARK, [fid]) == {}


def test_import_adds_the_quote_with_the_first_project_and_every_project_as_a_source():
    fid = fact()
    with get_engine().begin() as c:
        assert src.add_import_in(c, MARK, fid, quote="цитата", message_date=date(2026, 11, 3), projects=["alpha", "beta", "alpha"]) == 2
    rows = sources(fid)
    assert [(r["import_batch"], r["quote"]) for r in rows] == [("alpha", "цитата"), ("beta", None)]
    assert src.projects_of(MARK, [fid]) == {fid: ["alpha", "beta"]}


def test_a_summary_has_every_source_of_its_facts_and_a_deleted_fact_takes_its_sources_along():
    a, b, new = fact("a1"), fact("b1"), fact("summary")
    with get_engine().begin() as c:
        src.add(MARK, a, quote="qa", message_date=date(2026, 1, 1))
        src.add(MARK, b, quote="qb", message_date=date(2026, 1, 2))
        assert src.copy_in(c, MARK, [a, b], new) == 2
        assert src.copy_in(c, MARK, [a, b], new) == 0                       # twice adds nothing
    assert sorted(r["quote"] for r in sources(new)) == ["qa", "qb"]
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE id = :i"), {"i": new})
    assert sources(new) == [] and len(sources(a)) == 1


def test_another_owner_does_not_see_the_sources():
    fid = fact()
    src.add(MARK, fid, quote="q")
    assert src.of("someone-else", fid) == [] and src.stats("someone-else", [fid]) == {}


# ── the move script ──────────────────────────────────────────────────────────

def test_dry_run_counts_and_writes_nothing():
    fact("a", source_quote="цитата", source_message_date=date(2026, 3, 1), import_sources=["alpha", "beta"])
    fact("b", quote_author="partner")
    fact("c")                                                               # no source at all
    p = move.apply(False)
    mine = [r for r in p["cands"] if r.user_id == MARK]
    assert len(mine) == 2 and sum(len(move.rows_of(r)) for r in mine) == 3
    assert p["manifest"] is None
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM fact_sources WHERE user_id = :u"), {"u": MARK}).scalar() == 0


def test_apply_copies_the_columns_reads_back_the_same_and_twice_adds_nothing():
    a = fact("a", source_quote="цитата", source_chat_id=5, source_message_date=date(2026, 3, 1), quote_author="kai",
             source_platform="vk", import_sources=["alpha", "beta"])
    b = fact("b", source_quote="  ")
    c_ = fact("c", source_quote="ещё")
    src.add(MARK, c_, quote="уже есть")                                     # has a source row: left alone
    p = move.apply(True)
    assert move.verify([r.id for r in p["cands"] if r.user_id == MARK]) == (1, 0)
    rows = sources(a)
    assert [(r["import_batch"], r["quote"], r["chat_id"], r["platform"]) for r in rows] == [("alpha", "цитата", 5, "vk"), ("beta", None, None, None)]
    assert sources(b) == [] and [r["quote"] for r in sources(c_)] == ["уже есть"]
    assert [r for r in move.apply(True)["cands"] if r.user_id == MARK] == []


def test_undo_deletes_only_what_the_move_created():
    a = fact("a", source_quote="цитата")
    b = fact("b")
    keep = src.add(MARK, b, quote="своё")
    move.apply(True)
    assert len(sources(a)) == 1
    assert move.undo()["source rows deleted"] >= 1
    assert sources(a) == [] and [r["id"] for r in sources(b)] == [keep]
    with pytest.raises(SystemExit):
        move.undo()
