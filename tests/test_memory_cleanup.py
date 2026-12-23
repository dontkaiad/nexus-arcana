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


def cards():
    return sorted(sorted(sorted(f.id for f in g) for g in card) for card in clean.build_cards(MARK, SOURCES))


def groups():
    return sorted(g for card in cards() for g in card)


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


def test_similar_but_different_facts_share_a_card_and_stay_separate():
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid, axis=[(0, 1.0)])
    b = fact("Маша любит травяные сборы", pid, axis=[(0, 0.8), (1, 0.6)])     # cosine 0.80: related, not the same
    c = fact("Маша живёт у моря", pid, axis=5)
    assert cards() == sorted([[[a], [b]], [[c]]])


# ── the model's answer is checked by code ────────────────────────────────────

def _group(*texts):
    return [clean.Fact(i + 1, t, "", "👥 Люди", date(2030, 1, i + 1), 7, None, "Маша", False) for i, t in enumerate(texts)]


def test_category_comes_from_the_list_and_ids_from_the_group():
    got = clean.parse_answer(answer([1, 2, 99], "любит зелёный чай"), _group("любит чай с мятой", "любит зелёный чай"))
    assert got.category == "👥 Люди" and got.fact_ids == [1, 2] and got.subject_ok and not got.stale and not got.replaced
    other = clean.parse_answer(json.dumps({"fact": "чай", "category": "Выдуманная", "ids": [1], "subject_ok": False,
                                           "other": "Игорь"}), _group("чай"))
    assert (other.category, other.subject_ok, other.other_name) == ("👥 Люди", False, "Игорь")


@pytest.mark.parametrize("summary", ["Маше 31 год", "Маше 30 лет, и об этом есть отдельная длинная история, которой нигде нет"])
def test_an_invented_number_or_a_long_summary_is_not_accepted(summary):
    got = clean.parse_answer(answer([1, 2], summary), _group("Маше 30 лет", "Маше всё ещё 30 лет"))
    assert got.replaced and got.summary == "Маше всё ещё 30 лет"


@pytest.mark.parametrize("text_,stale", [
    ("сейчас ищет работу", True), ("Маше 27 лет", True),
    ("переехала в новый дом", False),                              # an event
    ("с марта 2029 ищет работу", False),                           # dated
    ("любит зелёный чай", False),                                  # a taste
])
def test_stale_is_only_an_undated_state_whatever_the_model_says(text_, stale):
    assert clean.parse_answer(answer([1], text_, stale=True), _group(text_)).stale is stale


def test_the_owners_feelings_go_to_the_owner_card_and_keep_the_name():
    got = clean.parse_answer(answer([1], "скучает по ней", feelings=True), _group("скучает по ней"))
    assert (got.to_self, got.subject_ok, got.category, got.summary) == (True, False, "💞 Отношения", "Маша: скучает по ней")
    named = clean.parse_answer(answer([1], "скучает по Маше", feelings=True), _group("скучает по Маше"))
    assert named.summary == "скучает по Маше"
    mine = clean.Fact(1, "скучает", "", "👥 Люди", None, 1, None, "Кай", True)
    assert not clean.parse_answer(answer([1], "скучает", feelings=True), [mine]).to_self


@pytest.mark.parametrize("bad", ["", "не знаю", '{"fact": ""}', '{"fact": "x", "ids": ["a"]}'])
def test_an_unusable_answer_gives_no_proposal(bad):
    assert clean.parse_answer(bad, _group("чай")) is None


def test_the_prompt_names_the_subject_and_lists_the_oldest_first():
    system, user = clean.prompt(list(reversed(_group("старое", "новое"))), TODAY)
    assert "🏥 Здоровье" in system and "Субъект: Маша" in user and user.index("старое") < user.index("новое")


def _propose(reply, *units):
    """`reply(ids, user) -> summary, ids`."""
    async def ask(system, user, usage):
        usage.update(input_tokens=10, output_tokens=2)
        ids = [int(line.split(" |")[0]) for line in user.splitlines() if line.split(" |")[0].isdigit()]
        return answer(*reversed(reply(ids, user)))

    return asyncio.run(clean.propose([[u] for u in units], ask, TODAY))


def test_one_failed_call_does_not_stop_the_others():
    def reply(ids, user):
        if "сломано" in user:
            raise RuntimeError("down")
        return "чай", ids

    got, stats = _propose(reply, _group("сломано"), _group("чай"))
    assert [p.summary for p in got] == ["чай"] and stats["failed"] == 1 and stats["input_tokens"] == 20


def test_a_summary_that_does_not_fit_takes_the_group_apart():
    group = _group("любит чай", "живёт у моря")
    got, stats = _propose(lambda ids, user: (("любит чай и при этом живёт у самого моря" if len(ids) > 1 else
                                              ("любит чай" if ids == [1] else "живёт у моря")), ids), group)
    assert [(p.fact_ids, p.summary) for p in got] == [([1], "любит чай"), ([2], "живёт у моря")]
    assert stats["split"] == stats["too_long"] == 1 and {p.card_id for p in got} == {1}


