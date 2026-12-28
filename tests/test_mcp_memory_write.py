"""tests/test_mcp_memory_write.py — запись в Память и отмена для kai-mcp: POST /api/mcp/memory/remember и /undo (ADR-0049).

Путь авторизации настоящий, база настоящая (memories, people, cats, mcp_memory_writes), LLM не вызывается вообще, Telegram
подменён. Все данные вымышленные: Кай (владелец), Маша и Игорь (другие люди), кот Рыжик; слово «зюзябрикс» — маркер поиска.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, insert, text

from core import mcp_memory as rules
from core import memory_search as ms
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import TopicScope
from core.repos.memories_table import memories
from core.repos.people_tables import people
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth,
                             mcp_memory_write_auth as gate, mcp_practice_auth, mcp_read_auth, mcp_write_auth, sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_memory as search_route
from miniapp.backend.routes import mcp_memory_write as route
from tests._people_helpers import insert_person

from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-memory-write-" + "c4" * 8              # вымышленные, > 32 символов, разные
TOKEN_READ = "test-only-mcp-memory-read-" + "d7" * 8
OWNER = 700000778
MARK, OTHER_MARK = "test-mcp-mwrite-user", "test-mcp-mwrite-other"
H = {"Authorization": f"Bearer {TOKEN}"}
HR = {"Authorization": f"Bearer {TOKEN_READ}"}
REMEMBER, UNDO, SEARCH = "/api/mcp/memory/remember", "/api/mcp/memory/undo", "/api/mcp/memory/search"
PROPOSE = "/api/mcp/memory/propose"        # наблюдения (ADR-0050) идут под тем же токеном
W = "зюзябрикс"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id.in_([MARK, OTHER_MARK])))     # журнал уходит каскадом
        c.execute(delete(people).where(people.c.user_id.in_([MARK, OTHER_MARK])))
        c.exec_driver_sql("DELETE FROM cats WHERE user_id IN (%s, %s)", (MARK, OTHER_MARK))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_memory_write_token", TOKEN)
    monkeypatch.setattr(config, "mcp_memory_write_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_write_topics", "")
    monkeypatch.setattr(config, "mcp_memory_read_token", TOKEN_READ)
    monkeypatch.setattr(config, "mcp_memory_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_read_topics", "")
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    # Словарные фильтры и узкий список тем — профиль для будущих агентов (`TopicScope`); токен kai-mcp его не использует
    # (tests/test_mcp_memory_trusted.py). Здесь роут получает узкий профиль, чтобы тот оставался под проверкой.
    monkeypatch.setattr(route, "TrustedScope", TopicScope)
    monkeypatch.setattr(search_route, "TrustedScope", TopicScope)
    from miniapp.backend import mcp_notes_auth
    for mod in (gate, mcp_memory_auth, mcp_read_auth, mcp_write_auth, mcp_practice_auth, mcp_notes_auth, cats_read_auth,
                sitter_lists_auth, care_write_auth, care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_remember_limiter", route.DailyLimiter(rules.REMEMBER_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(rules.UNDO_LIMIT_PER_DAY))
    monkeypatch.setattr(search_route, "_limiter", search_route.DailyLimiter(search_route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    monkeypatch.setattr(search_route, "get_user_id", user_id)
    import core.claude_client as cc
    boom = AsyncMock(side_effect=AssertionError("запись в Память из MCP не должна звать LLM"))
    monkeypatch.setattr(cc, "_create_message", boom)
    monkeypatch.setattr(ms, "ask_claude", boom)
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: [])                  # Voyage недоступен: только FTS
    import core.memory_rag as rag
    monkeypatch.setattr(rag, "_embed", lambda *a, **k: [])
    tg, alerts = AsyncMock(return_value=True), AsyncMock(return_value=True)
    monkeypatch.setattr(route, "notify_user", tg)
    import core.bot_notify as bn
    monkeypatch.setattr(bn, "notify_log_group", alerts)
    _clean()
    yield SimpleNamespace(llm=boom, tg=tg, alerts=alerts)
    _clean()


def _me():
    return insert_person(MARK, "Кай", is_self=True, status="confirmed")


def _other(name="Маша", user=MARK, **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(user, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, user, pid)
    return pid


def _cat(name="Рыжик", user=MARK):
    with get_engine().begin() as c:
        return c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, :n) RETURNING id"), {"u": user, "n": name}).scalar_one()


def _sync_cat(cid):
    from core.repos import pg_cats_repo
    with get_engine().begin() as c:
        pg_cats_repo.sync_norm(c, cid)


def rem(fact=f"{W} любит чай", about="я", headers=None, **kw):
    return TestClient(app).post(REMEMBER, json={"fact": fact, "about": about, **kw}, headers=headers or H)


def undo(undo_id, headers=None):
    return TestClient(app).post(UNDO, json={"undo_id": undo_id}, headers=headers or H)


def search(q=W):
    r = TestClient(app).post(SEARCH, json={"query": q}, headers=HR)
    assert r.status_code == 200
    # читатель ставит перед фактом человека «Имя: » (core.people.owner_fact); сам текст сравниваем без него
    return [f["text"].split(": ", 1)[-1] for b in r.json()["blocks"] for f in b["facts"]]


def row(memory_id):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE id = :i"), {"i": memory_id}).mappings().first()


def count(user=MARK):
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": user}).scalar()


def seed(fact, key, category="🛒 Предпочтения", person_id=None, source="manual", **kw):
    with get_engine().begin() as c:
        return c.execute(insert(memories).values(
            fact_text=fact, key_name=key, category=category, user_id=MARK, person_id=person_id, source=source,
            related_to="Кай", review_status="confirmed", scope="nexus", **kw).returning(memories.c.id)).scalar_one()


# ── о себе ─────────────────────────────────────────────────────────────────────

def test_own_fact_is_saved_and_found_by_memory_search():
    _me()
    r = rem(f"{W} люблю чай с мятой")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"id", "undo_id", "status", "about", "category", "updated", "section", "section_name"}
    assert (b["status"], b["about"], b["updated"]) == ("saved", "я", False)
    m = row(b["id"])
    assert (m["source"], m["review_status"], m["is_archived"], m["is_current"]) == ("mcp", "confirmed", False, True)
    assert m["person_id"] is not None and m["key_name"].startswith("person_")
    assert search() == [f"{W} люблю чай с мятой"]


def test_own_health_is_saved_at_once_and_visible():
    _me()
    r = rem(f"{W} аллергия на орехи", category="Здоровье")
    assert r.json()["status"] == "saved" and r.json()["category"] == "🏥 Здоровье"
    assert search() == [f"{W} аллергия на орехи"]
    r2 = rem(f"{W} гиперфокус по вечерам", category="🦋 СДВГ")
    assert r2.json()["status"] == "saved" and len(search()) == 2


@pytest.mark.parametrize("about", ["я", "Я", "меня", "Кай", "я сама"])
def test_self_words(about):
    _me()
    assert rem(about=about).json()["about"] == "я"


def test_default_category_of_own_fact():
    _me()
    assert rem(f"{W} аллергия на орехи").json()["category"] == "🏥 Здоровье"          # по словам, как у фактов из чата
    assert rem(f"{W} что-то совсем нейтральное").json()["category"] == "🛒 Предпочтения"


def test_a_rule_for_agents_lands_in_talking_and_the_answer_says_so():
    _me()
    b = rem(f"как общаться со мной в работе: не отвлекать из-за {W}", category="Работа").json()
    assert (b["section"], b["section_name"].split(" · ")[1]) == ("communication.work_with", "как со мной работать")


def test_the_refile_of_old_rules_is_dry_until_apply():
    from core.repos import pg_memory_taxonomy_repo as repo
    from scripts import memory_rules_refile as refile
    _me()
    b = rem(f"не отвлекать меня из-за {W}").json()
    user = row(b["id"])["user_id"]
    repo.set_section(user, b["id"], repo.sections()["work.skills"].id)          # as it lay before #638
    moves = refile.plan(user)
    assert [(m[0], m[2], m[3]) for m in moves] == [(b["id"], "work.skills", "communication.never")]
    assert repo.section_of(user, b["id"])[0] == "work.skills"
    assert refile.apply(user, moves) == 1
    assert repo.section_of(user, b["id"])[0] == "communication.never" and refile.plan(user) == []
    assert refile.undo() == (1, 1) and repo.section_of(user, b["id"])[0] == "work.skills"


def test_answer_never_carries_the_fact_text():
    _me()
    r = rem(f"{W} секретная формулировка")
    assert "секретная" not in r.text and W not in r.text


# ── другой человек ─────────────────────────────────────────────────────────────

def test_fact_about_a_friend_is_saved_at_once():
    _me()
    pid = _other("Маша", relation="friend")
    r = rem(f"{W} любит чай", about="Маша")
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["about"], r.json()["category"]) == ("saved", "Маша (друг)", "👥 Люди")
    m = row(r.json()["id"])
    assert m["person_id"] == pid and m["review_status"] == "confirmed" and m["key_name"].startswith(f"person_{pid}_")
    assert search() == [f"{W} любит чай"]


def test_name_in_another_case_resolves():
    _me()
    pid = _other("Маша")
    assert row(rem(about="Машу").json()["id"])["person_id"] == pid


@pytest.mark.parametrize("fact,category", [
    (f"{W} у Маши аллергия на орехи", None),
    (f"{W} Маша болеет, лечение затянулось", "Люди"),
    (f"{W} обычный факт", "Здоровье"),
    (f"{W} обычный факт", "СДВГ"),
])
def test_health_of_another_person_goes_to_review_and_is_not_found(fact, category):
    _me()
    _other("Маша")
    r = rem(fact, about="Маша", **({"category": category} if category else {}))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    assert row(r.json()["id"])["review_status"] == "pending"
    assert search() == []


def test_pending_status_is_not_lowered_for_a_confirmed_row():
    _me()
    pid = _other("Маша")
    f = f"{W} у Маши аллергия на орехи"
    first = rem(f, about="Маша").json()
    with get_engine().begin() as c:                                      # владелица подтвердила факт в карточке
        c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": first["id"]})
    again = rem(f, about="Маша").json()
    assert again["id"] == first["id"] and again["status"] == "saved" and row(first["id"])["review_status"] == "confirmed"
    assert pid


def test_namesakes_write_nothing_and_return_candidates():
    _me()
    a, b = _other("Маша"), _other("Маша", relation="friend")
    r = rem(about="Маша")
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["code"] == "ambiguous_person" and count() == 0
    assert {(c["type"], c["id"]) for c in d["candidates"]} == {("person", a), ("person", b)}
    assert all(set(c) == {"type", "id", "name", "role"} for c in d["candidates"])
    assert {c["role"] for c in d["candidates"]} == {"", "друг"}
    chosen = rem(about="Маша", person_id=b)
    assert chosen.status_code == 200 and row(chosen.json()["id"])["person_id"] == b and count() == 1


def test_a_person_and_a_cat_with_one_name_are_ambiguous():
    _me()
    _other("Рыжик")
    cid = _cat("Рыжик")
    _sync_cat(cid)
    r = rem(about="Рыжик")
    assert r.status_code == 409 and {c["type"] for c in r.json()["detail"]["candidates"]} == {"person", "cat"} and count() == 0
    assert rem(about="Рыжик", cat_id=cid).status_code == 200


def test_unknown_name_writes_nothing_and_creates_no_card():
    _me()
    r = rem(about="Игорь")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_person"
    with get_engine().connect() as c:
        n = c.execute(text("SELECT count(*) FROM people WHERE user_id = :u"), {"u": MARK}).scalar()
    assert count() == 0 and n == 1                                       # только карточка «Я»


@pytest.mark.parametrize("make_kwargs", ["foreign", "self", "unrelated", "both", "with_self_word"])
def test_given_ids_must_be_among_the_matches(make_kwargs):
    me = _me()
    mine = _other("Маша")
    foreign = _other("Маша", user=OTHER_MARK)
    kw, about = {
        "foreign": ({"person_id": foreign}, "Маша"),
        "self": ({"person_id": me}, "Маша"),
        "unrelated": ({"person_id": _other("Игорь")}, "Маша"),
        "both": ({"person_id": mine, "cat_id": 1}, "Маша"),
        "with_self_word": ({"person_id": mine}, "я"),
    }[make_kwargs]
    r = rem(about=about, **kw)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_target" and count() == 0


def test_rejected_person_is_not_resolved():
    _me()
    _other("Маша", status="rejected")
    assert rem(about="Маша").status_code == 404


# ── коты ───────────────────────────────────────────────────────────────────────

def test_cat_fact_gets_cat_id_unsorted_block_and_no_health_tables_are_touched():
    _me()
    cid = _cat("Рыжик")
    _sync_cat(cid)
    tables = ("cat_weights", "cat_vet_visits", "cat_medications")
    with get_engine().connect() as c:
        before = [c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in tables]
    r = rem(f"{W} боится пылесоса, был у ветеринара, вес 4 кг", about="Рыжик")
    assert r.status_code == 200, r.text
    assert (r.json()["about"], r.json()["category"], r.json()["status"]) == ("кот Рыжик", "🐾 Коты", "saved")
    m = row(r.json()["id"])
    assert (m["cat_id"], m["person_id"], m["cat_block"]) == (cid, None, "unsorted") and m["key_name"].startswith(f"cat_{cid}_")
    with get_engine().connect() as c:
        assert before == [c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in tables]
    assert search() == [f"{W} боится пылесоса, был у ветеринара, вес 4 кг"]


def test_cat_and_category_must_agree():
    _me()
    cid = _cat("Рыжик")
    _sync_cat(cid)
    _other("Маша")
    r = rem(about="Рыжик", category="Предпочтения")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_category"
    r = rem(about="Маша", category="Коты")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_category"
    r = rem(about="я", category="Коты")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_category"
    assert count() == 0


def test_two_cats_with_one_name_return_candidates():
    _me()
    a, b = _cat("Рыжик"), _cat("Рыжик")
    _sync_cat(a)
    _sync_cat(b)
    r = rem(about="Рыжик")
    assert r.status_code == 409 and {c["id"] for c in r.json()["detail"]["candidates"]} == {a, b} and count() == 0


# ── закрытые темы и проверка полей ───────────────────────────────────────────────

@pytest.mark.parametrize("category", ["Практика", "🔮 Практика", "Фигуранты", "🎭 Фигуранты", "Лимит", "Постоянные", "Доход",
                                      "Долги", "Цели", "🗂 Прочее", "Что-то новое", "❓ Проверить автора"])
def test_closed_topics_are_refused_and_nothing_is_written(category):
    _me()
    r = rem(category=category)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "closed_topic", r.text
    assert count() == 0


def test_closed_topic_is_refused_before_looking_for_the_person():
    _me()
    assert rem(about="Неизвестный", category="Практика").json()["detail"]["code"] == "closed_topic"


def test_practice_refusal_says_where_practice_lives():
    _me()
    assert "Arcana" in rem(category="Практика").json()["detail"]["message"]


def test_token_setting_can_only_narrow_what_can_be_written(monkeypatch):
    _me()
    monkeypatch.setattr(config, "mcp_memory_write_topics", "Работа")
    assert rem(category="Работа").status_code == 200
    assert rem(category="Люди", about="я").json()["detail"]["code"] == "closed_topic"
    assert rem(f"{W} нейтральное").json()["detail"]["code"] == "closed_topic"          # умолчание «Предпочтения» закрыто
    monkeypatch.setattr(config, "mcp_memory_write_topics", "Практика, Деньги")
    assert rem(category="Работа").json()["detail"]["code"] == "closed_topic"           # расширить нельзя


@pytest.mark.parametrize("fact", ["", "   ", "а" * 301, "две\nстроки", "с табуляцией\tвнутри", "тег <b>жирный</b>", "стрелка > вот"])
def test_bad_fact_is_refused(fact):
    _me()
    r = rem(fact)
    assert r.status_code == 422 and count() == 0


@pytest.mark.parametrize("extra", [{"client_id": 1}, {"key": "x"}, {"source": "manual"}, {"review_status": "confirmed"}, {"user_id": "u"}])
def test_unknown_fields_are_refused(extra):
    _me()
    assert rem(**extra).status_code == 422 and count() == 0


def test_bad_about():
    _me()
    assert rem(about="").status_code == 422
    assert rem(about="а" * 200).status_code == 422
    assert rem(about="имя\nс переводом").status_code == 422


def test_fact_of_300_characters_passes():
    _me()
    assert rem("я" * 300).status_code == 200


# ── повтор, ключ, источник ───────────────────────────────────────────────────────

def test_a_repeat_updates_the_row_and_does_not_duplicate():
    _me()
    a = rem(f"{W} любит чай").json()
    b = rem(f"  {W}   ЛЮБИТ чай ").json()                              # тот же факт по нормализации ключа
    assert a["id"] == b["id"] and a["updated"] is False and b["updated"] is True
    assert count() == 1 and row(a["id"])["fact_text"] == f"{W}   ЛЮБИТ чай"
    c = rem(f"{W} любит кофе").json()
    assert c["id"] != a["id"] and count() == 2


def test_key_is_built_by_code_and_matches_the_chat_key():
    from core.people import fact_hash, guess_fact_type
    me = _me()
    f = f"{W} терпеть не могу шум"
    got = row(rem(f).json()["id"])["key_name"]
    assert got == "person_%d_%s_%s" % (me, guess_fact_type(f), fact_hash(f))


def test_repeat_over_an_older_chat_fact_updates_it_and_marks_the_source():
    me = _me()
    f = f"{W} любит чай"
    from core.people import fact_hash, guess_fact_type
    old = seed(f, "person_%d_%s_%s" % (me, guess_fact_type(f), fact_hash(f)), person_id=me)
    r = rem(f).json()
    assert r["id"] == old and r["updated"] is True and row(old)["source"] == "mcp" and count() == 1


def test_a_fact_written_again_after_undo_is_a_new_row():
    _me()
    a = rem().json()
    assert undo(a["undo_id"]).json()["status"] == "undone"
    b = rem().json()
    assert b["id"] != a["id"] and b["updated"] is False and row(a["id"])["is_archived"] is True


def test_text_is_stored_and_the_index_is_tried(monkeypatch):
    _me()
    calls = []
    import core.memory_rag as rag
    monkeypatch.setattr(rag, "index_memory", lambda mid, t: calls.append(mid) or True)
    r = rem().json()
    assert calls == [str(r["id"])]


# ── отмена ───────────────────────────────────────────────────────────────────────

def test_undo_of_a_new_fact_archives_it_and_search_forgets_it():
    _me()
    r = rem().json()
    assert search()
    u = undo(r["undo_id"])
    assert u.status_code == 200 and u.json() == {"status": "undone", "id": r["id"]}
    assert row(r["id"])["is_archived"] is True and search() == []


def test_undo_of_an_updated_fact_restores_the_previous_state():
    me = _me()
    from core.people import fact_hash, guess_fact_type
    f = f"{W} любит чай"
    key = "person_%d_%s_%s" % (me, guess_fact_type(f), fact_hash(f))
    old = seed("Зюзябрикс Любит чай", key, category="🏠 Быт", person_id=me, source="manual", is_current=False)
    r = rem(f, category="Предпочтения").json()
    assert r["id"] == old and r["updated"] is True
    now = row(old)
    assert (now["fact_text"], now["category"], now["source"], now["is_current"], now["scope"]) == (f, "🛒 Предпочтения", "mcp", True, "global")
    assert undo(r["undo_id"]).json()["status"] == "undone"
    back = row(old)
    assert (back["fact_text"], back["category"], back["source"], back["is_current"], back["scope"], back["is_archived"]) == \
           ("Зюзябрикс Любит чай", "🏠 Быт", "manual", False, "nexus", False)


def test_double_undo_changes_nothing():
    _me()
    r = rem().json()
    undo(r["undo_id"])
    snap = dict(row(r["id"]))
    with get_engine().connect() as c:
        t1 = c.execute(text("SELECT undone_at FROM mcp_memory_writes WHERE id = :i"), {"i": r["undo_id"]}).scalar()
    again = undo(r["undo_id"])
    assert again.status_code == 200 and again.json() == {"status": "already_undone", "id": r["id"]}
    assert dict(row(r["id"])) == snap
    with get_engine().connect() as c:
        assert c.execute(text("SELECT undone_at FROM mcp_memory_writes WHERE id = :i"), {"i": r["undo_id"]}).scalar() == t1


def test_undo_of_someone_elses_or_an_unknown_id_is_404_and_changes_nothing():
    _me()
    mine = rem().json()
    from core.repos import pg_mcp_memory_repo as repo
    with get_engine().begin() as c:
        other_mem = c.execute(insert(memories).values(fact_text="чужой", key_name="k", category="🏠 Быт", user_id=OTHER_MARK,
                                                      source="mcp").returning(memories.c.id)).scalar_one()
        other_w = c.execute(text("INSERT INTO mcp_memory_writes (user_id, memory_id, op, fact_after) VALUES (:u, :m, 'created', 'чужой') "
                                 "RETURNING id"), {"u": OTHER_MARK, "m": other_mem}).scalar_one()
    for bad in (other_w, 987654321):
        r = undo(bad)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert row(other_mem)["is_archived"] is False and row(mine["id"])["is_archived"] is False
    assert repo.UNDO_DAYS == 7


def test_undo_after_seven_days_is_refused_and_before_is_fine():
    _me()
    old, fresh = rem(f"{W} один").json(), rem(f"{W} два").json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE mcp_memory_writes SET created_at = now() - interval '8 days' WHERE id = :i"), {"i": old["undo_id"]})
        c.execute(text("UPDATE mcp_memory_writes SET created_at = now() - interval '6 days 23 hours' WHERE id = :i"), {"i": fresh["undo_id"]})
    r = undo(old["undo_id"])
    assert r.status_code == 410 and r.json()["detail"]["code"] == "expired" and row(old["id"])["is_archived"] is False
    assert undo(fresh["undo_id"]).status_code == 200 and row(fresh["id"])["is_archived"] is True


def test_undo_is_refused_when_the_row_was_edited_since():
    _me()
    r = rem().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET fact_text = 'поправлено владелицей' WHERE id = :i"), {"i": r["id"]})
    u = undo(r["undo_id"])
    assert u.status_code == 409 and u.json()["detail"]["code"] == "changed_since"
    assert row(r["id"])["is_archived"] is False and row(r["id"])["fact_text"] == "поправлено владелицей"


def test_undo_of_a_pending_fact():
    _me()
    _other("Маша")
    r = rem(f"{W} у Маши аллергия на орехи", about="Маша").json()
    assert undo(r["undo_id"]).status_code == 200 and row(r["id"])["is_archived"] is True


def test_undo_body_is_checked():
    for body in ({}, {"undo_id": 0}, {"undo_id": "x"}, {"undo_id": 1, "extra": 1}, {"id": 1}):
        assert TestClient(app).post(UNDO, json=body, headers=H).status_code == 422


# ── кнопка и маршрут дают один итог ───────────────────────────────────────────────

def _call(data, tg_id=OWNER):
    msg = SimpleNamespace(html_text="🧠 Claude запомнил: текст", edit_text=AsyncMock())
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=tg_id), answer=AsyncMock(), message=msg)


@pytest.mark.asyncio
async def test_button_and_route_give_the_same_result(monkeypatch):
    from nexus.handlers.memory import cb_mcp_mem_undo
    import core.user_manager as um

    async def uid(tg):
        return MARK if tg == OWNER else None

    monkeypatch.setattr(um, "get_user_id", uid)
    _me()
    a, b = rem(f"{W} один").json(), rem(f"{W} два").json()
    assert undo(a["undo_id"]).json()["status"] == "undone"
    call = _call(rules.UNDO_CALLBACK + str(b["undo_id"]))
    await cb_mcp_mem_undo(call)
    call.answer.assert_awaited_with(rules.UNDO_WORDS["undone"])
    assert call.message.edit_text.await_args.kwargs["reply_markup"] is None
    keep = ("is_archived", "is_current", "source", "category", "person_id", "review_status")
    assert {k: row(a["id"])[k] for k in keep} == {k: row(b["id"])[k] for k in keep}
    again = _call(rules.UNDO_CALLBACK + str(b["undo_id"]))
    await cb_mcp_mem_undo(again)
    again.answer.assert_awaited_with(rules.UNDO_WORDS["already_undone"])
    assert row(b["id"])["is_archived"] is True


@pytest.mark.asyncio
async def test_button_of_someone_else_does_nothing(monkeypatch):
    from nexus.handlers.memory import cb_mcp_mem_undo
    import core.user_manager as um

    async def uid(tg):
        return OTHER_MARK if tg == 111 else (MARK if tg == OWNER else None)

    monkeypatch.setattr(um, "get_user_id", uid)
    _me()
    r = rem().json()
    call = _call(rules.UNDO_CALLBACK + str(r["undo_id"]), tg_id=111)
    await cb_mcp_mem_undo(call)
    call.answer.assert_awaited_with(rules.UNDO_WORDS["not_found"])
    assert row(r["id"])["is_archived"] is False


@pytest.mark.asyncio
async def test_button_on_a_broken_id_is_ignored():
    from nexus.handlers.memory import cb_mcp_mem_undo
    call = _call("mcp_mem_undo:abc")
    await cb_mcp_mem_undo(call)
    call.answer.assert_awaited_once_with()


# ── сообщение владелице и алерты ──────────────────────────────────────────────────

def test_owner_gets_the_message_with_the_fact_and_an_undo_button(env):
    _me()
    r = rem(f"{W} любит чай").json()
    args, kw = env.tg.await_args.args, env.tg.await_args.kwargs
    assert args[0] == OWNER and args[1] == f"🧠 Claude запомнил: {W} любит чай → я"
    assert kw["reply_markup"]["inline_keyboard"][0][0] == {"text": "↩️ Отменить", "callback_data": f"mcp_mem_undo:{r['undo_id']}"}
    assert len(kw["reply_markup"]["inline_keyboard"][0][0]["callback_data"].encode()) <= 64


def test_pending_message_is_marked_and_html_is_escaped(env):
    _me()
    _other("Маша")
    rem(f"{W} у Маши аллергия & одышка", about="Маша")
    msg = env.tg.await_args.args[1]
    assert "(на проверке)" in msg and "&amp;" in msg and "→ Маша" in msg


def test_a_failed_message_does_not_fail_the_write(env):
    _me()
    env.tg.side_effect = RuntimeError("telegram down")
    assert rem().status_code == 200 and count() == 1


def test_log_group_gets_only_the_type_and_the_id(env):
    _me()
    _other("Маша")
    cid = _cat("Рыжик")
    _sync_cat(cid)
    a = rem(f"{W} секретный текст про себя").json()
    b = rem(f"{W} у Маши аллергия", about="Маша").json()
    undo(a["undo_id"])
    texts_sent = [c.args[0] for c in env.alerts.await_args_list]
    assert len(texts_sent) == 3
    assert f"записал в память: #{a['id']}" in texts_sent[0] and f"отправил на проверку: #{b['id']}" in texts_sent[1]
    assert f"Отменена запись в памяти: #{a['id']}" in texts_sent[2]
    joined = " ".join(texts_sent)
    for secret in ("секретный", "аллергия", "Маша", "Кай", "Здоровье", W):
        assert secret not in joined


def test_undo_through_the_route_writes_nothing_to_the_chat(env):
    _me()
    r = rem(f"{W} секретный текст").json()
    env.tg.reset_mock()
    undo(r["undo_id"])
    msg = env.tg.await_args.args[1]
    assert msg == ""                                          # отмену агент видит в ответе, в чат не пишем (#492)


# ── без LLM, без текстов в журнале ───────────────────────────────────────────────

def test_no_llm_is_called(env):
    _me()
    _other("Маша")
    _cat("Рыжик")
    for kw in ({}, {"about": "Маша"}, {"about": "Рыжик"}, {"category": "Практика"}, {"about": "Нет такого"}):
        rem(**kw)
    undo(rem(f"{W} другое").json()["undo_id"])
    assert env.llm.await_count == 0


def test_fact_text_never_reaches_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    secret = "зюзябрикс-совершенно-секретная-фраза"
    me = _me()
    _other("Маша")
    _other("Маша")
    r1 = rem(f"{secret} раз").json()
    rem(f"{secret} два", category="Практика")                       # отказ
    rem(f"{secret} три", about="Маша")                              # тёзки
    rem(f"{secret} четыре", about="Нет такого")                     # неизвестное имя
    undo(r1["undo_id"])
    undo(r1["undo_id"])
    from core.repos import pg_mcp_memory_repo as repo

    def explode(**kw):
        raise RuntimeError(f"INSERT parameters: {kw.get('fact')}")        # так выглядит исключение SQLAlchemy с параметрами

    monkeypatch.setattr(repo, "write_fact", explode)
    r = rem(f"{secret} пять")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "write_failed" and secret not in r.text
    assert secret not in caplog.text and me


def test_index_failure_is_logged_by_type_only(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    _me()
    import core.memory_rag as rag

    def boom(mid, t):
        raise RuntimeError("секретное-слово-из-текста")

    monkeypatch.setattr(rag, "index_memory", boom)
    assert rem(f"{W} факт").status_code == 200
    assert "секретное-слово" not in caplog.text and "RuntimeError" in caplog.text


# ── токен, шлюз, лимиты ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope-" + "x" * 40}, {"Authorization": "Basic abc"},
                                     {"Authorization": f"tma {TOKEN}"}])
@pytest.mark.parametrize("url", [REMEMBER, UNDO])
def test_wrong_or_missing_token_is_401(url, headers):
    assert TestClient(app).post(url, json={"fact": "x", "about": "я", "undo_id": 1}, headers=headers).status_code == 401


def test_the_read_token_does_not_open_writes_and_the_write_token_does_not_open_reads():
    _me()
    assert TestClient(app).post(REMEMBER, json={"fact": "x", "about": "я"}, headers=HR).status_code == 401
    assert TestClient(app).post(UNDO, json={"undo_id": 1}, headers=HR).status_code == 401
    assert TestClient(app).post(SEARCH, json={"query": W}, headers=H).status_code == 401
    assert count() == 0


def test_brute_force_gets_429_even_for_the_right_token():
    for _ in range(11):
        TestClient(app).post(REMEMBER, json={"fact": "x", "about": "я"}, headers={"Authorization": "Bearer bad" + "z" * 40})
    assert rem().status_code == 429


@pytest.mark.parametrize("field", ["mcp_read_token", "mcp_write_token", "mcp_practice_token", "mcp_memory_read_token",
                                   "cats_read_token", "booking_service_token"])
def test_token_equal_to_another_service_token_switches_the_gate_off(monkeypatch, field):
    monkeypatch.setattr(config, field, TOKEN)
    assert rem().status_code == 401


@pytest.mark.parametrize("what", ["short", "no_owner", "owner_not_allowed"])
def test_gate_is_off_without_a_proper_setup(monkeypatch, what):
    if what == "short":
        monkeypatch.setattr(config, "mcp_memory_write_token", "x" * 31)
        assert gate._enabled() is False
    elif what == "no_owner":
        monkeypatch.setattr(config, "mcp_memory_write_owner_tg_id", 0)
        assert gate._enabled() is False
    else:
        monkeypatch.setattr(config, "allowed_ids", [1])
        assert gate._enabled() is False


def test_other_gates_reject_the_write_token(monkeypatch):
    pairs = (("mcp_read_token", "mcp_read_owner_tg_id", mcp_read_auth), ("mcp_write_token", "mcp_write_owner_tg_id", mcp_write_auth),
             ("mcp_practice_token", "mcp_practice_owner_tg_id", mcp_practice_auth),
             ("mcp_memory_read_token", "mcp_memory_read_owner_tg_id", mcp_memory_auth))
    for f, owner, mod in pairs:
        monkeypatch.setattr(config, f, TOKEN)
        monkeypatch.setattr(config, owner, OWNER)
        assert mod._enabled() is False, f


ALL_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def _gated_routes():
    from fastapi.routing import APIRoute

    def has_gate(dependant) -> bool:
        return any(d.call is gate.mcp_memory_write_gate or has_gate(d) for d in dependant.dependencies)
    return sorted((m, r.path) for r in app.routes if isinstance(r, APIRoute) and has_gate(r.dependant) for m in sorted(r.methods))


def _walk(headers) -> dict:
    import re
    paths: dict = {}
    for r in app.routes:
        p, ms = getattr(r, "path", None), getattr(r, "methods", None)
        if p:
            paths.setdefault(p, set()).update(ms or [])
    c = TestClient(app, raise_server_exceptions=False)
    norm = lambda code: 401 if code == 429 else code                           # noqa: E731
    out = {}
    for path, declared in sorted(paths.items()):
        url = re.sub(r"\{[^}]*\}", "1", path)
        for method in sorted((set(declared) | set(ALL_METHODS)) - {"HEAD", "OPTIONS"}):
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            with_t = c.request(method, url, headers=headers, **kw).status_code
            without = c.request(method, url, **kw).status_code
            out[(method, path)] = (norm(with_t), norm(without), with_t)
    return out


def test_the_write_gate_is_attached_to_exactly_the_three_routes():
    assert _gated_routes() == [("POST", PROPOSE), ("POST", REMEMBER), ("POST", UNDO)]
    c = TestClient(app)
    for url in (REMEMBER, UNDO, PROPOSE):
        for method in ("GET", "PUT", "PATCH", "DELETE"):
            assert c.request(method, url, headers=H).status_code in (404, 405)
        assert c.post(url + "?fact=x&about=y", headers=H).status_code == 422        # из адреса ничего не читается


def test_the_write_token_opens_exactly_the_three_posts_across_all_routes(monkeypatch):
    """ГЛАВНЫЙ тест: все маршруты приложения (app.routes) всеми методами с токеном записи в Память."""
    walk = _walk(H)
    assert len(walk) > 500
    opened = {k for k, (w, wo, _) in walk.items() if w != wo}                   # токен изменил исход запроса
    two = {("POST", REMEMBER), ("POST", UNDO), ("POST", PROPOSE)}
    assert opened == two, sorted(opened ^ two)
    bad = [f"{m} {p} -> {raw}" for (m, p), (w, wo, raw) in walk.items() if (m, p) not in two and w not in (401, 403, 404, 405, 422) and w != wo]
    assert not bad, "\n".join(bad)
    assert all(raw < 500 for _, _, raw in walk.values())
    for key in (("POST", SEARCH), ("GET", "/api/tasks"), ("POST", "/api/mcp/tasks"), ("POST", "/api/mcp/practice"),
                ("GET", "/api/memory")):
        assert walk[key][0] == 401 or walk[key][0] in (403, 404), key


def test_the_read_token_opens_neither_write_route_across_all_routes():
    walk = _walk(HR)
    assert all(walk[("POST", u)][0] == 401 for u in (REMEMBER, UNDO, PROPOSE))


def test_owner_without_user_id_gets_409_and_nothing_is_written(monkeypatch):
    async def none(tg):
        return None

    monkeypatch.setattr(route, "get_user_id", none)
    r = rem()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_owner" and count() == 0


def test_daily_limit_for_writes_and_undos_and_refusals_do_not_count(monkeypatch):
    _me()
    monkeypatch.setattr(route, "_remember_limiter", route.DailyLimiter(2))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(1))
    assert rem(category="Практика").status_code == 422 and rem(about="Нет такого").status_code == 404     # отказы не считаются
    a, b = rem(f"{W} один").json(), rem(f"{W} два").json()
    third = rem(f"{W} три")
    assert third.status_code == 429 and "Retry-After" in third.headers and count() == 2
    assert undo(a["undo_id"]).status_code == 200
    assert undo(b["undo_id"]).status_code == 429 and row(b["id"])["is_archived"] is False
    assert undo(987654321).status_code == 429                      # место занято успешной отменой; 404 место не занимает, но лимит уже исчерпан


def test_limits_are_fifty_and_fifty():
    assert (rules.REMEMBER_LIMIT_PER_DAY, rules.UNDO_LIMIT_PER_DAY) == (50, 50)


def test_other_owners_data_is_never_touched():
    _me()
    _other("Маша", user=OTHER_MARK)
    assert rem(about="Маша").status_code == 404
    assert count(OTHER_MARK) == 0


def test_scope_helper_matches_names_with_and_without_emoji():
    s = TopicScope.from_setting("")
    assert s.match_category("здоровье") == "🏥 Здоровье" and s.match_category("🏥 Здоровье") == "🏥 Здоровье"
    assert s.match_category("Практика") is None and s.match_category("") is None and s.match_category("🗂 Прочее") is None
