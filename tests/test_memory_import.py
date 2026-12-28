"""tests/test_memory_import.py — import of exported facts (ADR-0053): subjects by code, duplicates, pending rows, review.

All names and facts are fictional; embeddings are faked, no network."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, text

from core import memory_import as imp
from core.db import get_engine
from core.rag import _vec_literal
from core.repos import pg_memory_import_repo as repo
from core.repos.memories_table import memories
from core.repos.people_tables import people
from scripts import import_claude_memory as script
from tests._people_helpers import insert_person

MARK, OTHER = "test-import-user", "test-import-other"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id.in_([MARK, OTHER])))
        c.execute(delete(people).where(people.c.user_id.in_([MARK, OTHER])))
        c.exec_driver_sql("DELETE FROM cats WHERE user_id IN (%s, %s)", (MARK, OTHER))


@pytest.fixture(autouse=True)
def env():
    _clean()
    yield
    _clean()


def person(name, user=MARK, **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(user, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, user, pid)
    return pid


def cat(name="Рыжик"):
    from core.repos import pg_cats_repo
    with get_engine().begin() as c:
        cid = c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, :n) RETURNING id"), {"u": MARK, "n": name}).scalar_one()
        pg_cats_repo.sync_norm(c, cid)
    return cid


def vec(*axis):
    """A unit vector of the table's dimension: the same axes → cosine 1, different → 0."""
    v = [0.0] * 1024
    for i, weight in axis:
        v[i] = weight
    return v


def embed_by(table):
    """Each text gets the vector of the first marker it contains, else its own axis."""
    seen = {}

    def embed(texts):
        out = []
        for t in texts:
            for marker, v in table.items():
                if marker in t:
                    out.append(v)
                    break
            else:
                out.append(vec((100 + seen.setdefault(t, len(seen)), 1.0)))
        return out

    return embed


def fact(n, about="я", text_="любит чай с мятой", category="🛒 Предпочтения", sources=("проект-один",), original=None):
    return {"n": n, "about": about, "category": category, "fact": text_, "original": original or f"цитата {n}: {text_}",
            "sources": list(sources), "stated_at": "2026-03-05"}


def existing(fact_text, *, person_id=None, embedding=None, source="manual", status="confirmed", related="", quote=None, **more):
    with get_engine().begin() as c:
        i = c.execute(insert(memories).values(
            fact_text=fact_text, key_name="", category="🛒 Предпочтения", user_id=MARK, person_id=person_id, source=source,
            review_status=status, related_to=related, source_quote=quote, **more).returning(memories.c.id)).scalar_one()
        if embedding is not None:
            c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                      {"e": _vec_literal(embedding), "i": i})
    return i


def rows():
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE user_id = :u AND source = :s ORDER BY id"),
                         {"u": MARK, "s": imp.SOURCE}).mappings().all()


def plan(facts, table=None):
    return imp.build_plan(MARK, facts, embed=embed_by(table or {}))


# ── subjects ─────────────────────────────────────────────────────────────────

def test_self_person_alias_and_cat_are_found_by_code():
    me = person("Кай", is_self=True)
    masha = person("Маша Лисова", aliases=["Мышка"])
    cid = cat("Рыжик")
    assert (imp.resolve_subject(MARK, "я").kind, imp.resolve_subject(MARK, "я").id) == ("self", me)
    for about in ("Маша", "Маша Лисова", "Мышка"):
        s = imp.resolve_subject(MARK, about)
        assert (s.kind, s.id) == ("person", masha), about
    assert (imp.resolve_subject(MARK, "Рыжик").kind, imp.resolve_subject(MARK, "Рыжик").id) == ("cat", cid)


def test_zero_or_several_matches_are_a_question_and_rejected_cards_are_marked():
    person("Кай", is_self=True)
    a, b = person("Игорь"), person("Игорь")
    gone = person("Пончик", status="rejected")
    assert imp.resolve_subject(MARK, "Игорь").kind is None
    assert {c["id"] for c in imp.resolve_subject(MARK, "Игорь").candidates} == {a, b}
    s = imp.resolve_subject(MARK, "Пончик")
    assert s.kind is None and s.candidates == [{"type": "person", "id": gone, "name": "Пончик", "rejected": True}]
    assert imp.resolve_subject(MARK, "Тучка").candidates == []


