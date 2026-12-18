"""tests/test_memory_cleanup.py — grouping of pending facts, one proposal per group, the owner's decision (#392, ADR-0054).

All names and facts are fictional; the model and embeddings are faked, no network."""
from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, select, text

from core import memory_cleanup as clean
from core.db import get_engine
from core.rag import _vec_literal
from core.repos import pg_memory_cleanup_repo as repo
from core.repos import pg_memory_import_repo as import_repo
from core.repos.memories_table import memories
from core.repos.people_tables import people
from scripts import memory_cleanup as script
from tests._people_helpers import insert_person

MARK, OTHER = "test-cleanup-user", "test-cleanup-other"
SOURCES = ["import_claude"]
TODAY = date(2030, 1, 10)


def _clean():
    with get_engine().begin() as c:
        c.exec_driver_sql("DELETE FROM memory_cleanup_groups WHERE user_id IN (%s, %s)", (MARK, OTHER))
        c.execute(delete(memories).where(memories.c.user_id.in_([MARK, OTHER])))
        c.execute(delete(people).where(people.c.user_id.in_([MARK, OTHER])))


@pytest.fixture(autouse=True)
def env():
    _clean()
    yield
    _clean()


def vec(*axis):
    v = [0.0] * 1024
    for i, weight in axis:
        v[i] = weight
    return v


def fact(text_, pid, *, axis=0, day=None, user=MARK, status="pending", source="import_claude", name="Маша", **kw):
    with get_engine().begin() as c:
        new = c.execute(insert(memories).values(
            fact_text=text_, user_id=user, person_id=pid, related_to=name, source=source, review_status=status,
            category=kw.pop("category", "👥 Люди"), source_message_date=day, **kw).returning(memories.c.id)).scalar_one()
        vector = vec((axis, 1.0)) if isinstance(axis, int) else vec(*axis)
        c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                  {"e": _vec_literal(vector), "i": new})
    return new


def row(fact_id):
    with get_engine().connect() as c:
        return c.execute(select(memories).where(memories.c.id == fact_id)).first()


def groups():
    return sorted(sorted(f.id for f in g) for g in clean.build_groups(MARK, SOURCES))


def answer(ids, fact_="Маша любит зелёный чай", **extra):
    return json.dumps({"fact": fact_, "category": "Люди", "ids": ids, **extra}, ensure_ascii=False)


def proposal(group, summary="Маша любит зелёный чай", **kw):
    kw.setdefault("category", "👥 Люди")
    kw.setdefault("subject_ok", True)
    kw.setdefault("other_name", "")
    kw.setdefault("stale", False)
    return clean.Proposal(fact_ids=list(group), summary=summary, **kw)


def saved(*ids, **kw):
    repo.save(MARK, [proposal(ids, **kw)], "test-model")
    return repo.live(MARK)[-1]["id"]


# ── grouping ─────────────────────────────────────────────────────────────────

def test_close_facts_of_one_subject_make_one_group_and_the_rest_stand_alone():
    masha, igor = insert_person(MARK, "Маша"), insert_person(MARK, "Игорь")
    a, b = fact("Маша любит чай", masha), fact("Маша пьёт чай", masha)
    c = fact("Маша живёт у моря", masha, axis=5)
    d = fact("Игорь любит чай", igor)                              # the same vector, another person
    fact("Маша любит кофе", masha, status="confirmed")             # not pending
    fact("Маша любит какао", masha, source="manual")               # not an import
    fact("чужое", masha, user=OTHER)
    assert groups() == sorted([[a, b], [c], [d]])


def test_a_statement_and_its_negation_are_not_merged():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша не любит чай", pid)
    assert groups() == [[a], [b]]


def test_a_large_group_is_cut_into_parts():
    pid = insert_person(MARK, "Маша")
    ids = [fact(f"Маша любит чай {i}", pid) for i in range(clean.MAX_GROUP + 2)]
    sizes = sorted(len(g) for g in groups())
    assert sizes == [2, clean.MAX_GROUP] and sorted(i for g in groups() for i in g) == ids


# ── the model's answer is checked by code ────────────────────────────────────

def _group(*texts):
    return [clean.Fact(i + 1, t, "", "👥 Люди", date(2030, 1, i + 1), 7, None, "Маша", False) for i, t in enumerate(texts)]