def test_a_fact_the_model_left_out_stays_on_the_card():
    got, _ = _propose(lambda ids, user: ("чай", ids[:1]), _group("чай", "чай!", "море"))
    assert sorted(p.fact_ids for p in got) == [[1], [2], [3]]


# ── the script ───────────────────────────────────────────────────────────────

def _fake_model(monkeypatch, **extra):
    async def ask_claude(user, *, usage_out, **kw):
        usage_out.update(input_tokens=1000, output_tokens=100)
        ids = [int(line.split(" |")[0]) for line in user.splitlines() if line.split(" |")[0].isdigit()]
        return answer(ids, "СЕКРЕТНО", **extra)

    monkeypatch.setattr(script, "ask_claude", ask_claude)


def test_dry_run_writes_nothing_and_prints_numbers_only(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    _fake_model(monkeypatch, subject_ok=False, stale=True)
    assert script.main(["--source", "import_claude", "--user-id", MARK]) == 0
    out = capsys.readouterr().out
    assert "карточек: 1" in out and "subject_ok=false: 1" in out and "stale: 0" in out and "DRY RUN" in out
    assert "предложений: 1 на 1 карточках" in out
    assert "Маша" not in out and "СЕКРЕТНО" not in out
    assert repo.live(MARK) == [] and row(a).review_status == row(b).review_status == "pending"


def test_apply_stores_proposals_and_a_second_run_leaves_them(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid)
    _fake_model(monkeypatch, subject_ok=False)
    argv = ["--source", "import_claude", "--user-id", MARK, "--apply"]
    assert script.main(argv) == 0 and script.main(argv) == 0
    assert [g["sources"][0]["id"] for g in repo.live(MARK)] == [a] and row(a).review_status == "pending"
    assert "записано предложений: 0" in capsys.readouterr().out


def _asked(monkeypatch, fail=(), **extra):
    """The fake model; returns the fact ids of every call. A call that mentions a word of `fail` gives no answer."""
    calls = []

    async def ask_claude(user, *, usage_out, **kw):
        usage_out.update(input_tokens=1000, output_tokens=100)
        ids = [int(line.split(" |")[0]) for line in user.splitlines() if line.split(" |")[0].isdigit()]
        calls.append(ids)
        return "" if any(word in user for word in fail) else answer(ids, "чай", **extra)

    monkeypatch.setattr(script, "ask_claude", ask_claude)
    return calls


def _run(*more):
    assert script.main(["--source", "import_claude", "--user-id", MARK, *more]) == 0


def test_a_processed_fact_is_not_sent_again_until_it_changes(monkeypatch, capsys):
    pid, other = insert_person(MARK, "Маша"), insert_person(MARK, "Игорь")
    a, b = fact("Маша любит чай", pid), fact("Маша живёт у моря", pid, axis=5)
    calls = _asked(monkeypatch)
    _run()                                                  # a dry run marks nothing
    _run("--apply")
    assert sorted(calls) == [[a], [a], [b], [b]] and repo.live(MARK) == []
    assert "отмечено обработанными фактов: 2" in capsys.readouterr().out

    calls.clear()
    stamp = row(a).updated_at
    _run("--apply")
    _run()
    assert calls == [] and "уже обработанных, модели не отправляются: 2" in capsys.readouterr().out
    import_repo.review(MARK, "approve", ids=[a])
    import_repo.review(MARK, "reset", ids=[a])              # a change of status and back is not a change of the fact
    assert row(a).updated_at != stamp
    _run("--apply")
    assert calls == []

    for column, value in (("fact_text", "Маша любит какао"), ("category", "🏠 Быт"), ("person_id", other)):
        with get_engine().begin() as c:
            c.execute(text(f"UPDATE memories SET {column} = :v WHERE id = :i"), {"v": value, "i": a})
        calls.clear()
        _run("--apply")
        assert calls == [[a]], column


def test_a_fact_without_an_answer_is_asked_about_again(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша живёт у моря", pid, axis=5)
    calls = _asked(monkeypatch, fail=("моря",))
    _run("--apply")
    calls.clear()
    _run("--apply")
    assert calls == [[b]] and row(a).cleanup_mark and row(b).cleanup_mark is None


def test_a_fact_that_stays_as_it_is_gets_no_proposal(monkeypatch, capsys):
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid)
    _fake_model(monkeypatch)                      # one fact, its subject, not stale: only the wording and category differ
    assert script.main(["--source", "import_claude", "--user-id", MARK, "--apply"]) == 0
    out = capsys.readouterr().out
    assert "остаются как есть, без предложения: 1" in out and "записано предложений: 0" in out
    assert repo.live(MARK) == [] and [f["id"] for f in import_repo.facts(MARK, person_id=pid)] == [a]


@pytest.mark.parametrize("change,needed", [
    ({}, False), ({"category": "🏠 Быт", "summary": "другими словами"}, False),
    ({"fact_ids": [1, 2]}, True), ({"subject_ok": False}, True), ({"to_self": True}, True), ({"stale": True}, True),
])
def test_what_needs_a_decision(change, needed):
    assert clean.needs_decision(proposal([1], **change) if "fact_ids" not in change and "summary" not in change
                                else clean.Proposal(**{**vars(proposal([1])), **change})) is needed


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


def test_the_owners_lock_on_a_source_stays_on_the_summary_and_undo_leaves_the_sources_as_they_were():
    pid = insert_person(MARK, "Маша")
    a = fact("Маша любит чай", pid, day=date(2029, 1, 1))
    b = fact("Маша пьёт зелёный чай", pid, day=date(2029, 5, 1))
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET locked = true WHERE id = :i"), {"i": b})
    gid = saved(a, b)
    result, _ = repo.accept(MARK, gid)
    assert row(result).locked is True and (row(a).locked, row(b).locked) == (False, True)      # the summary holds both texts: it is locked
    repo.undo(MARK, gid)
    assert row(result) is None and (row(a).locked, row(b).locked) == (False, True)
    c_ = fact("Маша любит кофе", pid)
    d = fact("Маша пьёт кофе с молоком", pid)
    result2, _ = repo.accept(MARK, saved(c_, d))
    assert row(result2).locked is False                                                          # no lock on any source: none on the summary


def test_a_summary_that_replaces_a_locked_fact_is_locked_and_undo_removes_it():
    pid = insert_person(MARK, "Маша")
    old = fact("Маша любит чай", pid, status="confirmed", source="manual")
    a = fact("Маша теперь любит кофе", pid, day=date(2029, 1, 1))
    b = fact("Маша пьёт кофе с молоком", pid, day=date(2029, 5, 1))
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET locked = true WHERE id = :i"), {"i": old})
        c.execute(text("UPDATE memories SET replaces_id = :o WHERE id = :i"), {"o": old, "i": a})
    gid = saved(a, b)
    result, _ = repo.accept(MARK, gid)
    assert row(result).locked is True and row(result).locked_from == old and row(old).locked is True
    repo.undo(MARK, gid)
    assert row(result) is None and row(old).locked is True and row(old).is_current is True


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


def _kept_fields(fact_id):
    r = row(fact_id)
    return (r.review_status, r.is_archived, r.fact_text, r.category, r.person_id, r.related_to, r.merged_into, r.updated_at)


def test_rejecting_a_proposal_leaves_its_facts_as_they_were():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    gid = saved(a, b, stale=True)
    before = _kept_fields(a), _kept_fields(b)
    assert sorted(repo.reject(MARK, gid)) == [a, b]
    assert (_kept_fields(a), _kept_fields(b)) == before and row(a).review_status == "pending"
    assert repo.live(MARK) == [] and [f["id"] for f in import_repo.facts(MARK, person_id=pid)] == [a, b]
    assert clean.pending_facts(MARK, SOURCES, new_only=True) == []      # the same is not proposed again

    import_repo.review(MARK, "approve", ids=[a])                        # handled in the list, then the proposal reopened
    assert sorted(repo.undo(MARK, gid)) == [a, b]
    assert row(a).review_status == "confirmed" and row(b).review_status == "pending" and repo.live(MARK) == []


def test_rejecting_the_facts_is_a_separate_decision_and_can_be_undone():
    pid = insert_person(MARK, "Маша")
    a, b = fact("Маша любит чай", pid), fact("Маша пьёт чай", pid)
    gid = saved(a, b)
    assert sorted(repo.reject_facts(MARK, gid)) == [a, b] and row(a).review_status == row(b).review_status == "rejected"
    repo.undo(MARK, gid)
    assert row(a).review_status == row(b).review_status == "pending"
    assert [g["id"] for g in repo.live(MARK)] == [gid]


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
    for act in (repo.accept, repo.reject, repo.reject_facts, repo.undo):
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


def test_a_card_counts_once_and_feelings_move_to_the_owner_card():
    me, masha = insert_person(MARK, "Кай", is_self=True), insert_person(MARK, "Маша")
    a, b = fact("скучает по ней", masha), fact("любит чай", masha)
    repo.save(MARK, [proposal([a], "Маша: скучает по ней", to_self=True, category="💞 Отношения", card_id=a),
                     proposal([b], "любит чай", card_id=a)], "test-model")
    live = repo.live(MARK)
    assert repo.count(MARK) == 1 and [g["card"] for g in live] == [a, a]
    result, _ = repo.accept(MARK, live[0]["id"])
    assert (row(result).person_id, row(result).related_to, row(result).category) == (me, "Кай", "💞 Отношения")
    assert row(a).merged_into == result and row(b).person_id == masha and repo.count(MARK) == 1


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
    url = f"/api/memory/import/cleanup/{gid}"
    assert client.post(url, json={"action": "reject"}).json() == {"ids": [a, b]} and row(a).review_status == "pending"
    assert client.post(url, json={"action": "undo"}).json() == {"ids": [a, b]}
    assert client.post(url, json={"action": "reject_facts"}).json() == {"ids": [a, b]} and row(a).review_status == "rejected"
    assert client.post("/api/memory/import/cleanup/0", json={"action": "reject"}).status_code == 404