def test_a_name_of_several_words_matches_the_whole_phrase_only():
    igor = person("Игорь")
    s = imp.resolve_subject(MARK, "Игорь Тестов")
    assert s.kind is None and [c["id"] for c in s.candidates] == [igor]           # offered, not chosen


def test_kinship_words_use_other_names_and_family_cards():
    mum = person("Тамара", relation="family", about="мама")
    gran = person("Нина", aliases=["бабушка"])
    person("Мама Пончика", relation="friend")
    assert imp.resolve_subject(MARK, "мама").id == mum
    assert imp.resolve_subject(MARK, "бабушка").id == gran
    assert imp.resolve_subject(MARK, "отец").kind is None


def test_another_owner_is_never_a_candidate():
    person("Маша", user=OTHER)
    assert imp.resolve_subject(MARK, "Маша").candidates == []


# ── duplicates and writing ───────────────────────────────────────────────────

def test_dry_plan_writes_nothing_and_apply_writes_pending_rows():
    me = person("Кай", is_self=True)
    masha = person("Маша")
    facts = [fact(1), fact(2, "Маша", "рисует акварелью", "👥 Люди", sources=("проект-один", "проект-два")),
             fact(3, "Тучка", "незнакомое имя")]
    p = plan(facts)
    assert rows() == []
    assert [x["row"]["n"] for x in p.write] == [1, 2] and [q["n"] for q in p.questions] == [3]
    assert imp.apply_plan(MARK, p) == 2
    first, second = rows()
    assert (first["fact_text"], first["source_quote"], first["review_status"], first["person_id"]) == (
        "любит чай с мятой", "цитата 1: любит чай с мятой", "pending", me)
    assert (second["person_id"], second["category"], list(second["import_sources"])) == (
        masha, "👥 Люди", ["проект-один", "проект-два"])
    assert second["key_name"].startswith(f"person_{masha}_") and second["related_to"] == "Маша"
    assert str(first["source_message_date"]) == "2026-03-05"
    again = plan(facts)
    assert again.write == [] and again.already == [1, 2]


def test_a_cat_fact_gets_the_cat_and_the_closed_block():
    cid = cat("Рыжик")
    imp.apply_plan(MARK, plan([fact(1, "Рыжик", "боится пылесоса", "🐾 Коты")]))
    row = rows()[0]
    assert (row["cat_id"], row["person_id"], row["cat_block"]) == (cid, None, "unsorted")


def test_exact_duplicates_are_counted_and_not_written():
    me = person("Кай", is_self=True)
    masha = person("Маша")
    a = existing("Любит чай с мятой!", person_id=me)
    b = existing("Маша: рисует акварелью", person_id=masha, related="Маша")
    c = existing("кофе не пьёт", status="rejected")                    # a refused fact does not come back
    existing("любит гулять", person_id=masha)                          # the same words about somebody else
    p = plan([fact(1), fact(2, "Маша", "рисует акварелью"), fact(3, text_="другой пересказ", original="кофе не пьет"),
              fact(4, text_="любит гулять")])
    assert p.exact == [{"n": 1, "id": a}, {"n": 2, "id": b}, {"n": 3, "id": c}]
    assert [x["row"]["n"] for x in p.write] == [4]


def test_near_duplicates_are_written_and_reported_with_the_pair():
    me = person("Кай", is_self=True)
    near = existing("обожает мятный чай", person_id=me, embedding=vec((1, 1.0)))
    existing("не выносит жару", person_id=me, embedding=vec((2, 1.0)))
    p = plan([fact(1, text_="чай с мятой — любимый"), fact(2, text_="выносит жару спокойно")],
             {"мятой": vec((1, 1.0)), "жару": vec((2, 1.0))})
    assert p.near == [{"n": 1, "id": near, "cos": 1.0}]                  # the opposite polarity is not a pair
    assert [x["row"]["n"] for x in p.write] == [1, 2]
    imp.apply_plan(MARK, p)
    with get_engine().connect() as c:
        n = c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND source = :s AND embedding IS NOT NULL"),
                      {"u": MARK, "s": imp.SOURCE}).scalar()
    assert n == 2