def test_category_comes_from_the_list_and_ids_from_the_group():
    got = clean.parse_answer(answer([1, 2, 99]), _group("чай", "зелёный чай"))
    assert got.category == "👥 Люди" and got.fact_ids == [1, 2] and got.subject_ok and not got.stale
    other = clean.parse_answer(json.dumps({"fact": "чай", "category": "Выдуманная", "ids": [1], "subject_ok": False,
                                           "other": "Игорь", "stale": True}), _group("чай"))
    assert (other.category, other.subject_ok, other.other_name, other.stale) == ("👥 Люди", False, "Игорь", True)


def test_a_number_that_no_source_has_is_not_accepted():
    got = clean.parse_answer(answer([1, 2], "Маше 31 год"), _group("Маше 30 лет", "Маше всё ещё 30 лет"))
    assert got.numbers_replaced and got.summary == "Маше всё ещё 30 лет"


@pytest.mark.parametrize("bad", ["", "не знаю", '{"fact": ""}', '{"fact": "x", "ids": ["a"]}'])
def test_an_unusable_answer_gives_no_proposal(bad):
    assert clean.parse_answer(bad, _group("чай")) is None


def test_the_prompt_names_the_subject_and_lists_the_oldest_first():
    system, user = clean.prompt(list(reversed(_group("старое", "новое"))), TODAY)
    assert "🏥 Здоровье" in system and "Субъект: Маша" in user and user.index("старое") < user.index("новое")


def test_one_failed_call_does_not_stop_the_others():
    async def ask(system, user, usage):
        usage.update(input_tokens=10, output_tokens=2)
        if "сломано" in user:
            raise RuntimeError("down")
        return answer([1])

    got, usage = asyncio.run(clean.propose([_group("сломано"), _group("чай")], ask, TODAY))
    assert got[0] is None and got[1].summary and usage == {"input_tokens": 10, "output_tokens": 2}


# ── the script ───────────────────────────────────────────────────────────────

def _fake_model(monkeypatch, **extra):
    async def ask_claude(user, *, usage_out, **kw):
        usage_out.update(input_tokens=1000, output_tokens=100)
        ids = [int(line.split(" |")[0]) for line in user.splitlines() if line.split(" |")[0].isdigit()]
        return answer(ids, "СЕКРЕТНЫЙ ИТОГ", **extra)

    monkeypatch.setattr(script, "ask_claude", ask_claude)


def test_dry_run_writes_nothing_and_prints_numbers_only(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    _fake_model(monkeypatch, subject_ok=False, stale=True)
    assert script.main(["--source", "import_claude", "--user-id", MARK]) == 0
    out = capsys.readouterr().out
    assert "групп: 1" in out and "subject_ok=false: 1" in out and "stale: 1" in out and "DRY RUN" in out
    assert "Маша" not in out and "СЕКРЕТНЫЙ" not in out
    assert repo.live(MARK) == [] and row(a).review_status == row(b).review_status == "pending"


def test_apply_stores_proposals_and_a_second_run_leaves_them(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid)
    _fake_model(monkeypatch)
    argv = ["--source", "import_claude", "--user-id", MARK, "--apply"]
    assert script.main(argv) == 0 and script.main(argv) == 0
    assert [g["sources"][0]["id"] for g in repo.live(MARK)] == [a] and row(a).review_status == "pending"
    assert "записано предложений: 0" in capsys.readouterr().out


# ── the owner decides ────────────────────────────────────────────────────────

def test_accept_confirms_the_summary_hides_the_sources_and_undo_restores():
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid, day=date(2029, 1, 1), import_sources=["claude:a"])
    b = fact("Маша пьёт зелёный чай", pid, day=date(2029, 5, 1), import_sources=["claude:b"])
    gid = saved(a, b)
    result, to_embed = repo.accept(MARK, gid)
    new = row(result)
    assert (new.fact_text, new.review_status, new.source, new.mention_count) == (
        "Маша любит зелёный чай", "confirmed", repo.RESULT_SOURCE, 2)
    assert new.source_message_date == date(2029, 5, 1) and new.import_sources == ["claude:a", "claude:b"]
    assert "Маша любит зелёный чай" in to_embed
    assert all(row(i).is_archived and row(i).merged_into == result for i in (a, b))
    assert repo.live(MARK) == []
    assert sorted(repo.undo(MARK, gid)) == [a, b]
    assert row(result) is None and all(not row(i).is_archived and row(i).merged_into is None
                                       and row(i).review_status == "pending" for i in (a, b))
    assert [g["id"] for g in repo.live(MARK)] == [gid]