def test_apply_refuses_when_embeddings_are_unavailable():
    person("Кай", is_self=True)
    p = imp.build_plan(MARK, [fact(1)], embed=lambda texts: [])
    assert p.near_checked is False
    with pytest.raises(RuntimeError):
        imp.apply_plan(MARK, p)
    assert rows() == []


def test_imported_pending_facts_are_not_read_by_search():
    from core import memory_search as ms
    person("Кай", is_self=True)
    imp.apply_plan(MARK, plan([fact(1, text_="зюзябрикс любит чай")]))
    with get_engine().connect() as c:
        params: dict = {"u": MARK}
        assert c.execute(text(f"SELECT count(*) FROM memories WHERE user_id = :u AND {ms.filters_sql(params, MARK)}"),
                         params).scalar() == 0


def test_the_script_is_dry_by_default_and_prints_no_fact_text(tmp_path, capsys, monkeypatch):
    person("Кай", is_self=True)
    monkeypatch.setattr(imp, "_embed", lambda texts, input_type="document": [vec((5, 1.0)) for _ in texts])
    path = tmp_path / "facts.json"
    path.write_text(json.dumps([fact(1, text_="секретная-формулировка"), fact(2, "Тучка", "вторая-формулировка")]), "utf-8")
    assert script.main([str(path), "--user-id", MARK]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "формулировка" not in out and "«Тучка» (1): n = 2" in out and rows() == []
    assert script.main([str(path), "--user-id", MARK, "--apply"]) == 0
    assert len(rows()) == 1


def test_a_broken_file_is_refused(tmp_path):
    path = tmp_path / "facts.json"
    for bad in ({"n": 1}, [{"n": 1}], [fact(1), fact(1)]):
        path.write_text(json.dumps(bad), "utf-8")
        with pytest.raises(ValueError):
            imp.load_facts(str(path))


# ── review ───────────────────────────────────────────────────────────────────

def _imported():
    me = person("Кай", is_self=True)
    masha = person("Маша")
    imp.apply_plan(MARK, plan([fact(1), fact(2, "Маша", "рисует", sources=("проект-один", "проект-два")),
                               fact(3, text_="бегает по утрам", sources=("проект-два",))]))
    return me, masha


def statuses():
    return [r["review_status"] for r in rows()]


def test_groups_by_project_and_by_subject():
    me, masha = _imported()
    g = repo.groups(MARK)
    assert g["pending"] == 3
    assert {(p["project"], p["pending"]) for p in g["projects"]} == {("проект-один", 2), ("проект-два", 2)}
    assert [(s["person_id"], s["is_self"], s["pending"]) for s in g["subjects"]] == [(me, True, 2), (masha, False, 1)]
    assert repo.groups(OTHER) == {"pending": 0, "cards": 0, "projects": [], "subjects": [], "sections": []}


def test_pending_facts_with_a_section_are_listed_by_subject_and_section_and_a_section_is_accepted_and_undone():
    me, masha = _imported()
    from core.repos import pg_memory_taxonomy_repo as taxonomy
    likes, who = taxonomy.sections()["person.likes"], taxonomy.sections()["person.who"]
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET section_id = NULL WHERE user_id = :u"), {"u": MARK})
        for fact_text, section in (("рисует", likes), ("бегает по утрам", who)):
            c.execute(text("UPDATE memories SET section_id = :s WHERE user_id = :u AND fact_text = :t"),
                      {"s": section.id, "u": MARK, "t": fact_text})
    sections = repo.groups(MARK)["sections"]
    assert [(x["person_id"], x["section"], x["pending"]) for x in sections] == [
        (me, f"{who.topic_name} → {who.name}", 1), (masha, f"{likes.topic_name} → {likes.name}", 1)]
    mine = sections[1]
    assert [f["text"] for f in repo.facts(MARK, person_id=masha, section_id=likes.id)] == ["рисует"]
    assert repo.facts(MARK, person_id=masha, section_id=who.id) == []
    assert repo.review(MARK, "approve", ids=mine["ids"]) == mine["ids"], "«Принять раздел» confirms exactly these facts"
    assert [x["person_id"] for x in repo.groups(MARK)["sections"]] == [me]
    assert repo.review(MARK, "reset", ids=mine["ids"]) == mine["ids"], "and the undo puts them back"
    assert len(repo.groups(MARK)["sections"]) == 2


def test_approve_reject_a_group_and_undo():
    _, masha = _imported()
    changed = repo.review(MARK, "approve", project="проект-два")
    assert len(changed) == 2 and statuses() == ["pending", "confirmed", "confirmed"]
    assert repo.review(MARK, "reset", ids=changed) == changed and statuses() == ["pending"] * 3
    assert len(repo.review(MARK, "reject", person_id=masha)) == 1 and statuses() == ["pending", "rejected", "pending"]
    assert [f["text"] for f in repo.facts(MARK, project="проект-один")] == ["любит чай с мятой"]


def test_review_touches_only_imported_rows_of_the_owner():
    me, _ = _imported()
    own = existing("обычный факт на проверке", person_id=me, status="pending", source="auto")
    assert own not in repo.review(MARK, "approve", ids=[own])
    assert own not in repo.review(MARK, "approve", person_id=me)
    assert repo.review(OTHER, "reject", ids=[r["id"] for r in rows()]) == []
    assert repo.review(MARK, "approve") == [] and repo.review(MARK, "reset", project="проект-один") == []


def test_review_routes(monkeypatch):
    from miniapp.backend.app import app
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_import as route

    async def user_id(tg_id):
        return MARK

    monkeypatch.setattr(route, "get_user_id", user_id)
    app.dependency_overrides[current_user_id] = lambda: 700000795
    try:
        _imported()
        c = TestClient(app)
        assert c.get("/api/memory/import/groups").json()["pending"] == 3
        items = c.get("/api/memory/import/facts", params={"project": "проект-два"}).json()["facts"]
        assert [(f["about"], f["text"]) for f in items] == [("Маша", "рисует"), ("я", "бегает по утрам")]
        r = c.post("/api/memory/import/review", json={"action": "approve", "ids": [items[0]["id"]]})
        assert r.json() == {"changed": 1, "ids": [items[0]["id"]]}
        for body in ({"action": "approve"}, {"action": "reset", "project": "проект-два"}, {"action": "erase", "ids": [1]}):
            assert c.post("/api/memory/import/review", json=body).status_code == 422
    finally:
        app.dependency_overrides.pop(current_user_id, None)
    assert TestClient(app).get("/api/memory/import/groups").status_code == 401


# ── several imports (round two) ──────────────────────────────────────────────

def test_the_source_of_a_row_follows_the_prefix_and_review_shows_every_import():
    me = person("Кай", is_self=True)
    p = plan([fact(1, sources=("claude:account",)), fact(2, text_="носит синее", sources=("olya:документ",)),
              fact(3, text_="играет в шахматы", sources=("chatgpt:memory",)), fact(4, text_="пьёт воду", sources=())])
    assert imp.apply_plan(MARK, p) == 4
    with get_engine().connect() as c:
        got = [r[0] for r in c.execute(text("SELECT source FROM memories WHERE user_id = :u ORDER BY id"), {"u": MARK})]
    assert got == ["import_claude", "import_olya_doc", "import_chatgpt", "import_claude"]
    assert repo.groups(MARK)["pending"] == 4
    assert len(repo.facts(MARK, person_id=me)) == 4
    assert len(repo.review(MARK, "approve", project="chatgpt:memory")) == 1


def test_a_later_import_sees_the_earlier_one():
    person("Кай", is_self=True)
    vector = vec((1, 1.0))
    first = plan([fact(1, sources=("claude:account",)), fact(2, text_="бегает по утрам")], {"бегает": vector})
    assert imp.apply_plan(MARK, first) == 2
    later = plan([fact(7, sources=("chatgpt:memory",)), fact(8, text_="по утрам пробежка", sources=("chatgpt:memory",))],
                 {"пробежка": vector})
    assert later.already == [7]                                       # the same text about the same person: same key
    assert [x["row"]["n"] for x in later.write] == [8]
    assert [p["n"] for p in later.near] == [8]                        # close in meaning to a row of the first import


def test_an_unknown_source_prefix_is_refused(tmp_path):
    path = tmp_path / "facts.json"
    path.write_text(json.dumps([fact(1, sources=("другое:место",))]), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown source prefix"):
        imp.load_facts(str(path))


def _row(n, fact, about="я", day="2029-01-01", source="chatgpt:a.md"):
    return {"n": n, "about": about, "category": "🗂 Прочее", "fact": fact, "original": fact, "sources": [source], "stated_at": day}


def test_collapse_merges_the_same_meaning_and_keeps_the_newest_with_all_sources():
    rows_ = [_row(1, "любит чай"), _row(2, "очень любит чай", day="2030-05-01", source="chatgpt:b.md"),
             _row(3, "не любит чай"), _row(4, "любит чай", about="Маша"), _row(5, "живёт у моря")]
    out = imp.collapse(rows_, embed_by({"чай": vec((0, 1.0))}))
    assert [r["n"] for r in out] == [1, 3, 4, 5]
    assert (out[0]["fact"], out[0]["stated_at"], out[0]["sources"]) == ("очень любит чай", "2030-05-01", ["chatgpt:a.md", "chatgpt:b.md"])


def test_collapse_refuses_without_embeddings():
    with pytest.raises(RuntimeError):
        imp.collapse([_row(1, "любит чай")], lambda texts: [])


def test_chats_are_one_project_group_on_the_review_screen():
    me = person("Кай", is_self=True)
    a = existing("любит чай", person_id=me, status="pending", source="import_chatgpt", import_sources=["chatgpt:a.md", "chatgpt:b.md"])
    b = existing("любит море", person_id=me, status="pending", source="import_chatgpt", import_sources=["chatgpt:c.md"])
    assert repo.groups(MARK)["projects"] == [{"project": "ChatGPT", "pending": 2}]
    assert [f["id"] for f in repo.facts(MARK, project="ChatGPT")] == [a, b]
    assert repo.review(MARK, "approve", project="ChatGPT") == [a, b]


# ── reserved categories ──────────────────────────────────────────────────────

def test_every_category_the_budget_and_the_dictionary_read_is_reserved():
    from core.budget import BUDGET_ALL_CATEGORIES
    from core.memory import FIGURANT_CATEGORY
    from core.memory_reserved import ORDINARY_FOR, ordinary_category

    assert set(BUDGET_ALL_CATEGORIES) | {FIGURANT_CATEGORY} <= set(ORDINARY_FOR)
    assert not set(ORDINARY_FOR.values()) & set(ORDINARY_FOR)
    assert ordinary_category("Цели") == ordinary_category("🎯 Цели") == "🗂 Прочее"
    assert ordinary_category("🏥 Здоровье") == "🏥 Здоровье" and ordinary_category("") == ""


def test_the_import_moves_reserved_categories_and_says_how_many():
    person("Кай", is_self=True)
    facts = [{**_row(1, "хочет поехать к морю"), "category": "🎯 Цели"}, {**_row(2, "кот значит сосед"), "category": "Фигуранты"}]
    plan = imp.build_plan(MARK, facts, embed=embed_by({}))
    assert [x["row"]["category"] for x in plan.write] == ["🗂 Прочее", "👥 Люди"]
    assert "перенесено из служебных категорий: 2" in script.report(facts, plan) and facts[0]["category"] == "🎯 Цели"
    imp.apply_plan(MARK, plan)
    with get_engine().connect() as c:
        stored = [r[0] for r in c.execute(text("SELECT category FROM memories WHERE user_id = :u ORDER BY id"), {"u": MARK})]
    assert stored == ["🗂 Прочее", "👥 Люди"]


# ── the quote outweighs the model's `about` ──────────────────────────────────

def _namesakes():
    """Two bearers of one first name: only the second has it as a one-word other name, so the index alone finds it alone."""
    first = person("Саня Пончик", aliases=["Саша Пончик"])
    second = person("Александр Рыжиков", aliases=["Саша", "Рыжиков"])
    return first, second


def test_a_full_name_in_the_quote_wins_over_a_bare_first_name():
    pid, other = _namesakes()
    got = imp.resolve_subject(MARK, "Саша", "Саша Пончик опять опоздал")
    assert (got.kind, got.id) == ("person", pid)
    assert imp.resolve_subject(MARK, "Саша", "это всё Рыжиков").id == other


def test_a_bare_first_name_of_two_cards_is_a_question():
    pid, other = _namesakes()
    for quote in ("Саша опять опоздал", ""):
        got = imp.resolve_subject(MARK, "Саша", quote)
        assert got.kind is None and sorted(c["id"] for c in got.candidates) == [pid, other]


def test_a_quote_naming_somebody_else_instead_is_a_question():
    pid, other = _namesakes()
    igor = person("Игорь Тучкин", aliases=["Игорь"])
    got = imp.resolve_subject(MARK, "Игорь", "он злится на Рыжикова")
    assert got.kind is None and sorted(c["id"] for c in got.candidates) == [other, igor]
    assert imp.resolve_subject(MARK, "Игорь", "Игорь злится на Рыжикова").id == igor


def test_the_plan_reads_the_quote_of_every_row():
    person("Кай", is_self=True)
    pid, other = _namesakes()
    rows_in = [fact(1, about="Саша", text_="часто опаздывает", original="Саша Пончик часто опаздывает"),
               fact(2, about="Саша", text_="любит море", original="Рыжиков любит море"),
               fact(3, about="Саша", text_="пьёт чай", original="Саша пьёт чай")]
    p = plan(rows_in)
    assert [x["subject"].id for x in p.write] == [pid, other] and [q["n"] for q in p.questions] == [3]


# ── checking what is already written ─────────────────────────────────────────

def _written(n, person_id, quote):
    with get_engine().begin() as c:
        return c.execute(text(
            "INSERT INTO memories (fact_text, key_name, category, source, related_to, user_id, person_id, review_status, "
            "source_quote) VALUES (:f, :k, '👥 Люди', 'import_chatgpt', 'x', :u, :p, 'pending', :q) RETURNING id"),
            {"f": f"факт {n}", "k": f"k{n}", "u": MARK, "p": person_id, "q": quote}).scalar_one()


def test_only_the_clear_cases_are_moved_and_they_stay_pending(monkeypatch, capsys):
    from scripts import check_fact_subjects as audit

    pid, other = _namesakes()
    clear, bare = _written(1, other, "Саша Пончик опаздывает"), _written(2, other, "Саша опаздывает")
    monkeypatch.setattr(audit, "_embed", lambda texts, input_type: [vec((3, 1.0))])
    assert audit.main(["--user-id", MARK]) == 0
    assert "DRY RUN" in capsys.readouterr().err
    assert audit.main(["--user-id", MARK, "--apply"]) == 0
    out = capsys.readouterr()
    assert "'moved': 1" in out.err and "Саша" not in out.err
    with get_engine().connect() as c:
        got = {r.id: r for r in c.execute(text(
            "SELECT id, person_id, related_to, key_name, review_status, embedding IS NOT NULL AS indexed FROM memories "
            "WHERE user_id = :u"), {"u": MARK})}
    moved = got[clear]
    assert (moved.person_id, moved.related_to, moved.review_status, moved.indexed) == (pid, "Саня Пончик", "pending", True)
    assert moved.key_name.startswith(f"person_{pid}_") and got[bare].person_id == other


# ── one rule for every write path ────────────────────────────────────────────

def test_mcp_refuses_a_shared_first_name_and_follows_a_full_name():
    from core import mcp_memory as mcp

    pid, other = _namesakes()
    with pytest.raises(mcp.McpMemoryError) as e:
        mcp.resolve_target(MARK, "Саша", None, None, None, "часто опаздывает")
    assert e.value.code == "ambiguous_person" and sorted(c["id"] for c in e.value.candidates) == [pid, other]
    assert mcp.resolve_target(MARK, "Саша", None, None, None, "Саша Пончик опаздывает").id == pid
    assert mcp.resolve_target(MARK, "Саша", other, None, None, "Саша Пончик опаздывает").id == other   # chosen by the owner


def test_the_bot_asks_about_a_shared_first_name():
    from core import memory as mem
    from core import memory_routing as routing

    pid, other = _namesakes()
    asked = routing.route_subject("запомни: Саша любит море", "👥 Люди", "Саша", "", MARK)
    assert asked["to"] == "choose" and sorted(c["id"] for c in asked["candidates"]) == [pid, other]
    assert routing.route_subject("запомни: Саша Пончик любит море", "👥 Люди", "Саша", "", MARK) == {"to": "keep"}
    assert mem._single_person(MARK, "Саша", "Саша Пончик любит море")["id"] == pid
    assert mem._single_person(MARK, "Саша", "Саша любит море") is None
    assert mem._shared_name(MARK, "Саша", "Саша любит море")


# ── the filter of chat exports (#489): a refused fact is only a number ───────

def _filtered_file(tmp_path):
    return [
        fact(1, text_="любит зелёный чай"),
        fact(2, "Тучка", "ходит к гинекологу", original="Тучка была у гинеколога"),
        fact(3, "Маша Тестова", "Маше 27 лет", original="Маше 27 лет"),
        fact(4, text_="хочет умереть", original="хочу умереть"),
        fact(5, "Тучка", "любит сметану", original="  "),
        fact(6, "Олег Образцов", "рисует акварелью", original="Олег рисует акварелью"),
    ]


def test_refused_facts_are_not_planned_not_asked_and_not_counted_anywhere_but_the_counter():
    person("Кай", is_self=True)
    person("Маша Тестова")
    person("Олег Образцов")
    got = plan(_filtered_file(None))
    assert sorted(x["row"]["n"] for x in got.write) == [1, 6]
    assert got.dropped == {"sexual": 1, "identity": 1, "self_harm": 1, "no_quote": 1}
    assert got.questions == [] and got.exact == [] and got.near == [] and got.already == []   # nothing of them left


def test_the_script_reports_numbers_by_reason_and_never_a_text_or_an_n(tmp_path, capsys, monkeypatch):
    person("Кай", is_self=True)
    person("Маша Тестова")
    person("Олег Образцов")
    monkeypatch.setattr(imp, "_embed", lambda texts, input_type="document": [vec((5, 1.0)) for _ in texts])
    path = tmp_path / "facts.json"
    path.write_text(json.dumps(_filtered_file(None)), "utf-8")
    assert script.main([str(path), "--user-id", MARK, "--apply"]) == 0
    out = capsys.readouterr().out
    assert "фактов в файле: 6" in out
    assert "отброшено фильтром, нигде не записано: 4 (self_harm: 1, sexual: 1, identity: 1, no_quote: 1)" in out
    for secret in ("гинеколог", "27", "умереть", "сметан", "Тучка"):
        assert secret not in out
    assert sorted(r["fact_text"] for r in rows()) == ["любит зелёный чай", "рисует акварелью"]
    with get_engine().connect() as c:
        stored = c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND (fact_text ~ 'гинеколог|27 лет|умереть|сметан' "
                                "OR source_quote ~ 'гинеколог|27 лет|умереть')"), {"u": MARK}).scalar()
    assert stored == 0


def test_the_collapse_file_does_not_keep_a_refused_fact(tmp_path, monkeypatch):
    person("Кай", is_self=True)
    monkeypatch.setattr(imp, "_embed", lambda texts, input_type="document": [vec((i, 1.0)) for i, _ in enumerate(texts)])
    path, out = tmp_path / "facts.json", tmp_path / "collapsed.json"
    path.write_text(json.dumps([fact(1, text_="любит зелёный чай"), fact(2, text_="сдала мазок на инфекции", original="сдала мазок на инфекции")]), "utf-8")
    assert script.main([str(path), "--user-id", MARK, "--collapse-to", str(out)]) == 0
    saved = out.read_text("utf-8")
    assert "зелёный чай" in saved and "мазок" not in saved