def test_one_unchanged_fact_is_confirmed_in_place():
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid)
    gid = saved(a, summary="Маша любит чай")
    assert repo.accept(MARK, gid) == (a, None) and row(a).review_status == "confirmed"
    repo.undo(MARK, gid)
    assert row(a).review_status == "pending"


def test_edited_text_and_another_person():
    masha, igor = insert_person(MARK, "Маша"), insert_person(MARK, "Игорь")
    a = fact("любит чай", masha)
    result, _ = repo.accept(MARK, saved(a, subject_ok=False), summary="любит крепкий чай", person_id=igor)
    assert (row(result).fact_text, row(result).person_id, row(result).related_to) == ("любит крепкий чай", igor, "Игорь")
    assert row(a).person_id == igor and row(a).merged_into == result


def test_reject_all_and_undo():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    gid = saved(a, b)
    assert sorted(repo.reject(MARK, gid)) == [a, b] and row(a).review_status == row(b).review_status == "rejected"
    repo.undo(MARK, gid)
    assert row(a).review_status == row(b).review_status == "pending"


def test_a_group_whose_source_was_handled_elsewhere_is_gone():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    gid = saved(a, b)
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": a})
    assert repo.live(MARK) == []
    with pytest.raises(repo.Outdated):
        repo.accept(MARK, gid)
    assert row(b).review_status == "pending" and not row(b).is_archived


def test_another_owner_cannot_touch_the_group():
    pid = insert_person(MARK, "Маша")
    gid = saved(fact("Маша любит чай", pid))
    assert repo.live(OTHER) == []
    for act in (repo.accept, repo.reject, repo.undo):
        with pytest.raises(LookupError):
            act(OTHER, gid)
    stranger = insert_person(OTHER, "Игорь")
    with pytest.raises(LookupError):
        repo.accept(MARK, gid, person_id=stranger)


def test_the_review_screen_shows_the_card_instead_of_its_facts():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    c = fact("Маша живёт у моря", pid, axis=5)
    gid = saved(a, b)
    seen = import_repo.groups(MARK)
    assert (seen["pending"], seen["cards"]) == (1, 1) and [f["id"] for f in import_repo.facts(MARK, person_id=pid)] == [c]
    assert import_repo.review(MARK, "approve", person_id=pid) == [c]        # «подтвердить всё» leaves the card alone
    assert [g["id"] for g in repo.live(MARK)] == [gid]
    import_repo.review(MARK, "reject", ids=[a])                             # handled by id: the card is gone
    assert (import_repo.groups(MARK)["cards"], [f["id"] for f in import_repo.facts(MARK, person_id=pid)]) == (0, [b])


# ── routes ───────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    from miniapp.backend.app import app
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_import as routes

    async def owner(_tg):
        return MARK

    monkeypatch.setattr(routes, "get_user_id", owner)
    monkeypatch.setattr(routes, "_embed", lambda texts, input_type: [vec((9, 1.0))])
    app.dependency_overrides[current_user_id] = lambda: 1
    yield TestClient(app)
    app.dependency_overrides.pop(current_user_id, None)


def test_routes_list_accept_and_undo(client):
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    gid = saved(a, b)
    listed = client.get("/api/memory/import/cleanup").json()["groups"]
    assert [(g["id"], len(g["sources"]), g["about"]) for g in listed] == [(gid, 2, "Маша")]
    result = client.post(f"/api/memory/import/cleanup/{gid}", json={"action": "accept"}).json()["result_id"]
    with get_engine().connect() as c:
        assert c.execute(text("SELECT embedding IS NOT NULL FROM memories WHERE id = :i"), {"i": result}).scalar_one()
    assert client.post(f"/api/memory/import/cleanup/{gid}", json={"action": "accept"}).status_code == 409
    assert client.post(f"/api/memory/import/cleanup/{gid}", json={"action": "undo"}).json() == {"ids": [a, b]}
    assert client.post("/api/memory/import/cleanup/0", json={"action": "reject"}).status_code == 404
